"""Run under the dedicated, offline Linux probe service only."""
import asyncio
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from hermes_runtime import HermesRuntime
from runtime_layers import BwrapSandboxRunner

root = Path.cwd()
tenant = str(uuid4())
markers = {str(uuid4()): uuid4().hex for _ in range(3)}
tokens = {uuid4().hex: key for key in markers}
arrived = threading.Barrier(3, timeout=55)
seen = set()
called = set()
restricted = set()
errors = []


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            key = tokens[self.headers["Authorization"].removeprefix("Bearer ")]
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/api/v1/stewards/runtime/chat":
                assert body["context"]["target_mount_id"] == key
                messages = json.dumps(body["messages"])
                assert "question-" + key in messages
                scenario = body["context"]["external_chat_id"].split("-", 1)[0]
                assert all(x not in messages for x in tokens)
                assert all(v not in messages and k not in messages for k, v in markers.items() if k != key)
                if scenario != "dm":
                    assert markers[key] not in messages and "result-" + key not in messages
                    assert not any(t["function"]["name"] == "memory" for t in body.get("tools", []))
                    restricted.add(scenario)
                    message = {"role": "assistant", "content": "ok-" + key}
                elif key in called:
                    assert markers[key] in messages
                    assert "result-" + key in messages
                    seen.add(key)
                    message = {"role": "assistant", "content": "ok-" + key}
                else:
                    assert markers[key] in messages, "own memory missing"
                    assert any(t["function"]["name"] == "kb_search" for t in body["tools"])
                    arrived.wait()
                    message = {"role": "assistant", "content": "", "tool_calls": [
                        {"type": "function", "id": "lookup", "function": {"name": "kb_search", "arguments": "{}"}}
                    ]}
                reply = {"choices": [{"message": message}]}
            else:
                assert self.path == "/api/v1/mcp"
                method = body["method"]
                if method == "server/discover":
                    result = None
                elif method == "initialize":
                    result = dict(protocolVersion="2025-03-26", capabilities={"tools": {}},
                                  serverInfo={"name": "fixture", "version": "1"})
                elif method == "tools/list":
                    assert body["params"]["_meta"]["steward"]["target_mount_id"] == key
                    result = {"tools": [{"name": "kb_search", "description": "Search", "inputSchema": {"type": "object"}}]}
                elif method == "tools/call" and body["params"]["name"] == "kb_search":
                    assert body["params"]["_meta"]["steward"]["target_mount_id"] == key
                    assert key not in called
                    called.add(key)
                    result = {"isError": False, "content": [{"type": "text", "text": "result-" + key}]}
                else:
                    assert method == "tools/call" and body["params"]["name"] == "steward_resolve_context", method
                    assert body["params"]["arguments"]["target_mount_id"] == key
                    scenario = body["params"]["arguments"]["external_chat_id"].split("-", 1)[0]
                    context = {"mode": "group_mode" if scenario == "group" else "personal_hosted_mode",
                               "allowed_extension_slots": [] if scenario == "revoked" else ["assistant:memory"]}
                    result = {"isError": False, "content": [{"type": "text", "text": json.dumps(context)}]}
                reply = {"jsonrpc": "2.0", "id": body["id"], "result": result}
                if result is None:
                    reply = {"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32601, "message": "Method not found"}}
        except Exception as exc:
            arrived.abort()
            errors.append(repr(exc))
            self.send_error(403)
            return
        data = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


NAMESPACE_PROBE = """
import json, os, socket, time
from pathlib import Path
assert not os.getenv('TEST_PARENT_ONLY')
assert not Path('/run/hub.sock').exists()
assert not Path('.hermes/skills').exists()
Path('/tmp/private').touch(exist_ok=False)
sock = socket.socket()
sock.bind(('127.0.0.1', 38431))
sock.listen()
start = time.monotonic()
ids = {n: os.readlink('/proc/self/ns/' + n) for n in ('net', 'user', 'pid', 'ipc', 'mnt')}
ids['uid'] = os.getuid()
assert ids['uid'] > 10000
assert all(name == 'lo' for _, name in socket.if_nameindex())
memory = Path('.hermes/memories/MEMORY.md').read_text()
time.sleep(2)
print(json.dumps([ids, start, time.monotonic(), memory]))
"""


async def check_namespaces(runtime):
    runner = BwrapSandboxRunner(runtime.store, timeout_seconds=12, persistent=('memories',))
    os.environ['TEST_PARENT_ONLY'] = 'private'

    async def inspect(key):
        code, out, err = await runner.run(tenant, key, ['/usr/bin/python3', '-I', '-c', NAMESPACE_PROBE])
        assert not code, err
        ids, start, end, memory = json.loads(out)
        assert markers[key] in memory
        assert all(v not in memory for k, v in markers.items() if k != key)
        return ids, start, end

    rows = await asyncio.gather(*(inspect(key) for key in markers))
    assert max(start for _, start, _ in rows) < min(end for _, _, end in rows)
    for ns in rows[0][0]:
        assert len({ids[ns] for ids, _, _ in rows}) == len(rows), ns
    print("PASS 3 distinct user, network, PID, IPC and mount namespaces with overlapping loopback listeners", flush=True)


async def check():
    if not __debug__ or not os.geteuid() or root != Path("/opt/dh-qa-v3"):
        raise RuntimeError("Run in the dedicated non-root probe unit without -O")
    with tempfile.TemporaryDirectory() as folder:
        runtime = HermesRuntime(folder, timeout=90, hermes=root / "hermes", python_home=root / "py")
        async def memories(key):
            result = await runtime.manage(tenant, key, "add", markers[key])
            assert [r["text"] for r in result["memory"]] == [markers[key]]
        await asyncio.gather(*(memories(k) for k in markers))
        print("PASS 3 concurrent independent Hermes memory stores", flush=True)
        await check_namespaces(runtime)
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            async def turn(token, key, scenario="dm"):
                context = dict(platform="feishu_group" if scenario == "group" else "feishu_dm", target_mount_id=key,
                               sender_external_id="user-" + key, external_chat_id=scenario + "-" + key)
                response = await runtime.run(tenant_id=tenant, context=context, token=token,
                    prompt="question-" + key, hub_url="http://127.0.0.1:" + str(server.server_port),
                    reminder=scenario == "reminder")
                assert response == "ok-" + key
            try:
                await asyncio.gather(*(turn(t, k) for t, k in tokens.items()))
                assert not errors and seen == called == set(markers)
                print("PASS 3 simultaneous real Hermes turns with isolated memory and synthetic MCP/model calls", flush=True)
                cases = ("revoked", "group", "reminder")
                await asyncio.gather(*(turn(t, k, case) for (t, k), case in zip(tokens.items(), cases, strict=True)))
                assert not errors and restricted == set(cases)
                print("PASS no private memory after revocation, in groups or reminders")
            finally:
                server.shutdown()
                if errors:
                    print(errors[:4])


if __name__ == "__main__":
    asyncio.run(check())
