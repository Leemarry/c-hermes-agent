"""One dedicated, private Git checkout for one Drawer Hub folder."""
import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PureWindowsPath
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from uuid import UUID

import httpx


def require(ok, message):
    if not ok:
        raise ValueError(message)


def safe_name(name):
    require(isinstance(name, str) and name and not name.startswith((".", "-"))
            and not re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            and not name.endswith((" ", ".")) and not PureWindowsPath(name).is_reserved()
            and len(name.encode()) <= 240, "非法文件名")
    return name


def checked(path, directory=False):
    require(not path.is_symlink() and not path.is_junction()
            and (not path.exists() or (path.is_dir() if directory else
                 path.is_file() and path.stat().st_nlink == 1)), f"不安全的路径 {path.name}")
    return path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data, previous=None):
    checked(path)
    if previous is None:
        with path.open("xb") as stream:
            stream.write(data)
        return
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        require(digest(checked(path).read_bytes()) == previous, "写入时检测到本地修改，请重试")
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def save(path, value):
    data = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    write(path, data, digest(checked(path).read_bytes()) if path.exists() else None)


def git(root, *args, data=None):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("GIT_", "DRAWER_"))}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")
    return subprocess.run(["git", "-c", "core.hooksPath=.git/disabled-hooks",
                           "-c", "core.autocrlf=false", *args],
                          cwd=root, env=env, input=data, stdout=subprocess.PIPE,
                          check=True, timeout=120).stdout.decode().strip()


def init(root, url, drawer, branch, remote=None):
    drawer = str(UUID(drawer))
    hub = urlsplit(url)
    require(hub.hostname and not hub.username and not hub.password and not hub.query and not hub.fragment
            and (hub.scheme == "https" or hub.scheme == "http" and hub.hostname in
                 ("localhost", "127.0.0.1", "::1")), "请使用 HTTPS 中枢地址")
    require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", branch), "分支名不合法")
    git(root, "check-ref-format", "refs/heads/" + branch)
    require(not any(root.iterdir()), "请使用空的专用目录")
    if remote:
        parsed = urlsplit(remote)
        require((parsed.scheme in ("https", "ssh") and parsed.hostname and not parsed.password
                 and not parsed.query and not parsed.fragment) or Path(remote).is_absolute()
                and Path(remote).is_dir(), "请指定受信任的私有仓库")
    git(root, "init", "-q", "-b", branch)
    if remote:
        git(root, "remote", "add", "origin", remote)
    (root / "files").mkdir()
    (root / ".drawerhub").mkdir()
    save(root / ".git/drawer.json", dict(url=url.rstrip("/"), drawer=drawer,
                                         branch=branch, remote=remote, files={}, conflicts={}))


def pointer(asset):
    mime = asset["mime_type"].partition(";")[0]
    return (asset["size_bytes"] > 1024 * 1024 and not mime.startswith("text/")
            and mime not in ("application/json", "application/xml", "application/yaml"))


def metadata(asset):
    return dict(id=str(UUID(asset["id"])), version=asset["current_version_num"],
                size=asset["size_bytes"], sha256=asset["blob_sha256"], pointer=pointer(asset))


def request(api, method, path, **kwargs):
    return api.request(method, path, **kwargs).raise_for_status()


def read_remote(api, asset):
    data = request(api, "GET", f"assets/{asset['id']}/content?download=true").content
    require(digest(data) == asset["blob_sha256"] and len(data) == asset["size_bytes"],
            "下载期间版本变化，请重试")
    return data


def upload(api, path, drawer, data, asset):
    params = {}
    endpoint = f"drawers/{drawer}/assets"
    if asset:
        endpoint = f"assets/{asset['id']}/versions"
        params = dict(expected_drawer_id=drawer, base_version_num=asset["current_version_num"])
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    result = request(api, "POST", endpoint, data=params, files={"file": (path.name, data, mime)}).json()
    require(result["blob_sha256"] == digest(data) and result["drawer_id"] == drawer,
            "写入结果与本地内容不一致")
    return result


def snapshot(root, state):
    # Build Git objects from checked bytes only. Never stage arbitrary worktree files or run filters.
    pointers, entries = {}, []
    for name, info in sorted(state["files"].items()):
        if info["pointer"]:
            pointers[name] = {k: info[k] for k in ("id", "version", "size", "sha256")}
            continue
        path = checked(root / "files" / safe_name(name))
        require(path.exists(), f"本地缺少 {name}，请先恢复，删除不会同步")
        data = path.read_bytes()
        require(digest(data) == info["sha256"], "文件在同步中被修改，请重试")
        entries.append((f"files/{name}", data))
    manifest = root / ".drawerhub/blobs.json"
    save(manifest, pointers)
    entries.append((".drawerhub/blobs.json", manifest.read_bytes()))
    git(root, "read-tree", "--empty")
    for path, data in entries:
        oid = git(root, "hash-object", "-w", "--stdin", data=data)
        git(root, "update-index", "--add", "--cacheinfo", "100644", oid, path)
    tree = git(root, "write-tree")
    parent = state.get("head")
    if not parent or tree != git(root, "rev-parse", parent + "^{tree}"):
        commit = git(root, "-c", "user.name=Drawer Hub", "-c", "user.email=sync@drawer.invalid",
                     "commit-tree", tree, *(["-p", parent] if parent else []), "-m", "Sync drawer")
        git(root, "update-ref", "HEAD", commit, parent or "0" * len(commit))
        state["head"] = commit
        save(root / ".git/drawer.json", state)
    if state["remote"]:
        git(root, "push", "origin", state["head"] + ":refs/heads/" + state["branch"])


def conflict_copy(path, data):
    copy = f"{path.stem}.conflict-{time.time_ns()}{path.suffix}"
    write(path.parent / safe_name(copy), data)
    return copy


def reconcile(root, api, state, resolve=None):
    drawer, branch = state["drawer"], state["branch"]
    manifest = request(api, "GET", f"drawers/{drawer}/sync-policy").json()
    require(manifest.get("drawer_id") == drawer, "同步策略与绑定抽屉不匹配")
    policy = manifest.get("publish_policy")
    require(policy in ("auto_publish", "post_audit", "pre_audit"), "未知发布策略，已停止同步")
    review = policy == "pre_audit"
    require(not review or branch.startswith("submissions/"), "预审抽屉仅支持 submissions/ 分支")
    rows = request(api, "GET", f"drawers/{drawer}/assets", params={"sync": "true"}).json()
    base, conflicts = state["files"], state["conflicts"]
    existing = {v["id"]: name for name, v in base.items()}
    remote = {}
    for row in rows:
        if row["publish_status"] != "published" or not row["can_download"]:
            continue
        require(row["drawer_id"] == drawer, "抽屉不匹配")
        name = safe_name(existing.get(row["id"], row["title"]))
        require(".conflict-" not in name and name not in remote and
                (name not in base or base[name]["id"] == row["id"]), "远端重名，请先在工作台改名")
        remote[name] = row
    folder = checked(root / "files", True)
    local = {safe_name(p.name) for p in folder.iterdir() if checked(p) and ".conflict-" not in p.name}
    names = local | set(remote) | set(base)
    require(len({n.casefold() for n in names}) == len(names), "存在大小写重名")
    missing = set(base).difference(remote)
    require(all(base[name].get("pending") for name in missing), "有文件已撤权或移出，已停止同步")
    require(not missing, "文件尚未通过审核或已不可见，请在工作台确认 " + ", ".join(sorted(missing)))
    if resolve:
        require(resolve[1] in ("local", "remote", "merge"), "未知冲突处理方式")
        require(resolve[0] in conflicts, "找不到冲突记录")
    for name in sorted(names):
        path = checked(folder / safe_name(name))
        row, old = remote.get(name), base.get(name, {})
        data = path.read_bytes() if path.exists() else None
        sha = digest(data) if data is not None else None
        if row:
            info = metadata(row)
            decision = resolve[1] if resolve and resolve[0] == name else None
            if name in conflicts:
                if info != conflicts[name]["remote"]:
                    copy = conflict_copy(path, read_remote(api, row))
                    conflicts[name] = dict(remote=info, local=sha, copy=copy)
                    save(root / ".git/drawer.json", state)
                    continue
                if not decision:
                    continue
                require(data is not None, "请先恢复本地文件")
                if decision == "remote":
                    conflict_copy(path, data)
                    write(path, read_remote(api, row), sha)
                    sha = info["sha256"]
                if decision == "merge":
                    require(sha != conflicts[name]["local"], "请先把人工合并结果保存到原文件")
            if sha != info["sha256"] and not decision:
                if data is None or sha == old.get("sha256"):
                    if not info["pointer"] or data is not None:
                        write(path, read_remote(api, row), sha)
                    sha = info["sha256"]
                elif info["sha256"] != old.get("sha256"):
                    copy = conflict_copy(path, read_remote(api, row))
                    conflicts[name] = dict(remote=info, local=sha, copy=copy)
                    save(root / ".git/drawer.json", state)
                    continue
        if not row or sha != info["sha256"]:
            row = upload(api, path, drawer, data, row)
            info = metadata(row)
        if row["publish_status"] != "published":
            info["pending"] = True
        base[name] = info
        conflicts.pop(name, None)
        save(root / ".git/drawer.json", state)
        require(row["publish_status"] == "published" or branch.startswith("submissions/"),
                "审批策略变更，禁止提交")
    require(not conflicts, "请处理冲突 " + ", ".join(conflicts))
    snapshot(root, state)


def run(root, resolve=None, transport=None):
    admin = checked(root / ".git", True)
    checked(root / ".drawerhub", True)
    with closing(sqlite3.connect(checked(admin / "sync.lock"), timeout=0)) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        state = json.loads(checked(admin / "drawer.json").read_text("utf-8"))
        require(git(root, "symbolic-ref", "HEAD") == "refs/heads/" + state["branch"], "分支已变化")
        require(git(root, "for-each-ref", "--format=%(objectname)", "refs/heads/" + state["branch"])
                == state.get("head", ""), "请使用专用工作副本，禁止手动提交")
        if state["remote"]:
            require(git(root, "remote", "get-url", "--push", "--all", "origin") == state["remote"],
                    "远端已变化")
        with httpx.Client(base_url=state["url"] + "/api/v1/", timeout=60, trust_env=False,
                          transport=transport, headers={"Authorization": "Bearer " + os.environ["DRAWER_TOKEN"]}) as api:
            reconcile(root, api, state, resolve)


def accept_event(root, body, signature, secret):
    require(len(body) <= 1024 and len(secret) >= 32, "请求无效")
    expected = "sha256=" + hmac.digest(secret, body, "sha256").hex()
    require(isinstance(signature, str) and signature.isascii() and hmac.compare_digest(expected, signature), "签名无效")
    event = json.loads(body)
    now = int(time.time())
    require(isinstance(event, dict) and set(event) == {"id", "timestamp"}
            and type(event["timestamp"]) is int and abs(now - event["timestamp"]) <= 300
            and isinstance(event["id"], str), "事件无效或过期")
    event_id = str(UUID(event["id"]))
    with closing(sqlite3.connect(checked(checked(root / ".git", True) / "events.db"))) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS events (id TEXT PRIMARY KEY, expires INTEGER)")
        db.execute("DELETE FROM events WHERE expires < ?", (now,))
        require(db.execute("INSERT OR IGNORE INTO events VALUES (?, ?)",
                           (event_id, event["timestamp"] + 300)).rowcount, "重复事件")


def listener(root, port, secret):
    require(len(secret) >= 32, "Webhook 密钥至少 32 字节")

    class Hook(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass  # Never log untrusted request paths or query parameters.

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                require(self.path == "/sync" and 0 < length <= 1024
                        and not self.headers.get("Transfer-Encoding"), "请求无效")
                body = self.rfile.read(length)
                require(len(body) == length, "请求不完整")
                accept_event(root, body, self.headers.get("X-Drawer-Signature", ""), secret)
            except (ValueError, TypeError, OSError, sqlite3.Error, RecursionError):
                self.send_error(400)
                return
            try:
                run(root)
            except (OSError, ValueError, KeyError, httpx.HTTPError, sqlite3.Error, subprocess.SubprocessError):
                self.send_error(409)
                return
            self.send_response(204)
            self.end_headers()

    return HTTPServer(("127.0.0.1", port), Hook)


def main(args=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--root", type=Path, default=Path.cwd())
    commands = cli.add_subparsers(dest="action", required=True)
    setup = commands.add_parser("init")
    setup.add_argument("url")
    setup.add_argument("drawer")
    setup.add_argument("--branch", default="main")
    setup.add_argument("--remote")
    commands.add_parser("sync")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("file")
    resolve.add_argument("choice", choices=["local", "remote", "merge"])
    commands.add_parser("serve").add_argument("--port", type=int, default=8921)
    options = cli.parse_args(args)
    root = checked(options.root.absolute(), True)
    try:
        if options.action == "init":
            root.mkdir(parents=True, exist_ok=True)
            init(root, options.url, options.drawer, options.branch, options.remote)
        elif options.action == "serve":
            require(os.getenv("DRAWER_TOKEN"), "缺少 DRAWER_TOKEN")
            with listener(root, options.port, os.environ["DRAWER_WEBHOOK_SECRET"].encode()) as server:
                server.serve_forever()
        else:
            run(root, (safe_name(options.file), options.choice) if options.action == "resolve" else None)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        code = {401: 10, 403: 11, 409: 13}.get(status, 1)
        if status == 403 and exc.request.method == "POST" and exc.request.url.path.endswith("/versions"):
            code = 12
        cli.exit(code, f"同步请求失败 (HTTP {status})\n")
    except (ValueError, OSError, KeyError, httpx.HTTPError, sqlite3.Error, subprocess.SubprocessError) as exc:
        cli.exit(1, f"同步失败 {exc}\n")


if __name__ == "__main__":
    main()
