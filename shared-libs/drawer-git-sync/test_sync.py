import hmac
import json
import time
from uuid import uuid4

import httpx
import pytest
import sync

DRAWER = str(uuid4())
URL = "https://hub.invalid"


class Hub:
    def __init__(self):
        self.asset_id = str(uuid4())
        self.policy = "auto_publish"
        self.policy_mismatch = False
        self.policy_requests = 0
        self.version = 0
        self.posts = []
        self.reads = 0
        self.visible = True
        self.reject = False
        self.set(b"one")

    def set(self, data, name="report.md", mime="text/markdown"):
        self.content = data
        self.version += 1
        self.row = dict(title=name, drawer_id=DRAWER, id=self.asset_id, mime_type=mime,
                        size_bytes=len(data), current_version_num=self.version, can_download=True,
                        blob_sha256=sync.digest(data), publish_status="published")

    def __call__(self, req):
        assert req.headers["authorization"] == "Bearer test-only"
        path = req.url.path.removeprefix("/api/v1/")
        if path == f"drawers/{DRAWER}/sync-policy":
            self.policy_requests += 1
            return httpx.Response(200, json={"drawer_id": str(uuid4()) if self.policy_mismatch else DRAWER,
                                             "publish_policy": self.policy})
        if path == f"drawers/{DRAWER}/assets" and req.method == "GET":
            assert req.url.params["sync"] == "true"
            return httpx.Response(200, json=[self.row] if self.visible else [])
        if path == f"assets/{self.asset_id}/content":
            assert req.url.params["download"] == "true"
            self.reads += 1
            return httpx.Response(200, content=self.content)
        assert req.method == "POST"
        if path == f"assets/{self.asset_id}/versions":
            assert b'name="base_version_num"\r\n\r\n' + str(self.version).encode() in req.content
            assert b'name="expected_drawer_id"\r\n\r\n' + DRAWER.encode() in req.content
        else:
            assert path == f"drawers/{DRAWER}/assets" and not self.visible
        if self.reject:
            return httpx.Response(409)
        data = req.content.split(b'filename="report.md"', 1)[1].split(b"\r\n\r\n", 1)[1].split(b"\r\n--", 1)[0]
        self.posts.append(data)
        self.set(data)
        if self.policy == "pre_audit":
            self.row["publish_status"] = "pending_stage1"
        return httpx.Response(201, json=self.row)


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    root = tmp_path / "work"
    root.mkdir()
    hub = Hub()
    monkeypatch.setenv("DRAWER_TOKEN", "test-only")
    return root, hub, root / "files/report.md"


def run(root, hub, choose=None):
    sync.run(root, ("report.md", choose) if choose else None, httpx.MockTransport(hub))


def test_private_git_remote_and_revocation(checkout):
    root, hub, path = checkout
    bare = root.parent / "bare.git"
    sync.git(root, "init", "-q", "--bare", bare.as_posix())
    sync.init(root, URL, DRAWER, "main", bare.as_posix())
    run(root, hub)
    path.write_bytes(b"two")
    run(root, hub)
    run(root, hub)
    assert sync.git(bare, "show", "main:files/report.md") == "two"
    assert sync.git(bare, "rev-list", "--count", "main") == "2"
    assert hub.posts == [b"two"]
    assert hub.policy_requests == 3
    hub.visible = False
    path.write_bytes(b"three")
    with pytest.raises(ValueError, match="撤权"):
        run(root, hub)
    assert hub.posts == [b"two"]
    sync.git(root, "switch", "-c", "other")
    with pytest.raises(ValueError, match="分支"):
        run(root, hub)


@pytest.mark.parametrize("name", ["../a", ".git", "x\\b", "a:b", "NUL.txt", "test.", "-x", "a\nb"])
def test_unsafe_names(name):
    with pytest.raises(ValueError):
        sync.safe_name(name)


def test_link_and_busy_version(checkout):
    root, hub, path = checkout
    sync.init(root, URL, DRAWER, "main")
    run(root, hub)
    path.write_bytes(b"local")
    hub.reject = True
    with pytest.raises(httpx.HTTPStatusError, match="409"):
        run(root, hub)
    assert path.read_bytes() == b"local"
    (root / "link").hardlink_to(path)
    with pytest.raises(ValueError, match="路径"):
        run(root, hub)


@pytest.mark.parametrize("choice", ["local", "remote", "merge"])
def test_conflicts(checkout, choice):
    root, hub, path = checkout
    sync.init(root, URL, DRAWER, "main")
    run(root, hub)
    path.write_bytes(b"local")
    hub.set(b"two")
    with pytest.raises(ValueError, match="冲突"):
        run(root, hub)
    hub.set(b"three")
    with pytest.raises(ValueError, match="冲突"):
        run(root, hub, choice)
    assert path.read_bytes() == b"local"
    if choice == "merge":
        with pytest.raises(ValueError, match="合并"):
            run(root, hub, choice)
        path.write_bytes(b"both")
    run(root, hub, choice)
    expected = {"local": b"local", "remote": b"three", "merge": b"both"}[choice]
    assert path.read_bytes() == hub.content == expected
    copies = {p.read_bytes() for p in path.parent.glob("*.conflict-*.md")}
    assert copies == {b"two", b"three"} | ({b"local"} if choice == "remote" else set())
    assert "conflict-" not in sync.git(root, "ls-tree", "-r", "HEAD")


def test_blob_pointer(checkout):
    root, hub, _ = checkout
    hub.set(bytes(1048577), "video.mp4", "video/mp4")
    sync.init(root, URL, DRAWER, "main")
    run(root, hub)
    manifest = json.loads(sync.git(root, "show", "HEAD:.drawerhub/blobs.json"))
    assert manifest["video.mp4"]["sha256"] == sync.digest(hub.content)
    assert hub.reads == 0 and not list((root / "files").iterdir())


@pytest.mark.parametrize("branch", ["main", "submissions/me"])
def test_pre_audit(checkout, branch):
    root, hub, path = checkout
    hub.policy = "pre_audit"
    hub.visible = False
    sync.init(root, URL, DRAWER, branch)
    path.write_bytes(b"submitted")
    if branch == "main":
        with pytest.raises(ValueError, match="分支"):
            run(root, hub)
        assert not hub.posts
        return
    run(root, hub)
    with pytest.raises(ValueError, match="审核"):
        run(root, hub)
    assert hub.posts == [b"submitted"]
    hub.visible = True
    hub.row["publish_status"] = "published"
    run(root, hub)
    assert hub.posts == [b"submitted"]


@pytest.mark.parametrize("policy, expected", [("unknown", "未知发布策略"), ("pre_audit", "预审抽屉")])
def test_sync_policy_fails_closed_before_assets(checkout, policy, expected):
    root, hub, _ = checkout
    hub.policy = policy
    hub.visible = False
    sync.init(root, URL, DRAWER, "main")
    with pytest.raises(ValueError, match=expected):
        run(root, hub)
    assert hub.policy_requests == 1
    assert hub.reads == 0 and not hub.posts


def test_sync_policy_must_match_bound_drawer(checkout):
    root, hub, _ = checkout
    hub.policy_mismatch = True
    sync.init(root, URL, DRAWER, "main")
    with pytest.raises(ValueError, match="不匹配"):
        run(root, hub)
    assert hub.policy_requests == 1 and not hub.posts


def test_hook_signature_expiry_replay(checkout):
    root, hub, _ = checkout
    sync.init(root, URL, DRAWER, "main")
    secret = b"x" * 32
    def send(offset, key=secret, **extra):
        data = json.dumps(dict(id=hub.asset_id, timestamp=int(time.time()) + offset, **extra)).encode()
        sync.accept_event(root, data, "sha256=" + hmac.digest(key, data, "sha256").hex(), secret)
    for offset in (301, -301):
        with pytest.raises(ValueError):
            send(offset)
    with pytest.raises(ValueError):
        send(0, b"invalid")
    with pytest.raises(ValueError):
        send(0, branch="other")
    send(0)
    with pytest.raises(ValueError, match="重复"):
        send(0)
