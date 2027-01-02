"""Stage in a disposable backend/tests copy only. Real local inference and real sandbox."""
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import uvicorn
from app.core.security import encrypt_secret
from app.main import app
from app.models import AgentToken, StewardMount, WikiPage
from app.schemas.steward import StewardResolveContextIn
from app.services import channel_schedule_bridge as assistant_jobs, model_gateway_service as steward_runtime_service
from test_phase1_invariants import auth_headers
from test_steward_security import call, delegate, setup_mount  # noqa: F401


async def test_private_inference(client, db_session_factory, setup_mount, monkeypatch):
    users = []
    for name, color in zip(('admin', 'subadmin', 'zhangsan'), ('橙色', '蓝色', '绿色'), strict=True):
        s = await setup_mount('user_personal_byo', username=name, consent=False)
        s.marker, s.color = uuid4().hex[:12], color
        s.headers = auth_headers(s.web)
        s.url = f'/api/v1/agents-hub/{s.mount.id}/workstation'
        users.append(s)
        if name == 'admin':
            res = await client.post('/api/v1/admin/models', headers=s.headers, json=dict(
                provider='local_qwen', model_id='qwen2.5-0.5b-instruct', model_name='Local QA',
                base_url='http://local-inference:8080/v1', api_key=Path('/model-key').read_text().strip(),
                is_default=True, supports_vision=False, is_local_private=True))
            assert res.status_code == 201
        async with db_session_factory() as db:
            mount = await db.get(StewardMount, s.mount.id)
            mount.owner_user_id = s.uid
            mount.model_override_json = {'temperature': 0, 'max_tokens': 64}
            token = await db.get(AgentToken, s.token_id)
            token.token_secret_encrypted = encrypt_secret(s.token)
            s.digest = token.token_hash
            db.add(WikiPage(drawer_id=s.own, title='交付颜色', slug='delivery',
                            content_md=f'交付颜色是{color}。资料编号 {s.marker}。'))
            await db.commit()
        s.grant = dict(scope_key='kb:search', is_enabled=True, constraint_json={'drawer_ids': [str(s.own)]})
        await delegate(client, s, s.grant, dict(s.grant, scope_key='assistant:memory'))

    async def business(s):
        hits = await call(client, s.token, 'kb_federated_search', {'query': '交付颜色'}, s.ctx)
        assert s.marker in json.dumps(hits)
        assert all(o.marker not in json.dumps(hits) for o in users if o != s)
        response = await client.post('/api/v1/chat/sessions', headers=s.headers,
                                     json={'drawer_ids': [str(s.own)]})
        sid = response.json()['id']
        result = (await client.post(f'/api/v1/chat/sessions/{sid}/messages', headers=s.headers,
                                    json={'content': '交付颜色'})).json()
        assert result['status'] == 'ok', result.get('status')
        answer = result['assistant_message']
        assert {item['drawer_id'] for item in answer['citations']} == {str(s.own)}
        assert s.color in answer['content']
        s.memo = '私人标签 ' + uuid4().hex[:10]
        res = await client.post(s.url + '/memories', headers=s.headers, json={'text': s.memo})
        assert res.status_code == 201, res.status_code
        assert [r['text'] for r in res.json()['items']] == [s.memo]
        print('PASS private search, local answer, citation and owner workspace', s.color, flush=True)

    for s in users:
        await business(s)

    original = steward_runtime_service._post_upstream
    verified = []

    async def observe(model, payload):
        text = json.dumps(payload['messages'], ensure_ascii=False)
        owner, = [s for s in users if s.marker in text]
        assert [s.memo for s in users if s.memo in text] == [owner.memo]
        assert model.base_url == 'http://local-inference:8080/v1' and model.is_local_private
        verified.append(owner.marker)
        print('Real Hermes request', owner.color, len(text), flush=True)
        return await original(model, payload)

    monkeypatch.setattr(steward_runtime_service, '_post_upstream', observe)
    config = uvicorn.Config(app, host='0.0.0.0', port=8000, lifespan='off', access_log=False, log_level='warning')
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(12):
            while not server.started:
                await asyncio.sleep(.1)

        async def turn(s):
            answer = await assistant_jobs.run_plugin(
                tenant_id=s.mount.tenant_id, context=StewardResolveContextIn.model_validate(s.ctx),
                token_hash=s.digest, prompt=f'本次测试编号 {s.marker}。请只回复「收到」，不使用工具。',
                key=str(uuid4()), reminder=False)
            assert answer and all(o.marker not in answer and o.memo not in answer for o in users if o != s)
            assert '收到' in answer
            print('PASS real model reply', s.color, len(answer), flush=True)

        await asyncio.gather(*(turn(s) for s in users))
        assert sorted(verified) == sorted(s.marker for s in users)
        for s in users:
            await delegate(client, s, dict(scope_key='assistant:memory', is_enabled=False))
            ctx = await call(client, s.token, 'steward_resolve_context', s.ctx)
            assert ctx['allowed_extension_slots'] == []
            other = users[(users.index(s) + 1) % len(users)]
            res = await client.get(s.url, headers=other.headers)
            assert res.status_code == 403 or (res.status_code == 200 and res.json()['memories']['restricted'])
            assert s.memo not in res.text
    finally:
        server.should_exit = True
        await task
