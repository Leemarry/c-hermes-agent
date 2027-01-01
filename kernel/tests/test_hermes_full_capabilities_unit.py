"""Unit tests for full Hermes native tools, workspace isolation/quota, signed artifacts, and channel media."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.schemas.steward import RuntimeChatRequest, StewardContextOut
from app.services import steward_runtime_service as rt
from app.services.runtime_layers import BwrapSandboxRunner, LocalDirStateStore
from app.services.signed_link_service import make_signed_artifact_path, verify_signed_artifact_token
from app.services.steward_service import StewardAccess


def _fake_access(*, mode: str = 'personal_hosted_mode', allowed_tools=None, slots=None, drawer_ids=None) -> StewardAccess:
    d_ids = list(drawer_ids or [uuid4()])
    tools = list(allowed_tools or ['kb_federated_search', 'schedule_create', 'doc_read'])
    ext_slots = list(slots if slots is not None else ['assistant:memory', 'assistant:skills'])
    ctx = StewardContextOut(
        mode=mode,
        drawer_ids=d_ids,
        allowed_tools=tools,
        tool_drawer_ids={t: d_ids for t in tools},
        allowed_extension_slots=ext_slots,
    )
    scopes = {k: set(d_ids) for k in ext_slots}
    return StewardAccess(
        user=SimpleNamespace(id=uuid4()),
        binding=SimpleNamespace(id=uuid4()),
        context=ctx,
        scopes=scopes,
        grant_ids={},
        global_scopes=set(),
    )


def _req(tools, messages=None):
    return RuntimeChatRequest.model_validate({
        'context': {
            'platform': 'feishu_dm',
            'external_chat_id': 'oc_1',
            'sender_external_id': 'ou_1',
            'target_mount_id': str(uuid4()),
        },
        'messages': messages or [{'role': 'user', 'content': '帮我生成一个 hello.txt'}],
        'tools': tools,
    })


def test_handwritten_hermes_tools_patch_removed():
    assert not hasattr(rt, '_hermes_tools')


def test_personal_dm_allows_native_hermes_tools_with_real_schemas():
    access = _fake_access(mode='personal_hosted_mode')
    terminal_schema = {
        'type': 'object',
        'properties': {'command': {'type': 'string'}},
        'required': ['command'],
    }
    body = _req([
        {'type': 'function', 'function': {'name': 'kb_federated_search', 'description': 'SPOOFED', 'parameters': {'type': 'object'}}},
        {'type': 'function', 'function': {'name': 'terminal', 'description': 'Run shell command in /workspace', 'parameters': terminal_schema}},
        {'type': 'function', 'function': {'name': 'write_file', 'description': 'Write file', 'parameters': {'type': 'object', 'properties': {'path': {'type': 'string'}}}}},
        {'type': 'function', 'function': {'name': 'web_search', 'description': 'Search web', 'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}}}}},
        {'type': 'function', 'function': {'name': 'memory', 'description': 'Memory tool', 'parameters': {'type': 'object'}}},
    ])
    exposed = rt.validate_runtime_request(body, access)
    assert exposed == ['kb_federated_search', 'terminal', 'write_file', 'web_search', 'memory']

    upstream_tools = rt._canonical_tools(exposed, 'openai_chat', body)
    by_name = {t['function']['name']: t['function'] for t in upstream_tools}
    # Hub MCP tool MUST keep Kernel's authoritative description (never spoofed by sandbox)
    assert by_name['kb_federated_search']['description'] != 'SPOOFED'
    # Native Hermes tool preserves its real schema
    assert by_name['terminal']['description'] == 'Run shell command in /workspace'
    assert by_name['terminal']['parameters'] == terminal_schema
    assert by_name['web_search']['description'] == 'Search web'


def test_group_mode_still_blocks_native_sandbox_tools():
    access = _fake_access(mode='group_mode', slots=[])
    body = _req([
        {'type': 'function', 'function': {'name': 'terminal', 'description': 'shell', 'parameters': {'type': 'object'}}},
    ])
    with pytest.raises(HTTPException) as exc:
        rt.validate_runtime_request(body, access)
    assert exc.value.status_code == 403


def test_revoked_memory_or_skills_still_blocked_even_in_personal_dm():
    access = _fake_access(mode='personal_hosted_mode', slots=[])
    for tool_name in ('memory', 'skills_list', 'skill_manage'):
        body = _req([{'type': 'function', 'function': {'name': tool_name, 'description': 'x', 'parameters': {'type': 'object'}}}])
        with pytest.raises(HTTPException) as exc:
            rt.validate_runtime_request(body, access)
        assert exc.value.status_code == 403


def test_bwrap_persistent_workspace_isolation_quota_and_egress_socket(tmp_path):
    store = LocalDirStateStore(tmp_path / 'state')
    hub_sock = tmp_path / 'hub.sock'
    egress_sock = tmp_path / 'egress.sock'
    hub_sock.write_text('x')
    egress_sock.write_text('x')
    runner = BwrapSandboxRunner(
        store, timeout_seconds=60, proxy_socket=hub_sock, egress_socket=egress_sock,
        persistent=('workspace', 'memories'), workspace_quota_bytes=1024,
    )
    cmd = runner.command('tenant-a', 'mount-1', ['/usr/bin/python3', '-V'])
    # Workspace persisted, .hermes overlaid with tmpfs, memories bound, skills NOT bound, egress bound
    assert '--unshare-net' in cmd
    assert '/workspace' in cmd and '--tmpfs' in cmd and '/workspace/.hermes' in cmd
    assert '/workspace/.hermes/memories' in cmd
    assert '/workspace/.hermes/skills' not in cmd
    assert '/run/egress.sock' in cmd
    assert '/etc/ssl/private' not in cmd

    # Quota exceeded (> 1024 bytes) raises ValueError cleanly
    ws = store.root('tenant-a', 'mount-1') / 'workspace'
    (ws / 'big.bin').write_bytes(b'a' * 2048)
    with pytest.raises(ValueError, match='配额'):
        runner.command('tenant-a', 'mount-1', ['/usr/bin/python3', '-V'])


def test_signed_artifact_token_roundtrip_and_tamper_rejection():
    aid, tid, uid = uuid4(), uuid4(), uuid4()
    path = make_signed_artifact_path(aid, tid, uid, filename='demo.html', mime_type='text/html', ttl_seconds=300, now_ts=1000)
    assert path.startswith(f'/api/v1/stewards/runtime/artifacts/{aid}?')
    from urllib.parse import parse_qs, urlsplit
    qs = parse_qs(urlsplit(path).query)
    exp = int(qs['exp'][0])
    sig = qs['sig'][0]
    assert verify_signed_artifact_token(aid, tid, uid, exp, sig, now_ts=1100) is True
    assert verify_signed_artifact_token(aid, tid, uid, exp, sig, now_ts=1301) is False  # expired
    assert verify_signed_artifact_token(aid, tid, uuid4(), exp, sig, now_ts=1100) is False  # wrong user
    assert verify_signed_artifact_token(aid, uuid4(), uid, exp, sig, now_ts=1100) is False  # wrong tenant
    assert verify_signed_artifact_token(aid, tid, uid, exp, '0' * 40, now_ts=1100) is False  # bad sig


def test_weixin_media_delivery_routes_file_and_image_and_blocks_ssrf(monkeypatch):
    hub_dir = Path(__file__).resolve().parents[2] / 'integrations' / 'hermes-drawer-hub'
    if str(hub_dir) not in sys.path:
        sys.path.insert(0, str(hub_dir))

    sent_items_calls = []

    class FakeWx:
        ILINK_BASE_URL = 'https://ilinkai.weixin.qq.com'
        WEIXIN_CDN_BASE_URL = 'https://novac2c.cdn.weixin.qq.com/c2c'
        LONG_POLL_TIMEOUT_MS = 35000
        EP_GET_QR_STATUS = 'ilink/bot/get_qrcode_status'
        MEDIA_IMAGE = 1
        MEDIA_VIDEO = 2
        MEDIA_FILE = 3

        @staticmethod
        def _encrypt_file_to_fd(src_path, dest, key):
            data = Path(src_path).read_bytes()
            dest.write(data)
            return len(data), 'deadbeef', len(data)

        @staticmethod
        async def _get_upload_url(session, **kw):
            return {'upload_full_url': 'https://cdn.example/upload', 'media_type': kw['media_type']}

        @staticmethod
        async def _upload_ciphertext(session, **kw):
            return 'enc-param-123'

        @staticmethod
        def _image_item(**kw):
            return {'type': 2, 'kind': 'image', 'filename': kw['filename']}

        @staticmethod
        def _file_item(**kw):
            return {'type': 4, 'kind': 'file', 'filename': kw['filename']}

        @staticmethod
        def _video_item(**kw):
            return {'type': 5, 'kind': 'video', 'filename': kw['filename']}

        @staticmethod
        async def _send_items(session, **kw):
            sent_items_calls.append(kw['item_list'])
            return {'ret': 0, 'errcode': 0}

        @staticmethod
        def _is_session_expired(*_a, **_kw):
            return False

    fake_pkg = types.ModuleType('weixin')
    fake_pkg.adapter = FakeWx
    monkeypatch.setitem(sys.modules, 'weixin', fake_pkg)
    sys.modules.pop('weixin_service', None)
    import weixin_service as ws

    class FakeHubResp:
        status_code = 200
        content = b'<html><body>Hello</body></html>'

    class FakeHubClient:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            return FakeHubResp()

    monkeypatch.setattr(ws.httpx, 'AsyncClient', FakeHubClient)

    count = asyncio.run(ws.send_weixin_media_items(
        None,
        base_url='https://ilinkai.weixin.qq.com',
        bot_token='tok',
        to_user='wx-user-1',
        context_token='ctx-1',
        media=[
            {'kind': 'file', 'signed_path': 'http://169.254.169.254/latest', 'title': 'evil.txt'},
            {'kind': 'file', 'signed_path': '/api/v1/stewards/runtime/artifacts/111?tid=a&uid=b&exp=9&sig=c', 'title': 'demo.html'},
            {'kind': 'image', 'signed_path': '/api/v1/assets/222/signed-thumbnail?uid=b&exp=9&sig=c', 'title': 'shot.png'},
        ],
    ))
    assert count == 2
    assert sent_items_calls[0][0]['kind'] == 'file' and sent_items_calls[0][0]['filename'] == 'demo.html'
    assert sent_items_calls[1][0]['kind'] == 'image' and sent_items_calls[1][0]['filename'] == 'shot.png'


def test_feishu_media_delivery_supports_files_and_images_and_blocks_ssrf(monkeypatch):
    hub_dir = Path(__file__).resolve().parents[2] / 'integrations' / 'hermes-drawer-hub'
    if str(hub_dir) not in sys.path:
        sys.path.insert(0, str(hub_dir))

    fake_gw = types.ModuleType('gateway')
    fake_gw.__path__ = []
    fake_gw_cfg = types.ModuleType('gateway.config')
    fake_gw_cfg.PlatformConfig = object
    fake_gw_reg = types.ModuleType('gateway.platform_registry')
    fake_gw_reg.PlatformEntry = lambda **kw: kw
    fake_gw_reg.platform_registry = SimpleNamespace(register=lambda *a, **kw: None)
    fake_fs = types.ModuleType('feishu')
    fake_fs.__path__ = []
    fake_fs.adapter = SimpleNamespace(FeishuAdapter=object)
    fake_fs_reg = types.ModuleType('feishu.register')
    fake_fs_reg.platform_kwargs = lambda *a, **kw: {}
    monkeypatch.setitem(sys.modules, 'gateway', fake_gw)
    monkeypatch.setitem(sys.modules, 'gateway.config', fake_gw_cfg)
    monkeypatch.setitem(sys.modules, 'gateway.platform_registry', fake_gw_reg)
    monkeypatch.setitem(sys.modules, 'feishu', fake_fs)
    monkeypatch.setitem(sys.modules, 'feishu.register', fake_fs_reg)
    sys.modules.pop('feishu_service', None)
    import feishu_service as fs

    fs_posts = []

    class FakeResp:
        def __init__(self, body=None, content=b''):
            self.status_code = 200
            self._body = body or {}
            self.content = content

        def raise_for_status(self):
            return self

        def json(self):
            return self._body

    class FakeClient:
        def __init__(self, *a, **kw):
            self.base_url = kw.get('base_url', '')

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url):
            return FakeResp(content=b'hello world')

        async def post(self, path, **kw):
            fs_posts.append((path, kw))
            if path == 'auth/v3/tenant_access_token/internal':
                return FakeResp({'tenant_access_token': 'tok'})
            if path == 'im/v1/images':
                return FakeResp({'code': 0, 'data': {'image_key': 'img_1'}})
            if path == 'im/v1/files':
                return FakeResp({'code': 0, 'data': {'file_key': 'file_1'}})
            return FakeResp({'code': 0})

    monkeypatch.setattr(fs.httpx, 'AsyncClient', FakeClient)
    sent = asyncio.run(fs.send_media_items(
        {'app_id': 'cli_1', 'app_secret': 'sec'},
        'oc_chat_1',
        [
            {'kind': 'file', 'signed_path': 'http://127.0.0.1/secret', 'title': 'evil.txt'},
            {'kind': 'file', 'signed_path': '/api/v1/stewards/runtime/artifacts/111?tid=a&uid=b&exp=9&sig=c', 'title': 'hello.txt', 'mime_type': 'text/plain'},
            {'kind': 'image', 'signed_path': '/api/v1/assets/222/signed-thumbnail?uid=b&exp=9&sig=c', 'title': 'pic.png', 'mime_type': 'image/png'},
        ],
    ))
    assert sent == 2
    endpoints = [p for p, _ in fs_posts]
    assert 'im/v1/files' in endpoints and 'im/v1/images' in endpoints
    msg_types = [kw['json']['msg_type'] for p, kw in fs_posts if p == 'im/v1/messages']
    assert msg_types == ['file', 'image']

