"""Offline platform fixtures. Uses the installed Hermes adapter and real QR renderer."""
import hashlib, json, os, tempfile, unittest, uuid; from pathlib import Path; from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch; import feishu_service as fs, httpx; KEY = 'k' * 40

def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()

class FeishuTests(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.home = Path(temp.name); self.mount_a = str(uuid.uuid4())
        self.headers = {'Authorization': 'Bearer ' + KEY, 'X-Mount-ID': self.mount_a, 'X-Token-Hash': token_hash('fixture')}
        env = patch.dict(os.environ, HERMES_FEISHU_KEY=KEY, HERMES_HOME=str(self.home), DRAWER_AGENT_TOKEN='fixture', DRAWER_HUB_URL='http://hub.invalid')
        env.start(); self.addCleanup(env.stop)
        resolve = patch.object(fs, 'resolve_runtime_token', side_effect=lambda mount_id, h: ('fixture', str(uuid.uuid4()))); resolve.start()
        self.addCleanup(resolve.stop); self.client = self.make_client()
        probe = patch.object(fs.hermes, '_probe_bot_http', return_value={'bot_name': 'Bot', 'bot_open_id': 'ou_bot'})
        self.probe = probe.start(); self.addCleanup(probe.stop)
        for method in ('connect', 'disconnect'):
            mock = patch.object(fs.GroupBot, method, new=AsyncMock(return_value=True)); mock.start(); self.addCleanup(mock.stop)

    def make_client(self):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=fs.create_app(self.home)), base_url='http://test')
        self.addAsyncCleanup(client.aclose); return client

    def enc_path(self, mount=None):
        return self.home / 'bots' / f"{mount or self.headers['X-Mount-ID']}.enc"

    async def post(self, action, status=200, headers=None, **data):
        response = await self.client.post('/manage', headers=headers or self.headers, json={'action': action, **data})
        self.assertEqual(response.status_code, status, response.text); self.assertNotIn('hidden', response.text); return response.json()

    async def test_manual_confirm_reload_and_unlink(self):
        creds = {'app_id': 'cli_1', 'app_secret': 'hidden'}; ready = await self.post('verify', **creds)
        self.assertFalse(self.enc_path().exists()); self.assertEqual(ready['state'], 'ready')
        await self.post('confirm', 410, session_id=str(uuid.uuid4())); linked = await self.post('confirm', session_id=ready['session_id'])
        self.assertEqual(linked['state'], 'linked'); self.assertNotIn(b'hidden', self.enc_path().read_bytes())
        self.client = self.make_client(); self.assertEqual((await self.post('status'))['bot_name'], 'Bot')
        await self.post('verify', 409, **creds); await self.post('unlink'); self.assertFalse(self.enc_path().exists())
        self.probe.return_value = None; await self.post('verify', 422, **creds)

    async def test_qr_cancel_expiry_and_poll(self):
        begin = {'device_code': 'hidden', 'qr_url': 'https://accounts.feishu.cn/verify?code=test', 'interval': 3, 'expire_in': 300}
        with patch.object(fs.hermes, '_init_registration'), patch.object(fs.hermes, '_begin_registration', return_value=begin), patch.object(fs.hermes, '_post_registration', return_value={'client_id': 'cli_1', 'client_secret': 'hidden'}):
            qr = await self.post('scan'); self.assertTrue(qr['qr_png'].startswith('iVBOR'))
            await self.post('cancel', session_id=qr['session_id']); await self.post('poll', 410, session_id=qr['session_id'])
            qr = await self.post('scan')
            with patch.object(fs, 'monotonic', return_value=fs.monotonic() + 400):
                await self.post('poll', 410, session_id=qr['session_id'])
            qr = await self.post('scan')
            with patch.object(fs, 'monotonic', return_value=fs.monotonic() + 6):
                ready = await self.post('poll', session_id=qr['session_id'])
            self.assertEqual(ready['state'], 'ready'); self.assertFalse(self.enc_path().exists())
            await self.post('confirm', session_id=qr['session_id'])

    async def test_service_auth_and_token_match(self):
        bad_format = dict(self.headers, **{'X-Token-Hash': 'x'}); await self.post('status', 403, headers=bad_format)
        bad_auth = dict(self.headers, Authorization='Bearer bad'); await self.post('status', 401, headers=bad_auth)
        ready = await self.post('verify', app_id='cli_1', app_secret='hidden'); await self.post('confirm', session_id=ready['session_id'])
        other_hash = dict(self.headers, **{'X-Token-Hash': token_hash('another-token')}); await self.post('status', 403, headers=other_hash)

    async def test_two_mounts_are_independent_and_reload(self):
        mount_b = str(uuid.uuid4())
        headers_b = {'Authorization': 'Bearer ' + KEY, 'X-Mount-ID': mount_b, 'X-Token-Hash': token_hash('fixture-b')}
        ready_a = await self.post('verify', app_id='cli_a', app_secret='hidden')
        ready_b = await self.post('verify', 200, headers=headers_b, app_id='cli_b', app_secret='hidden')
        linked_a = await self.post('confirm', session_id=ready_a['session_id'])
        linked_b = await self.post('confirm', session_id=ready_b['session_id'], headers=headers_b)
        self.assertEqual(linked_a['app_id'], 'cli_a'); self.assertEqual(linked_b['app_id'], 'cli_b')
        self.assertTrue(self.enc_path(self.mount_a).exists()); self.assertTrue(self.enc_path(mount_b).exists())
        self.client = self.make_client(); self.assertEqual((await self.post('status'))['app_id'], 'cli_a')
        self.assertEqual((await self.post('status', headers=headers_b))['app_id'], 'cli_b')
        cross = dict(headers_b, **{'X-Mount-ID': self.mount_a}); await self.post('status', 403, headers=cross)

        self.assertEqual((await self.post('status'))['bot_name'], 'Bot')

    async def test_group_mention_and_dm_call_runtime_llm(self):
        bot = fs.GroupBot({'app_id': 'cli_1', 'app_secret': 'hidden', 'bot_open_id': 'ou_bot', 'mount_id': self.headers['X-Mount-ID']}, runtime_token=('fixture', str(uuid.uuid4())))
        bot.send = AsyncMock(); mention = NS(id=NS(open_id='ou_bot'), key='@_user_1')
        group_msg = NS(chat_type='group', chat_id='oc_group', message_id='om_1', message_type='text', mentions=[mention], content=json.dumps({'text': '@_user_1 oc_fake'}))
        sender = NS(sender_type='user', sender_id=NS(open_id='ou_user')); data = NS(event=NS(message=group_msg, sender=sender))
        with patch.object(fs.EventBridge, 'ask_runtime', return_value={'content': '你好，我是测试助手', 'status': 'ok'}) as ask:
            for key, value in [('mentions', []), ('message_type', 'image')]:
                with patch.object(group_msg, key, value):
                    await bot._handle_message_event_data(data)
            with patch.object(sender, 'sender_type', 'app'):
                await bot._handle_message_event_data(data)
            ask.assert_not_called()
            await bot._handle_message_event_data(data); await bot._handle_message_event_data(data)
            self.assertEqual(ask.call_count, 1)
            self.assertEqual(ask.call_args.args[0]['platform'], 'feishu_group')
            self.assertEqual(ask.call_args.args[0]['external_chat_id'], 'oc_group')
            self.assertEqual(ask.call_args.args[0]['sender_external_id'], 'ou_user')
            self.assertEqual(ask.call_args.args[1], 'oc_fake')
            bot.send.assert_awaited_once_with('oc_group', '你好，我是测试助手', reply_to='om_1')
            dm_msg = NS(chat_type='p2p', chat_id='oc_dm_1', message_id='om_dm_1', message_type='text', mentions=[], content=json.dumps({'text': '你好'}))
            await bot._handle_message_event_data(NS(event=NS(message=dm_msg, sender=sender)))
            self.assertEqual(ask.call_count, 2)
            self.assertEqual(ask.call_args.args[0]['platform'], 'feishu_dm')
            self.assertEqual(ask.call_args.args[0]['external_chat_id'], 'oc_dm_1')
            self.assertEqual(ask.call_args.args[1], '你好')
            self.assertEqual(bot.send.await_count, 2)

    async def test_dm_permission_error_replies_hint_without_leaking_data(self):
        bot = fs.GroupBot({'app_id': 'cli_1', 'app_secret': 'hidden', 'bot_open_id': 'ou_bot', 'mount_id': self.headers['X-Mount-ID']}, runtime_token=('fixture', str(uuid.uuid4())))
        bot.send = AsyncMock()
        dm_msg = NS(chat_type='p2p', chat_id='oc_dm_2', message_id='om_dm_2', message_type='text', mentions=[], content=json.dumps({'text': '你好'}))
        sender = NS(sender_type='user', sender_id=NS(open_id='ou_user'))
        with patch.object(fs.EventBridge, 'ask_runtime', side_effect=PermissionError('通道或身份未授权')):
            await bot._handle_message_event_data(NS(event=NS(message=dm_msg, sender=sender)))
        bot.send.assert_awaited_once()
        sent_text = bot.send.await_args.args[1]
        self.assertIn('管理后台 → 通道与日志', sent_text)
        self.assertIn('6 位配对码', sent_text)

    async def test_dm_bind_code_routes_to_pairing_only_in_dm(self):
        bot = fs.GroupBot({'app_id': 'cli_1', 'app_secret': 'hidden', 'bot_open_id': 'ou_bot', 'mount_id': self.headers['X-Mount-ID']}, runtime_token=('fixture', str(uuid.uuid4())))
        bot.send = AsyncMock()
        sender = NS(sender_type='user', sender_id=NS(open_id='ou_owner'))
        dm_bind = NS(chat_type='p2p', chat_id='oc_dm_p', message_id='om_p1', message_type='text', mentions=[], content=json.dumps({'text': '/bind 123456'}))
        with patch.object(fs, 'pair_feishu_dm', return_value=(True, '配对成功')) as pair, patch.object(fs.EventBridge, 'ask_runtime') as ask:
            await bot._handle_message_event_data(NS(event=NS(message=dm_bind, sender=sender)))
            pair.assert_called_once_with(self.headers['X-Mount-ID'], '123456', 'ou_owner', 'oc_dm_p')
            ask.assert_not_called()
            bot.send.assert_awaited_once_with('oc_dm_p', '配对成功', reply_to='om_p1')
            mention = NS(id=NS(open_id='ou_bot'), key='@_user_1')
            grp_bind = NS(chat_type='group', chat_id='oc_grp', message_id='om_p2', message_type='text', mentions=[mention], content=json.dumps({'text': '@_user_1 /bind 123456'}))
            ask.return_value = {'content': 'group ok'}
            await bot._handle_message_event_data(NS(event=NS(message=grp_bind, sender=sender)))
            self.assertEqual(pair.call_count, 1)
            ask.assert_called_once()

    async def test_group_bot_without_runtime_token_stays_silent(self):
        bot = fs.GroupBot({'app_id': 'cli_1', 'app_secret': 'hidden', 'bot_open_id': 'ou_bot', 'mount_id': self.headers['X-Mount-ID']}, runtime_token=None)
        bot.send = AsyncMock(); mention = NS(id=NS(open_id='ou_bot'), key='@_user_1')
        message = NS(chat_type='group', chat_id='oc_group', message_id='om_2', message_type='text', mentions=[mention], content=json.dumps({'text': '@_user_1 query'}))
        sender = NS(sender_type='user', sender_id=NS(open_id='ou_user')); data = NS(event=NS(message=message, sender=sender))
        with patch.object(fs.EventBridge, 'call_authorized') as tool:
            await bot._handle_message_event_data(data); tool.assert_not_called()
        bot.send.assert_not_called()

    async def test_chats_pages_and_failed_permission(self):

        async def send(client, request, **kwargs):
            if request.method == 'POST':
                return httpx.Response(200, json={'tenant_access_token': 'tenant'}, request=request)
            self.assertEqual(request.headers['Authorization'], 'Bearer tenant'); page2 = request.url.params.get('page_token')
            data = {'has_more': not page2, 'page_token': 'second', 'items': [{'chat_id': 'oc_2' if page2 else 'oc_1', 'name': 'Group'}, {'chat_id': 'oc_dm', 'chat_mode': 'p2p'}]}
            return httpx.Response(200, json={'code': 0, 'data': data}, request=request)
        creds = {'app_id': 'cli_test', 'app_secret': 'hidden'}
        with patch.object(httpx.AsyncClient, 'send', send):
            self.assertEqual([g['chat_id'] for g in await fs.list_chats(creds)], ['oc_1', 'oc_2'])
        sid = (await self.post('verify', **creds))['session_id']; await self.post('confirm', session_id=sid)
        with patch.object(fs, 'list_chats', side_effect=ValueError('hidden')):
            await self.post('chats', 424)
        self.assertEqual((await self.post('status'))['state'], 'linked')

    async def test_confirm_rejects_other_mount_then_accepts_original(self):
        creds = {'app_id': 'cli_1', 'app_secret': 'hidden'}; ready = await self.post('verify', **creds)
        mount_a = self.headers['X-Mount-ID']
        other_headers = dict(self.headers, **{'X-Mount-ID': str(uuid.uuid4()), 'X-Token-Hash': token_hash('other')})
        await self.post('confirm', 410, headers=other_headers, session_id=ready['session_id']); self.assertFalse(self.enc_path().exists())
        linked = await self.post('confirm', session_id=ready['session_id']); self.assertEqual(linked['state'], 'linked')
        self.assertTrue(self.enc_path(mount_a).exists())

    async def test_second_verify_invalidates_previous_session(self):
        first = await self.post('verify', app_id='cli_1', app_secret='hidden')
        second = await self.post('verify', app_id='cli_2', app_secret='hidden')
        await self.post('confirm', 410, session_id=first['session_id']); self.assertFalse(self.enc_path().exists())
        linked = await self.post('confirm', session_id=second['session_id']); self.assertEqual(linked['state'], 'linked')
        self.assertEqual(linked['app_id'], 'cli_2'); self.assertTrue(self.enc_path().exists())

    async def test_internal_push_requires_auth_and_locks_to_mount(self):
        ready = await self.post('verify', app_id='cli_1', app_secret='hidden')
        await self.post('confirm', session_id=ready['session_id'])
        other_mount = str(uuid.uuid4())
        bad_auth = await self.client.post('/internal/push', headers={'Authorization': 'Bearer bad'}, json={'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': 'hi'})
        self.assertEqual(bad_auth.status_code, 401)
        wrong_mount = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={'mount_id': other_mount, 'chat_id': 'oc_dm_1', 'text': 'hi'})
        self.assertEqual(wrong_mount.status_code, 404)
        bad_chat = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={'mount_id': self.mount_a, 'chat_id': 'bad chat', 'text': 'hi'})
        self.assertEqual(bad_chat.status_code, 400)
        with patch.object(fs.GroupBot, 'send', new=AsyncMock()) as send_mock:
            ok = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': '提醒 <tag> @all'})
        self.assertEqual(ok.status_code, 200)
        send_mock.assert_awaited_once_with('oc_dm_1', '提醒 ＜tag＞ ＠all')

    async def test_send_media_items_blocks_ssrf_and_uploads_image(self):
        creds = {'app_id': 'cli_1', 'app_secret': 'hidden'}
        blocked = await fs.send_media_items(creds, 'oc_dm_1', [
            {'kind': 'image', 'signed_path': 'http://evil.example/a.png', 'title': 'x'},
            {'kind': 'image', 'signed_path': '/api/v1/assets/../secrets', 'title': 'y'},
            {'kind': 'image', 'signed_path': '/api/v1/assets/id/signed-thumbnail?a=1@evil', 'title': 'z'},
        ])
        self.assertEqual(blocked, 0)
        seen_urls = []

        class FakeResp:
            def __init__(self, status_code=200, content=b'', data=None):
                self.status_code = status_code; self.content = content; self._data = data or {}
            def raise_for_status(self):
                return self
            def json(self):
                return self._data

        class FakeAsyncClient:
            def __init__(self, base_url='', **kwargs):
                self.base_url = base_url
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def get(self, url, **kwargs):
                seen_urls.append(url)
                return FakeResp(200, content=b'RIFFwebp')
            async def post(self, url, **kwargs):
                seen_urls.append(self.base_url + url)
                if 'tenant_access_token' in url:
                    return FakeResp(200, data={'tenant_access_token': 'tok'})
                if 'im/v1/images' in url:
                    return FakeResp(200, data={'code': 0, 'data': {'image_key': 'img_123'}})
                return FakeResp(200, data={'code': 0})

        with patch.object(fs.httpx, 'AsyncClient', FakeAsyncClient):
            sent = await fs.send_media_items(creds, 'oc_dm_1', [{'kind': 'image', 'signed_path': '/api/v1/assets/123/signed-thumbnail?uid=u&exp=9999999999&sig=abc', 'title': 'demo.webp'}])
        self.assertEqual(sent, 1)
        self.assertTrue(any('im/v1/images' in u for u in seen_urls))
        self.assertTrue(any('im/v1/messages' in u for u in seen_urls))

    async def test_build_approval_card_and_push_fallback(self):
        self.assertIsNone(fs.build_approval_card({'short_code': 'bad!'}))
        card = fs.build_approval_card({
            'stage_label': '待初审',
            'short_code': 'fe4fd2',
            'drawer_name': '核心库',
            'title': '《demo.png》v1',
            'uploader_name': '张三',
            'tags': ['图库'],
            'content_brief': '无关测试图 <script> @all',
            'kb_match_label': '主题无关',
            'matched_refs': ['客户签约手册'],
            'stars': 1,
            'stars_text': '★☆☆☆☆',
            'recommendation_label': '建议驳回',
            'reason': '与当前知识库无关联',
        })
        self.assertEqual(card['header']['title']['content'], '待初审 #fe4fd2 · ★☆☆☆☆')
        self.assertEqual(card['header']['template'], 'red')
        md = card['elements'][0]['text']['content']
        self.assertIn('**与本库匹配**：主题无关（参考：客户签约手册）', md)
        self.assertIn('**建议**：★☆☆☆☆ 建议驳回', md)
        actions = card['elements'][1]['actions']
        self.assertEqual([a['value']['cmd'] for a in actions], ['approve', 'reject', 'preview', 'summary'])
        self.assertNotIn('<script>', json.dumps(card, ensure_ascii=False))
        good_card = fs.build_approval_card({'short_code': 'a1b2c3', 'stars': 5, 'stars_text': '★★★★★', 'recommendation_label': '建议通过'})
        self.assertEqual(good_card['header']['template'], 'green')
        ready = await self.post('verify', app_id='cli_1', app_secret='hidden')
        await self.post('confirm', session_id=ready['session_id'])
        with patch.object(fs, 'send_interactive_card', new=AsyncMock(return_value=True)) as card_mock:
            ok = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={
                'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': 'fallback',
                'approval_card': {'short_code': 'fe4fd2', 'title': 'demo.png'},
            })
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json().get('result'), 'sent_card')
        card_mock.assert_awaited_once()

    async def test_internal_push_preserves_validated_delivery_id_for_text_deduplication(self):
        ready = await self.post('verify', app_id='cli_1', app_secret='hidden')
        await self.post('confirm', session_id=ready['session_id'])
        delivery_id = str(uuid.uuid4())
        with patch.object(fs, 'send_idempotent_text', new=AsyncMock(return_value=True)) as send:
            response = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={
                'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': '提醒',
                'idempotency_key': delivery_id,
            })
        self.assertEqual(response.status_code, 200)
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args[1:], ('oc_dm_1', '提醒', delivery_id))
        invalid = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={
            'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': '提醒', 'idempotency_key': 'invalid',
        })
        self.assertEqual(invalid.status_code, 400)

    async def test_build_relay_card_and_push(self):
        self.assertIsNone(fs.build_relay_card({'short_code': 'bad!'}))
        self.assertIsNone(fs.build_relay_card({'card_type': 'other', 'short_code': 'r3a9f1'}))
        card = fs.build_relay_card({
            'card_type': 'relay',
            'short_code': 'r3a9f1',
            'sender_name': '张三 <script>',
            'source_drawer_name': '法务部抽屉 @all',
            'title': '《报价单》<img src=x>',
            'version_num': 2,
            'risk_level': 'high',
            'recommendation_note': '请查收 @all',
            'origin_summary': '最初上传人：李四',
        })
        self.assertIsNotNone(card)
        self.assertEqual(card['header']['template'], 'red')
        self.assertIn('跨部门接力 #r3a9f1', card['header']['title']['content'])
        md = card['elements'][0]['text']['content']
        self.assertIn('**发起人**', md)
        self.assertIn('**风险等级**：高风险', md)
        self.assertIn('报价单', md)
        dumped = json.dumps(card, ensure_ascii=False)
        self.assertNotIn('<script>', dumped)
        self.assertNotIn('<img', dumped)
        self.assertNotIn('@all', dumped)
        actions = card['elements'][1]['actions']
        self.assertEqual([a['value']['cmd'] for a in actions], ['relay_adopt', 'relay_feedback', 'relay_preview'])
        self.assertTrue(all(a['value']['short_code'] == 'r3a9f1' for a in actions))
        self.assertEqual(fs.build_relay_card({'short_code': 'r3a9f1', 'risk_level': 'low'})['header']['template'], 'green')
        ready = await self.post('verify', app_id='cli_1', app_secret='hidden')
        await self.post('confirm', session_id=ready['session_id'])
        with patch.object(fs, 'send_interactive_card', new=AsyncMock(return_value=True)) as card_mock:
            ok = await self.client.post('/internal/push', headers={'Authorization': 'Bearer ' + KEY}, json={
                'mount_id': self.mount_a, 'chat_id': 'oc_dm_1', 'text': 'fallback',
                'relay_card': {'card_type': 'relay', 'short_code': 'r3a9f1', 'title': '报价单.pdf', 'risk_level': 'medium'},
            })
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json().get('result'), 'sent_card')
        card_mock.assert_awaited_once()


class RuntimeCredentialTests(unittest.TestCase):
    def test_requires_matching_tenant_mount_and_token(self):
        mount, tenant = str(uuid.uuid4()), str(uuid.uuid4())
        digest = token_hash('dedicated')
        data = dict(mount_id=mount, tenant_id=tenant, runtime_token='dedicated', token_hash=digest)
        with patch.object(fs.httpx, 'Client') as client:
            request = client.return_value.__enter__.return_value.get
            request.return_value = httpx.Response(200, json=data)
            self.assertEqual(fs.resolve_runtime_token(mount, digest), ('dedicated', tenant))
            for change in (dict(tenant_id='../'), dict(mount_id=tenant), dict(runtime_token='other'),
                           dict(token_hash=token_hash('other')), dict(tenant_id=None)):
                request.return_value = httpx.Response(200, json=data | change)
                self.assertIsNone(fs.resolve_runtime_token(mount, digest))
            self.assertIsNone(fs.resolve_runtime_token(mount, None))

    def test_mcp_overwrites_both_sources_of_context(self):
        from hermes_mcp_proxy import inject_steward_metadata
        ctx = dict(platform='feishu_dm', external_chat_id='a', sender_external_id='b', target_mount_id='c')
        params = {'name': 'steward_resolve_context', 'arguments': {'sender_external_id': 'x'}, '_meta': {'steward': {}}}
        clean = inject_steward_metadata({'method': 'tools/call', 'params': params}, ctx)['params']
        self.assertEqual(clean['arguments'], ctx)
        self.assertEqual(clean['_meta']['steward'], ctx)
