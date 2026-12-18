import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select, update

from app.core.config import get_settings
from app.models import AgentPersona, AuditLog, ChannelBinding, ExternalIdentityAuthSession, StewardMount
from test_phase1_invariants import auth_headers, login_user
from test_steward_security import call, delegate

pytest_plugins = ["test_steward_security"]

API = "/api/v1/channel-runtime/deliveries"
WEB = "/api/v1/stewards"
IDENTITY = WEB + "/identity"
OAUTH = IDENTITY + "/feishu/oauth"


async def test_delivery_permissions_and_idempotency(
    client, setup_mount, db_session_factory, monkeypatch
):
    s = await setup_mount()
    other = await setup_mount("user_personal_hosted", username="zhangsan")
    agent, web = auth_headers(s.token), auth_headers(s.web)
    payload = dict(binding_id=str(s.binding.id), kind="broadcast", dedupe_key="broadcast:one")

    async def claim(headers=agent, **extra):
        return await client.post(API + "/claim", headers=headers, json=payload | extra)

    async def configure(**values):
        async with db_session_factory() as db:
            await db.execute(
                update(StewardMount)
                .where(StewardMount.id == s.mount.id)
                .values(runtime_type="self_runtime")
            )
            await db.execute(
                update(ChannelBinding)
                .where(ChannelBinding.id == s.binding.id)
                .values(owner_mode="self_runtime", **values)
            )
            await db.commit()

    monkeypatch.setattr(get_settings(), "enable_channel_runtime", True)
    assert (await claim(kind="interaction")).status_code == 403
    await configure(realtime_broadcast_enabled=False)
    for kind in ("broadcast", "cron", "ingest"):
        assert (await claim(kind=kind)).status_code == 403
    await configure(realtime_broadcast_enabled=True)
    monkeypatch.setattr(get_settings(), "enable_channel_runtime", False)
    assert "runtime" not in await call(client, s.token, "steward_resolve_context", s.ctx)
    assert (await claim()).status_code == 403
    monkeypatch.setattr(get_settings(), "enable_channel_runtime", True)
    token = (
        await client.post(
            "/api/v1/agents/tokens", headers=web, json={"name": "plain", "agent_type": "custom"}
        )
    ).json()
    for headers in (web, auth_headers(other.token), auth_headers(token["raw_token"])):
        assert (await claim(headers)).status_code == 403
    assert (await claim(dedupe_key="  ")).status_code == 422
    assert (await claim(secret="no")).status_code == 422
    ctx = await call(client, s.token, "steward_resolve_context", s.ctx)
    assert ctx["runtime"] == dict(
        binding_id=str(s.binding.id),
        max_agent_hops=2,
        realtime_broadcast_enabled=True,
        cron_digest_expr=None,
    )
    results = await asyncio.gather(claim(), claim())
    assert all(r.status_code == 200 for r in results), results[0].text
    assert sorted(r.json()["claimed"] for r in results) == [False, True]
    delivery = results[0].json()["delivery_id"]
    report = API + "/" + delivery + "/report"
    assert (
        await client.post(report, headers=auth_headers(other.token), json={"status": "sent"})
    ).status_code == 404
    assert (await client.post(report, headers=agent, json={"status": "other"})).status_code == 400
    sent = await client.post(report, headers=agent, json={"status": "sent", "error": "ignore"})
    assert sent.json()["delivered_at"]
    assert (
        await client.post(report, headers=agent, json={"status": "failed"})
    ).json() == sent.json()
    assert (await claim()).json() == dict(delivery_id=delivery, claimed=False, status="sent")
    for route in ("/deliveries", "/channel-runtime"):
        assert (await client.get(WEB + route, headers=auth_headers(other.web))).status_code == 403
    assert (await client.get(WEB + "/channel-runtime", headers=web)).json()["active_bindings"] == 2
    logs = (
        await client.get(WEB + "/deliveries", headers=web, params={"binding_id": s.binding.id})
    ).json()
    assert len(logs) == 1 and logs[0]["error"] is None
    async with db_session_factory() as db:
        audits = (
            await db.scalars(select(AuditLog).where(AuditLog.action.like("channel.delivery%")))
        ).all()
        assert len(audits) == 2 and all(
            a.agent_token_id == s.token_id and a.delegation_grant_id for a in audits
        )
    await configure(responder_mount_ids_json=[str(other.mount.id)])
    assert (await claim(kind="interaction")).status_code == 403
    await delegate(client, s, {"scope_key": "file:read", "is_enabled": False})
    assert (await claim()).status_code == 403


async def test_persona_disable_and_delete_fail_closed_for_channel_runtime(
    client, setup_mount, db_session_factory, monkeypatch
):
    s = await setup_mount()
    monkeypatch.setattr(get_settings(), "enable_channel_runtime", True)
    async with db_session_factory() as db:
        await db.execute(
            update(StewardMount)
            .where(StewardMount.id == s.mount.id)
            .values(runtime_type="self_runtime")
        )
        await db.execute(
            update(ChannelBinding)
            .where(ChannelBinding.id == s.binding.id)
            .values(owner_mode="self_runtime", realtime_broadcast_enabled=True)
        )
        await db.commit()
    payload = dict(binding_id=str(s.binding.id), kind="broadcast", dedupe_key="broadcast:persona")
    agent = auth_headers(s.token)
    assert (
        await client.post(API + "/claim", headers=agent, json=payload)
    ).status_code == 200
    async with db_session_factory() as db:
        await db.execute(
            update(AgentPersona)
            .where(AgentPersona.id == s.persona.id)
            .values(status="disabled")
        )
        await db.commit()
    denied_disabled = await client.post(
        API + "/claim", headers=agent, json=payload | {"dedupe_key": "broadcast:persona2"}
    )
    assert denied_disabled.status_code == 403, denied_disabled.text
    async with db_session_factory() as db:
        await db.execute(
            update(AgentPersona)
            .where(AgentPersona.id == s.persona.id)
            .values(status="active", deleted_at=datetime.now(timezone.utc))
        )
        await db.commit()
    denied_deleted = await client.post(
        API + "/claim", headers=agent, json=payload | {"dedupe_key": "broadcast:persona3"}
    )
    assert denied_deleted.status_code == 403, denied_deleted.text


async def test_identity_session(client, db_session_factory, monkeypatch):
    web = auth_headers((await login_user(client, "admin", "Admin@123456"))[0])
    other = auth_headers((await login_user(client, "zhangsan", "User@123456"))[0])
    settings = get_settings()
    monkeypatch.setattr(settings, "feishu_oauth_app_id", "")
    assert (await client.post(OAUTH + "/start", headers=web)).status_code == 503
    for key in ("app_id", "app_secret", "redirect_uri"):
        monkeypatch.setattr(settings, "feishu_oauth_" + key, "mock-" + key)

    async def start(headers=web):
        r = await client.post(OAUTH + "/start", headers=headers)
        assert r.status_code == 200 and "mock-app_secret" not in r.text
        return parse_qs(urlsplit(r.json()["authorize_url"]).query)["state"][0]

    async def complete(state, headers=web):
        return await client.post(
            OAUTH + "/complete", headers=headers, json={"code": "test-code", "state": state}
        )

    calls = []

    fail_provider = False

    async def exchange(self, request, **kwargs):
        if fail_provider:
            raise httpx.ConnectError("private-provider-detail")
        calls.append(request.url.path)
        if request.method == "POST":
            return httpx.Response(200, json={"access_token": "test-user-token"}, request=request)
        assert request.headers["authorization"] == "Bearer test-user-token"
        return httpx.Response(
            200, json={"code": 0, "data": {"open_id": "ou_test"}}, request=request
        )

    original = httpx.AsyncClient.send

    async def mock_send(self, request, **kwargs):
        if request.url.host == "open.feishu.cn":
            return await exchange(self, request, **kwargs)
        return await original(self, request, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", mock_send)
    state = await start()
    async with db_session_factory() as db:
        session = await db.scalar(select(ExternalIdentityAuthSession))
        assert session.state_hash == hashlib.sha256(state.encode()).hexdigest()
        session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        await db.commit()
    assert (await complete(state)).status_code in (400, 410)
    state = await start()
    assert (await complete(state, other)).status_code == 400
    responses = await asyncio.gather(complete(state), complete(state))
    assert sorted(r.status_code for r in responses) == [200, 400]
    assert len(calls) == 2
    link = next(r.json() for r in responses if r.status_code == 200)
    assert link["verified_at"] and link["external_user_id"] == "ou_test"
    path = IDENTITY + "/links/" + link["id"]
    assert (await client.delete(path, headers=other)).status_code == 404
    assert (await client.delete(path, headers=web)).status_code == 204
    assert (await client.get(IDENTITY + "/links/me", headers=web)).json()[0]["verified_at"] is None
    assert (await complete(await start(other), other)).status_code == 409
    assert (await complete(await start())).json()["id"] == link["id"]

    state = await start()
    fail_provider = True
    failure = await complete(state)
    assert failure.status_code == 502 and "private-provider-detail" not in failure.text
    assert (await complete(state)).status_code == 400


async def test_unlink_revokes_hosted_delivery(client, setup_mount, monkeypatch):
    monkeypatch.setattr(get_settings(), "enable_channel_runtime", True)
    s = await setup_mount("user_personal_hosted")
    agent = auth_headers(s.token)
    assert (await client.get(IDENTITY + "/links/me", headers=agent)).status_code == 403
    payload = dict(binding_id=str(s.binding.id), kind="interaction", dedupe_key="interaction:a")
    assert (await client.post(API + "/claim", headers=agent, json=payload)).status_code == 200
    await delegate(client, s, {"scope_key": "file:read", "is_enabled": False})
    assert (await client.post(API + "/claim", headers=agent, json=payload)).status_code == 403
    await delegate(client, s, {"scope_key": "file:read", "is_enabled": True})
    path = IDENTITY + "/links/" + str(s.link.id)
    assert (await client.delete(path, headers=auth_headers(s.web))).status_code == 204
    payload["dedupe_key"] = "interaction:b"
    assert (await client.post(API + "/claim", headers=agent, json=payload)).status_code == 403
    await call(client, s.token, "steward_resolve_context", s.ctx, denied=True)


async def test_disabled_persona_blocks_new_channel_delivery(
    client, setup_mount, monkeypatch
):
    monkeypatch.setattr(get_settings(), "enable_channel_runtime", True)
    s = await setup_mount("user_personal_hosted")
    agent = auth_headers(s.token)
    payload = {
        "binding_id": str(s.binding.id),
        "kind": "interaction",
        "dedupe_key": "persona-lifecycle:before-disable",
    }
    first = await client.post(API + "/claim", headers=agent, json=payload)
    assert first.status_code == 200, first.text

    persona = s.persona
    body = {
        "name": persona.name,
        "avatar": persona.avatar,
        "role_preset": persona.role_preset,
        "system_prompt": persona.system_prompt,
        "bound_skill_ids_json": list(persona.bound_skill_ids_json or []),
        "preferred_model_id": (
            str(persona.preferred_model_id) if persona.preferred_model_id else None
        ),
        "default_drawer_ids_json": list(persona.default_drawer_ids_json or []),
        "allowed_extension_slots_json": list(persona.allowed_extension_slots_json or []),
        "status": "disabled",
    }
    disabled = await client.put(
        f"/api/v1/stewards/personas/mine/{persona.id}",
        headers=auth_headers(s.web),
        json=body,
    )
    assert disabled.status_code == 200, disabled.text

    blocked = await client.post(
        API + "/claim",
        headers=agent,
        json=payload | {"dedupe_key": "persona-lifecycle:after-disable"},
    )
    assert blocked.status_code == 403, blocked.text
    assert (
        await client.get(
            "/api/v1/stewards/personas/authorized", headers=agent
        )
    ).status_code == 403
