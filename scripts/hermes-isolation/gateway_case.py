"""Stage as backend/tests/gateway_case.py in the isolated Linux test stack."""
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import uvicorn
from app.main import app
from app.models import AiModelProvider, StewardMount, WikiPage
from app.services import model_gateway_service as steward_runtime_service
from test_steward_security import call, delegate, setup_mount  # noqa: F401


async def test_gateway(client, db_session_factory, setup_mount, monkeypatch):
    bridge = Path('/bridge')
    assert bridge.is_dir() and not any(bridge.iterdir())
    jobs = {}
    pages = {}
    scopes = ['kb:search', 'assistant:memory']
    for name in ('admin', 'subadmin', 'zhangsan'):
        s = await setup_mount('user_personal_byo', username=name, consent=False)
        key = str(s.mount.id)
        pages[key] = uuid4().hex
        async with db_session_factory() as db:
            model = AiModelProvider(provider_key='qa_' + name, display_name=name, base_url='http://qa.invalid/v1',
                                    model_id=key, model_name='QA', capability_slot='text_llm',
                                    api_protocol='openai_chat', is_local_private=True, created_by=s.uid,
                                    api_key_encrypted='', raw_config_json={})
            db.add(model)
            db.add(WikiPage(drawer_id=s.own, title='needle ' + pages[key], slug='needle', content_md=pages[key]))
            await db.flush()
            mount = await db.get(StewardMount, s.mount.id)
            mount.model_provider_id = model.id
            mount.allowed_scopes_json = scopes
            await db.commit()
        await delegate(client, s, *(dict(scope_key=k, is_enabled=True,
                                       constraint_json={'drawer_ids': [str(s.own)]}) for k in scopes))
        context = await call(client, s.token, 'steward_resolve_context', s.ctx)
        assert context['drawer_ids'] == [str(s.own)]
        assert context['allowed_extension_slots'] == ['assistant:memory']
        jobs[key] = dict(token=s.token, context=s.ctx, tenant_id=str(s.mount.tenant_id), marker=uuid4().hex)

    arrived = asyncio.Barrier(3)
    finished = set()
    done = asyncio.Event()

    async def local_model(model, payload):
        key = model.model_id
        assert key in jobs and model.is_local_private
        messages = json.dumps(payload['messages'])
        assert jobs[key]['marker'] in messages and 'question-' + key in messages
        for other, job in jobs.items():
            assert job['token'] not in messages
            if other != key:
                assert job['marker'] not in messages and pages[other] not in messages
        if payload['messages'][-1]['role'] == 'tool':
            assert pages[key] in messages and key not in finished
            message = dict(role='assistant', content='verified-' + key)
            finished.add(key)
            if finished == set(jobs):
                done.set()
        else:
            assert pages[key] not in messages
            assert any(t['function']['name'] == 'kb_federated_search' for t in payload['tools'])
            await asyncio.wait_for(arrived.wait(), 45)
            function = dict(name='kb_federated_search', arguments=json.dumps({'query': 'needle'}))
            message = dict(role='assistant', content='', tool_calls=[dict(type='function', id='lookup', function=function)])
        return {'choices': [{'message': message}]}

    monkeypatch.setattr(steward_runtime_service, '_post_upstream', local_model)
    config = uvicorn.Config(app, uds=str(bridge / 'api.sock'), lifespan='off', access_log=False, log_level='warning')
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(150):
            while not server.started:
                if task.done():
                    await task
                    raise RuntimeError('QA API failed to start')
                await asyncio.sleep(.1)
            (bridge / 'jobs.tmp').write_text(json.dumps(jobs))
            (bridge / 'jobs.tmp').rename(bridge / 'jobs.json')
            await done.wait()
    finally:
        server.should_exit = True
        await task
        (bridge / 'jobs.json').unlink(missing_ok=True)
