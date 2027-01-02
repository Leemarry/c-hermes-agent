"""Tests for Doc 32 Phase 3: Harness outbound desktop worker reverse bridge & 10-layer guardrails."""
from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from app.desktop_bridge import (
    validate_bridge_command,
    validate_bridge_relative_path,
    validate_bridge_tool_request,
)
from app.kernel_client import KernelClientError
from app.main import create_app
from app.store import MemoryChatStore


class _FakeKernelForDesktop:
    def __init__(self) -> None:
        self.devices: dict[str, dict] = {
            'dh_desk_valid_token_device_1_abcdef': {
                'device': {
                    'id': 'dev-1',
                    'device_name': '办公室主力机',
                    'platform': 'windows',
                    'allowed_root_label': 'Q2工作目录',
                    'policy': {
                        'workspace_mode': 'single_dir_whitelist',
                        'require_confirm_write': True,
                        'require_confirm_exec': True,
                    },
                },
                'tenant_id': 'tenant-1',
                'user_id': 'user-a',
            },
            'dh_desk_valid_token_device_2_abcdef': {
                'device': {
                    'id': 'dev-2',
                    'device_name': '出差笔记本',
                    'platform': 'macos',
                    'allowed_root_label': '汇报目录',
                    'policy': {
                        'workspace_mode': 'single_dir_whitelist',
                        'require_confirm_write': True,
                        'require_confirm_exec': True,
                    },
                },
                'tenant_id': 'tenant-1',
                'user_id': 'user-a',
            },
        }
        self.audits: list[dict] = []

    async def me(self, token: str) -> dict:
        if token == 'user-a-jwt':
            return {'id': 'user-a', 'tenant_id': 'tenant-1', 'username': 'alice', 'display_name': 'Alice'}
        if token == 'user-b-jwt':
            return {'id': 'user-b', 'tenant_id': 'tenant-1', 'username': 'bob', 'display_name': 'Bob'}
        raise KernelClientError('unauthorized', status_code=401)

    async def verify_desktop_device(self, *, device_token: str) -> dict:
        row = self.devices.get(device_token)
        if not row:
            raise KernelClientError('桌面设备未绑定或已被吊销', status_code=403)
        return row

    async def record_desktop_bridge_audit(self, **kwargs) -> dict:
        self.audits.append(dict(kwargs))
        return {'recorded': True}


def test_p3_10_layer_path_and_command_guardrails():
    assert validate_bridge_relative_path('reports/q2-summary.md') == 'reports/q2-summary.md'
    for bad_path in (
        '',
        '../outside.txt',
        'sub/../../etc/passwd',
        '/etc/passwd',
        'C:\\Windows\\win.ini',
        '\\\\server\\share\\file.txt',
        '~/.ssh/id_rsa',
        '%USERPROFILE%/notes.md',
        '$HOME/secret.txt',
        'CON.txt',
        'notes.md:ads',
        '.git/config',
        'node_modules/a/index.js',
        '.env',
        '.env.local',
        'secret.local.md',
        'private.pem',
        'id_ed25519',
    ):
        with pytest.raises(ValueError):
            validate_bridge_relative_path(bad_path)

    assert validate_bridge_command('git status') == 'git status'
    for bad_cmd in ('', 'git status && rm -rf /', 'echo a | sh', 'rm -rf .', 'powershell -enc abc', 'cat /etc/passwd'):
        with pytest.raises(ValueError):
            validate_bridge_command(bad_cmd)

    # Security redlines reject full_disk, require_confirm_write=False, and auto_approve=True
    safe_policy = {
        'workspace_mode': 'single_dir_whitelist',
        'require_confirm_write': True,
        'require_confirm_exec': True,
    }
    with pytest.raises(ValueError):
        validate_bridge_tool_request(
            tool_name='write_file',
            arguments={'relative_path': 'a.md', 'content': 'hi', 'auto_approve': True},
            policy=safe_policy,
        )
    with pytest.raises(ValueError):
        validate_bridge_tool_request(
            tool_name='read_file',
            arguments={'relative_path': 'a.md'},
            policy={'workspace_mode': 'full_disk', 'require_confirm_write': True, 'require_confirm_exec': True},
        )


@pytest.mark.asyncio
async def test_p3_outbound_multi_device_reconnect_approval_gate_and_audit():
    fake_kernel = _FakeKernelForDesktop()
    app = create_app(store=MemoryChatStore(), kernel=fake_kernel)
    tok1 = 'dh_desk_valid_token_device_1_abcdef'
    tok2 = 'dh_desk_valid_token_device_2_abcdef'

    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        # 1. Connect two devices + reconnect dev-1
        c1 = await client.post('/api/harness/desktop/worker/connect', headers={'X-Device-Token': tok1}, json={})
        assert c1.status_code == 200 and c1.json()['reconnect_count'] == 0
        c1_re = await client.post('/api/harness/desktop/worker/connect', headers={'X-Device-Token': tok1}, json={})
        assert c1_re.status_code == 200 and c1_re.json()['reconnect_count'] == 1
        c2 = await client.post('/api/harness/desktop/worker/connect', headers={'X-Device-Token': tok2}, json={})
        assert c2.status_code == 200

        # Invalid device token rejected 403
        bad = await client.post('/api/harness/desktop/worker/connect', headers={'X-Device-Token': 'dh_desk_invalid_9999999999'}, json={})
        assert bad.status_code == 403

        # User A sees 2 online devices; User B sees 0 and cannot dispatch to User A's device (403)
        list_a = await client.get('/api/harness/desktop/devices', headers={'Authorization': 'Bearer user-a-jwt'})
        assert list_a.status_code == 200 and len(list_a.json()['devices']) == 2
        list_b = await client.get('/api/harness/desktop/devices', headers={'Authorization': 'Bearer user-b-jwt'})
        assert list_b.status_code == 200 and len(list_b.json()['devices']) == 0

        cross_user = await client.post(
            '/api/harness/desktop/devices/dev-1/dispatch',
            headers={'Authorization': 'Bearer user-b-jwt'},
            json={'tool_name': 'list_files', 'arguments': {}},
        )
        assert cross_user.status_code == 403

        # 2. Path traversal blocked BEFORE dispatch & audited
        traversal = await client.post(
            '/api/harness/desktop/devices/dev-1/dispatch',
            headers={'Authorization': 'Bearer user-a-jwt'},
            json={'tool_name': 'read_file', 'arguments': {'relative_path': '../.env'}},
        )
        assert traversal.status_code == 400
        assert any(a['decision'] == 'blocked' and a['result'] == 'denied' for a in fake_kernel.audits)

        # 3. Write rejected when desktop native confirmation dialog returns Deny -> 403
        async def _worker_deny():
            polled = await client.post('/api/harness/desktop/worker/poll', headers={'X-Device-Token': tok1}, json={'wait_seconds': 2.0})
            task = polled.json()['task']
            assert task is not None and task['require_native_confirm'] is True
            await client.post(
                '/api/harness/desktop/worker/result',
                headers={'X-Device-Token': tok1},
                json={'request_id': task['request_id'], 'ok': False, 'decision': 'deny', 'approval_confirmed': False, 'error': '用户点击了拒绝'},
            )

        deny_resp, _ = await asyncio.gather(
            client.post(
                '/api/harness/desktop/devices/dev-1/dispatch',
                headers={'Authorization': 'Bearer user-a-jwt'},
                json={'tool_name': 'write_file', 'arguments': {'relative_path': 'draft.md', 'content': 'hello'}},
            ),
            _worker_deny(),
        )
        assert deny_resp.status_code == 403

        # 4. Write succeeds ONLY when desktop native confirmation returns Allow + approval_confirmed=True
        async def _worker_allow():
            polled = await client.post('/api/harness/desktop/worker/poll', headers={'X-Device-Token': tok1}, json={'wait_seconds': 2.0})
            task = polled.json()['task']
            assert task is not None and task['tool_name'] == 'write_file'
            await client.post(
                '/api/harness/desktop/worker/result',
                headers={'X-Device-Token': tok1},
                json={'request_id': task['request_id'], 'ok': True, 'decision': 'allow', 'approval_confirmed': True, 'output': {'written': 'draft.md'}},
            )

        allow_resp, _ = await asyncio.gather(
            client.post(
                '/api/harness/desktop/devices/dev-1/dispatch',
                headers={'Authorization': 'Bearer user-a-jwt'},
                json={'tool_name': 'write_file', 'arguments': {'relative_path': 'draft.md', 'content': 'hello'}},
            ),
            _worker_allow(),
        )
        assert allow_resp.status_code == 200
        assert allow_resp.json()['ok'] is True
        assert allow_resp.json()['approval_confirmed'] is True
        assert any(a['tool_name'] == 'write_file' and a['decision'] == 'allow' and a['approval_confirmed'] for a in fake_kernel.audits)
