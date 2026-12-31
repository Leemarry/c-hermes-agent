"""Import explicitly exported notes from a dedicated, local drop folder."""
import argparse
import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import time
from uuid import UUID

import httpx

LIMIT = 1024 * 1024


def batches(folder, db, api, drawer):
    db.execute("CREATE TABLE IF NOT EXISTS imported (digest TEXT PRIMARY KEY)")
    for file in sorted(folder.iterdir()):
        if file.suffix.lower() not in (".md", ".txt") or file.name.startswith("."):
            continue
        if file.is_symlink() or not file.is_file() or file.stat().st_nlink != 1:
            continue
        stat = file.stat()
        if not 0 < stat.st_size <= LIMIT or stat.st_mtime > time.time() - 3:
            continue
        with file.open("rb") as source:
            data = source.read(LIMIT + 1)
        if (len(data) != stat.st_size or file.stat().st_mtime_ns != stat.st_mtime_ns
                or b"\x00" in data or not data.decode("utf-8-sig").strip()):
            continue
        key = hashlib.sha256(data).hexdigest()
        with db:
            if not db.execute("INSERT OR IGNORE INTO imported VALUES (?)", (key,)).rowcount:
                continue
            response = api.post(f"drawers/{drawer}/assets", files={"file": (file.name, data, "text/plain")})
            response.raise_for_status()
            if response.json()["drawer_id"] != drawer:
                raise ValueError("抽屉不一致")
        print("已提交一份手动导出的资料", flush=True)


def watch(folder, hub, token, drawer, once):
    url = httpx.URL(hub)
    if (not token.strip() or not url.host or url.userinfo or url.query or url.fragment or
            not (url.scheme == "https" or url.scheme == "http" and url.host in ("127.0.0.1", "::1", "localhost"))):
        raise ValueError("请使用 HTTPS 或本机地址")
    if folder.is_symlink() or folder.is_junction() or not folder.is_dir() or folder.resolve() == Path.home():
        raise ValueError("请选择专用中转目录")
    drawer = str(UUID(drawer))
    state = folder / ".imports.sqlite"
    if state.is_symlink() or (state.exists() and (not state.is_file() or state.stat().st_nlink != 1)):
        raise ValueError("本地记录文件无效")
    db = sqlite3.connect(state)
    try:
        with httpx.Client(base_url=hub.rstrip("/") + "/api/v1/", headers={"Authorization": "Bearer " + token},
                          trust_env=False, follow_redirects=False, timeout=60) as api:
            while True:
                batches(folder, db, api, drawer)
                if once:
                    return
                time.sleep(5)
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inbox", type=Path)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        watch(args.inbox, os.environ["DRAWER_HUB_URL"], os.environ["DRAWER_AGENT_TOKEN"],
              os.environ["DRAWER_ID"], args.once)
    except (OSError, sqlite3.Error, httpx.HTTPError, httpx.InvalidURL, TypeError, ValueError, KeyError) as exc:
        sys.exit(f"导入停止 ({type(exc).__name__})，请核对专用目录、上传授权及中枢记录。")
