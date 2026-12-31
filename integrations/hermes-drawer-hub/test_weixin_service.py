"""Unit tests for the multi-mount personal WeChat (weixin) bridge."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))


def _install_fake_weixin():
    wx_pkg = types.ModuleType('weixin')
    wx_adapter = types.ModuleType('weixin.adapter')
    wx_adapter.ILINK_BASE_URL = 'https://ilinkai.weixin.qq.com'
    wx_adapter.EP_GET_QR_STATUS = 'ilink/bot/get_qrcode_status'
    wx_adapter.LONG_POLL_TIMEOUT_MS = 35000

    class _FakeSession:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

    wx_adapter._new_session = lambda **_kw: _FakeSession()
    wx_adapter._fetch_qr = None
    wx_adapter._api_get = None
    wx_adapter._get_updates = None
    wx_adapter._send_message = None
    wx_adapter._extract_text = lambda _items: ''
    wx_adapter._load_sync_buf = lambda _h, _a: ''
    wx_adapter._save_sync_buf = lambda _h, _a, _b: None
    wx_adapter._is_session_expired = lambda _r, _ret, _err: False
    wx_pkg.adapter = wx_adapter
    sys.modules.setdefault('weixin', wx_pkg)
    sys.modules.setdefault('weixin.adapter', wx_adapter)
    return wx_adapter


FAKE_WX = _install_fake_weixin()

import json  # noqa: E402
import weixin_service as ws  # noqa: E402

KEY = 'k' * 40
TOKEN_HASH = 'a' * 64
MOUNT = '11111111-1111-1111-1111-111111111111'


class WeixinServiceTest(unittest.TestCase):
    def test_safe_base_url_blocks_ssrf_hosts(self):
        self.assertEqual(ws._safe_weixin_base_url('https://ilinkai.weixin.qq.com/'), 'https://ilinkai.weixin.qq.com')
        self.assertEqual(ws._safe_weixin_base_url('sh.weixin.qq.com'), 'https://sh.weixin.qq.com')
        for bad in ('http://ilinkai.weixin.qq.com', 'https://evil.example.com', 'https://169.254.169.254', 'https://weixin.qq.com.evil.com'):
            with self.assertRaises(ValueError):
                ws._safe_weixin_base_url(bad)

    def test_scan_poll_confirm_unlink_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / f'{MOUNT}.enc'
            conn = ws.WeixinConnector(
                MOUNT, path, KEY,
                resolve_runtime_token=lambda _m, _h: None,
                token_hash=TOKEN_HASH,
            )

            async def fake_fetch_qr(_session, _bot_type):
                return ('qr-tok-1', 'https://ilinkai.weixin.qq.com/qr/demo')

            poll_replies = iter([
                {'status': 'scaned_but_redirect', 'redirect_host': 'sz.weixin.qq.com'},
                {
                    'status': 'confirmed',
                    'ilink_bot_id': 'bot_123456@im.bot',
                    'bot_token': 'wx-secret-token',
                    'baseurl': 'https://sz.weixin.qq.com',
                    'ilink_user_id': 'wx_user_001',
                },
            ])

            async def fake_api_get(_session, **_kw):
                return next(poll_replies)

            async def run_flow():
                class _FakePng:
                    def save(self, buf):
                        buf.write(b'\x89PNG-test')

                with patch.object(FAKE_WX, '_fetch_qr', side_effect=fake_fetch_qr), \
                     patch.object(FAKE_WX, '_api_get', side_effect=fake_api_get), \
                     patch.object(ws.qrcode, 'make', return_value=_FakePng()):
                    r_scan = await conn.manage(MOUNT, {'action': 'scan'})
                    self.assertEqual(r_scan.status_code, 200)
                    d_scan = json.loads(r_scan.body)
                    self.assertEqual(d_scan['state'], 'waiting')
                    self.assertTrue(d_scan['qr_png'])

                    r_redir = await conn.manage(MOUNT, {'action': 'poll', 'session_id': d_scan['session_id']})
                    self.assertEqual(json.loads(r_redir.body)['state'], 'waiting')
                    self.assertEqual(conn.pending['base_url'], 'https://sz.weixin.qq.com')

                    r_ready = await conn.manage(MOUNT, {'action': 'poll', 'session_id': d_scan['session_id']})
                    d_ready = json.loads(r_ready.body)
                    self.assertEqual(d_ready['state'], 'ready')
                    self.assertEqual(d_ready['app_id'], 'bot_123456@im.bot')

                    r_linked = await conn.manage(MOUNT, {'action': 'confirm', 'session_id': d_scan['session_id']})
                    d_linked = json.loads(r_linked.body)
                    self.assertEqual(d_linked['state'], 'linked')
                    self.assertEqual(d_linked['external_user_id'], 'wx_user_001')
                    self.assertTrue(path.exists())
                    self.assertNotIn(b'wx-secret-token', path.read_bytes())

                    r_unlink = await conn.manage(MOUNT, {'action': 'unlink'})
                    self.assertEqual(r_unlink.status_code, 200)
                    self.assertEqual(json.loads(r_unlink.body)['state'], 'idle')
                    self.assertFalse(path.exists())

                    # Long-poll TimeoutError during QR wait returns 200 waiting instead of 502
                    r_scan2 = await conn.manage(MOUNT, {'action': 'scan'})
                    sid2 = json.loads(r_scan2.body)['session_id']
                    with patch.object(FAKE_WX, '_api_get', side_effect=TimeoutError):
                        r_timeout = await conn.manage(MOUNT, {'action': 'poll', 'session_id': sid2})
                        self.assertEqual(r_timeout.status_code, 200)
                        self.assertEqual(json.loads(r_timeout.body)['state'], 'waiting')
                    self.assertEqual(json.loads(r_unlink.body)['state'], 'idle')
                    self.assertFalse(path.exists())

            asyncio.run(run_flow())


if __name__ == '__main__':
    unittest.main()
