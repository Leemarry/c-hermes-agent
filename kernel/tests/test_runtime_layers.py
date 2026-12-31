from pathlib import Path
import pytest
from app.services.runtime_layers import BwrapSandboxRunner, LocalDirStateStore

def test_state_store_isolates_tenant_and_assistant(tmp_path: Path):
    store = LocalDirStateStore(tmp_path)
    assert store.ensure('tenant-a', 'assistant-a') == tmp_path / 'tenant-a' / 'assistant-a'
    assert store.root('tenant-a', 'assistant-b') != store.root('tenant-a', 'assistant-a')
    with pytest.raises(ValueError):
        store.root('tenant-a', '../escape')

def test_sandbox_only_exposes_the_calling_workspace(tmp_path):
    runner = BwrapSandboxRunner(LocalDirStateStore(tmp_path))
    cmd = runner.command('tenant-a', 'assistant-a', ['/usr/bin/python3', '-c', 'print(1)'])
    other = runner.command('tenant-a', 'assistant-b', ['/usr/bin/id'])
    assert cmd[cmd.index('--uid')+1] != other[other.index('--uid')+1]
    assert {'--unshare-net', '--unshare-user', '--unshare-pid', '--clearenv', '--new-session'} <= set(cmd)
    assert str(tmp_path / 'tenant-a' / 'assistant-a') in cmd and str(tmp_path) not in cmd
    assert '/home/ubuntu' not in cmd and '/etc' not in cmd
    with pytest.raises(ValueError):
        runner.command('tenant-a', 'assistant-a', [])


def test_store_rejects_linked_parents_and_children(tmp_path, monkeypatch):
    store = LocalDirStateStore(tmp_path)
    store.ensure('a', 'one')
    original_is_symlink = Path.is_symlink
    linked_paths = {tmp_path / 'b', tmp_path / 'a' / 'three' / '.hermes'}
    monkeypatch.setattr(Path, 'is_symlink', lambda path: path in linked_paths or original_is_symlink(path))
    with pytest.raises(ValueError):
        store.ensure('b', 'two')
    (tmp_path / 'a' / 'three').mkdir()
    with pytest.raises(ValueError):
        store.ensure('a', 'three')


def test_hermes_permission_mounts_are_independent(tmp_path):
    home = LocalDirStateStore(tmp_path)
    for grants in [(), ('memories',), ('skills',)]:
        runner = BwrapSandboxRunner(home, persistent=grants)
        cmd = runner.command('org', 'bot', ['/usr/bin/true'])
        assert str(home.root('org','bot')) not in cmd
        for folder in ['memories','skills']:
            assert (str(home.root('org', 'bot') / '.hermes' / folder) in cmd) == (folder in grants)
    with pytest.raises(ValueError):
        BwrapSandboxRunner(home, persistent=('../bots',)).command('org', 'bot', ['true'])
