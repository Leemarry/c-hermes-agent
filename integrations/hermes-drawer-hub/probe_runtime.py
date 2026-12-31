"""Linux acceptance probe using real Hermes, controlled model replies and an isolated test Hub."""
import asyncio
import json
import os
from pathlib import Path
import resource
import tempfile
import threading
from uuid import uuid4
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from hermes_runtime import HermesRuntime

TENANT, MOUNT = str(uuid4()), str(uuid4())
ASSET, TOKEN = str(uuid4()), str(uuid4())
CTX = dict(platform="feishu_dm", external_chat_id="private", sender_external_id="owner", target_mount_id=MOUNT)
SCOPES = ["assistant:memory", "assistant:skills"]
TASKS = [
    ("memory", {"target": "memory", "operations": [{"action": "add", "content": "client prefers chart reviews on Tuesdays"}]}),
    ("skill_manage", {"operations": [{"action": "create", "name": "brief-test",
        "content": "---\nname: brief-test\ndescription: Produce a short project update when asked.\n---\n# Brief\nSummarize results first, then give next actions."}]}),
    ("schedule_create", {"cron_expr": "0 10 * * *", "prompt": "standup"}),
    ("doc_read", {"asset_id": ASSET}),
    ("doc_write_version", {"asset_id": ASSET, "base_version_num": 1,
        "text_content": "Updated through Hermes.", "commit_message": "Hermes probe edit"}),
]
seen = []
document = {"version_num": 1, "text_content": "Original controlled fixture."}


class Hub(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        assert self.headers["Authorization"] == f"Bearer {TOKEN}"
        body = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if self.path == "/api/v1/mcp":
            method = body["method"]
            params = body.get("params") or {}
            if method == "server/discover":
                raw = json.dumps({"jsonrpc":"2.0", "id":body["id"], "error":{"code":-32601,"message":"unknown"}}).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
                self.end_headers()
                self.wfile.write(raw)
                return
            if method == "initialize":
                value = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                         "serverInfo": {"name": "hub", "version": "3"}}
            elif method == "tools/list":
                assert params["_meta"]["steward"] == CTX
                value = {"tools": [
                    {"name": "schedule_create", "description": "create reminder",
                     "inputSchema": {"type":"object","properties":{"cron_expr":{"type":"string"},"prompt":{"type":"string"}}}},
                    {"name": "doc_read", "description": "read document",
                     "inputSchema": {"type":"object","properties":{"asset_id":{"type":"string"}}}},
                    {"name": "doc_write_version", "description": "write document version",
                     "inputSchema": {"type":"object","properties":{"asset_id":{"type":"string"},"base_version_num":{"type":"integer"},"text_content":{"type":"string"},"commit_message":{"type":"string"}}}},
                ]}
                if CTX["platform"] == "feishu_group":
                    value["tools"] = [t for t in value["tools"] if t["name"] == "doc_read"]
            elif method == "tools/call":
                if params["name"] == "steward_resolve_context":
                    assert params["arguments"] == CTX
                    data = {"mode": "group_mode" if CTX["platform"] == "feishu_group" else "dm_mode",
                            "allowed_extension_slots": SCOPES}
                else:
                    assert params["_meta"]["steward"] == CTX
                    name, arguments = params["name"], params["arguments"]
                    seen.append(name)
                    if name == "doc_read":
                        assert arguments == {"asset_id": ASSET} and document["version_num"] == 1
                        data = {"asset_id": ASSET, **document}
                    elif name == "doc_write_version":
                        assert arguments["asset_id"] == ASSET and arguments["commit_message"] == "Hermes probe edit"
                        assert arguments["base_version_num"] == document["version_num"]
                        document.update(version_num=document["version_num"] + 1, text_content=arguments["text_content"])
                        data = {"asset_id": ASSET, "version_num": document["version_num"], "diff_summary": "controlled fixture update"}
                    else:
                        assert name == "schedule_create"
                        data = {"created": True}
                value = {"content": [{"type":"text","text":json.dumps(data)}], "isError": False}
            else:
                raise AssertionError(method)
            response = {"jsonrpc":"2.0", "id":body["id"], "result":value}
        else:
            assert self.path == "/api/v1/stewards/runtime/chat" and body["context"] == CTX
            names = [tool["function"]["name"] for tool in body.get("tools", [])]
            print("model tools", names, flush=True)
            assert TOKEN not in json.dumps(body)
            msg = {"role":"assistant", "content":"done"}
            if CTX["platform"] == "feishu_group":
                assert names == ["doc_read"]
                assert "client prefers chart" not in json.dumps(body) and ASSET not in json.dumps(body)
            elif TASKS:
                name, args = TASKS.pop(0)
                assert name in names
                if name == "doc_write_version":
                    assert "Original controlled fixture." in body["messages"][-1]["content"]
                msg.update(content="", tool_calls=[{"id":str(uuid4()),"type":"function",
                    "function":{"name":name,"arguments":json.dumps(args)}}])
            else:
                assert "controlled fixture update" in body["messages"][-1]["content"]
            response = {"choices":[{"message": msg}]}
        raw = json.dumps(response).encode()
        self.send_response(200)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


async def main():
    hub = ThreadingHTTPServer(("127.0.0.1",0), Hub)
    threading.Thread(target=hub.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as state:
        runtime = HermesRuntime(state, 90, Path(os.getenv("VENDOR", "/opt/hermes")),
                                Path(os.environ["PYHOME"]) if "PYHOME" in os.environ else None)
        assert await runtime.capabilities(), "sandbox unavailable"
        for platform in ("feishu_dm", "feishu_group"):
            CTX["platform"] = platform
            result = await runtime.run(tenant_id=TENANT, context=CTX, prompt="Record my preferences and set a reminder",
                                 hub_url=f"http://127.0.0.1:{hub.server_port}", token=TOKEN)
            assert result == "done" and not TASKS and seen == ["schedule_create", "doc_read", "doc_write_version"]
            assert document == {"version_num": 2, "text_content": "Updated through Hermes."}
            root = Path(state) / TENANT / MOUNT / ".hermes"
            assert "client prefers chart" in (root / "memories/MEMORY.md").read_text()
            assert (root / "skills/brief-test/SKILL.md").exists()
        summary = await runtime.manage(TENANT, MOUNT, "list", "")
        assert summary["memory"] and "brief-test" in summary["skills"], summary
        assert not (await runtime.manage(TENANT, str(uuid4()), "list", ""))["memory"]
        cleared = await runtime.manage(TENANT, MOUNT, "forget", summary["memory"][0]["id"])
        assert not cleared["memory"]
        assert not (await runtime.manage(TENANT, MOUNT, "uninstall", "brief-test"))["skills"]
        print("Hermes smoke passed. Child peak RSS (KiB)", resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
    hub.shutdown()
    hub.server_close()


if __name__ == "__main__":
    asyncio.run(main())
