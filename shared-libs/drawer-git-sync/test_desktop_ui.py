import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

import desktop_ui as ui
import sync


def test_binding_initial_sync_and_conflict(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    binding = ui.binding_for("https://hub.example", str(uuid4()), root, "main")
    settings = tmp_path / "settings.json"
    ui.save_binding(settings, binding)
    assert json.loads(settings.read_text()) == binding
    calls = []

    def run(args, **kwargs):
        assert not kwargs["shell"] and "session-token" not in args
        assert kwargs["env"]["DRAWER_TOKEN"] == "session-token"
        calls.append(args[6:])
        return SimpleNamespace(returncode=0)

    with monkeypatch.context() as patch:
        patch.setattr(ui.subprocess, "run", run)
        ui.synchronize(binding, "session-token")
    assert calls == [["init", binding["url"], binding["drawer"], "--branch", "main"], ["sync"]]
    sync.init(root, binding["url"], binding["drawer"], "main")
    assert ui.command(binding)[6:] == ["sync"]
    marker = root / ".git" / "drawer.json"
    state = ui.metadata(binding)
    state["conflicts"] = {"note.txt": {}}
    marker.write_text(json.dumps(state))
    assert ui.command(binding, ("note.txt", "local"))[6:] == ["resolve", "note.txt", "local"]
    with pytest.raises(ValueError):
        ui.command(binding, ("unknown.txt", "remote"))
    with pytest.raises(ValueError):
        ui.metadata(dict(binding, drawer=str(uuid4())))
    marker.write_text("[]")
    with pytest.raises(ValueError):
        ui.metadata(binding)


def test_rejects_untrusted_directories_and_origins(tmp_path):
    drawer = str(uuid4())
    for origin in ("http://hub.example", "https://user@hub.example", "https://hub.example/path"):
        with pytest.raises(ValueError):
            ui.binding_for(origin, drawer, tmp_path, "main")
    (tmp_path / "existing.txt").touch()
    binding = ui.binding_for("https://hub.example", drawer, tmp_path, "main")
    with pytest.raises(ValueError):
        ui.command(binding)


def test_setup_clipboard_is_bound_to_workspace_and_excludes_secrets():
    origin = "https://hub.example"
    data = dict(url=origin, drawer=str(uuid4()), name="产品资料", branch="submissions/my-device")
    def parse(payload):
        return ui.parse_setup("drawer-sync:" + json.dumps(payload), origin + "/")
    assert parse(data) == data
    for changes in (dict(url="https://other.example"), dict(drawer="bad"), dict(token="secret"),
                    dict(branch="../unsafe"), dict(name="line\nbreak")):
        with pytest.raises(ValueError):
            parse(dict(data, **changes))
    with pytest.raises(ValueError):
        ui.parse_setup("unrelated clipboard", origin)


@pytest.mark.parametrize("status,path,code,label", [
    (401, "sync-policy", 10, "凭证无效"),
    (403, "sync-policy", 11, "成员资格"),
    (403, "assets/test/versions", 12, "编辑员"),
    (409, "assets/test/versions", 13, "重新同步"),
])
def test_sync_denials(tmp_path, monkeypatch, capsys, status, path, code, label):
    import httpx

    def denied(*args):
        request = httpx.Request("POST", "https://hub.example/" + path)
        httpx.Response(status, request=request, text="private detail").raise_for_status()

    monkeypatch.setattr(sync, "run", denied)
    with pytest.raises(SystemExit) as error:
        sync.main(["--root", str(tmp_path), "sync"])
    assert error.value.code == code
    assert "private detail" not in capsys.readouterr().err
    binding = ui.binding_for("https://hub.example", str(uuid4()), tmp_path, "main")
    monkeypatch.setattr(ui.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(returncode=code))
    with pytest.raises(ValueError, match=label):
        ui.synchronize(binding, "test")
