"""Integration tests for Web single-chat and channel runtime/ask ACL boundaries."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.security import hash_agent_token
from app.core.tenant import DEFAULT_TENANT_ID
from app.models import (
    AgentAssignment,
    AgentDelegationGrant,
    AgentPersona,
    AgentToken,
    AiModelProvider,
    AuditLog,
    ChannelBinding,
    Drawer,
    QuotaPool,
    StewardMount,
    User,
    WebChatMessage,
)
from test_phase1_invariants import auth_headers, login_user


async def _get_pools(db, admin_id):
    priv_pool = await db.scalar(
        select(QuotaPool).where(
            QuotaPool.tenant_id == DEFAULT_TENANT_ID,
            QuotaPool.pool_type == "user_master",
            QuotaPool.owner_user_id == admin_id,
        )
    )
    pub_pool = await db.scalar(
        select(QuotaPool).where(
            QuotaPool.tenant_id == DEFAULT_TENANT_ID,
            QuotaPool.pool_type == "org_public",
        )
    )
    if priv_pool is None:
        priv_pool = QuotaPool(
            tenant_id=DEFAULT_TENANT_ID,
            pool_type="user_master",
            owner_user_id=admin_id,
            quota_limit_bytes=10 * 1024**3,
        )
        db.add(priv_pool)
    if pub_pool is None:
        pub_pool = QuotaPool(
            tenant_id=DEFAULT_TENANT_ID,
            pool_type="org_public",
            quota_limit_bytes=100 * 1024**3,
        )
        db.add(pub_pool)
    await db.flush()
    return priv_pool, pub_pool


async def _seed_chat_fixture(
    db_session_factory,
    *,
    protocol="openai_chat",
    is_local=False,
    confirmed=True,
    privacy_mode="cloud_allowed",
    entry_modes=None,
):
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == "admin")
        )
        assert admin is not None
        priv_pool, pub_pool = await _get_pools(db, admin.id)
        drawer = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name=f"ChatDrawer-{uuid4().hex[:6]}",
            drawer_type="personal",
            owner_user_id=admin.id,
            quota_pool_id=priv_pool.id,
            ai_privacy_mode=privacy_mode,
        )
        public_drawer = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name=f"PubDrawer-{uuid4().hex[:6]}",
            drawer_type="company_public",
            owner_user_id=admin.id,
            quota_pool_id=pub_pool.id,
            visibility_mode="org_open",
            join_policy="auto_join",
            ai_privacy_mode="cloud_allowed",
        )
        provider = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f"test_{uuid4().hex[:8]}",
            display_name="MockLLM",
            base_url="https://mock.llm.local/v1",
            api_key_encrypted="",
            api_protocol=protocol,
            model_id="mock-model",
            model_name="Mock Model",
            capability_slot="text_llm",
            is_local_private=is_local,
            is_default=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name="ChatPersona",
            owner_scope="user_personal",
            owner_user_id=admin.id,
            role_preset="default",
            system_prompt="你是一个严谨的测试助手。",
            default_drawer_ids_json=[],
            status="active",
        )
        raw_tok = f"drw_{uuid4().hex}{uuid4().hex}"
        agent_tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            name="ChatTok",
            agent_type="custom",
            token_hash=hash_agent_token(raw_tok),
            is_active=True,
        )
        db.add_all([drawer, public_drawer, provider, persona, agent_tok])
        await db.flush()

        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name="ChatMount",
            mount_scope="user_personal_hosted",
            runtime_type="self_runtime",
            persona_id=persona.id,
            service_agent_token_id=agent_tok.id,
            owner_user_id=admin.id,
            model_provider_id=provider.id,
            entry_modes_json=entry_modes if entry_modes is not None else ["dm", "group"],
            allowed_scopes_json=["kb:search", "file:read"],
            status="active",
        )
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            agent_token_id=agent_tok.id,
            scope_key="kb:search",
            constraint_json={"drawer_ids": [str(drawer.id), str(public_drawer.id)]},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc)
            + (timedelta(days=-1) if confirmed else timedelta(days=1)),
        )
        db.add_all([mount, grant])
        await db.commit()
        return admin.id, drawer.id, public_drawer.id, mount.id, raw_tok, grant.id


@pytest.mark.asyncio
async def test_web_chat_dm_disabled_and_unconfirmed_grant(client, db_session_factory):
    tok, _ = await login_user(client, "admin", "Admin@123456")
    _, _, _, mount_id, _, _ = await _seed_chat_fixture(db_session_factory, entry_modes=["group"])
    resp = await client.post(
        "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(mount_id)}
    )
    assert resp.status_code == 403

    _, _, _, mount2_id, _, _ = await _seed_chat_fixture(db_session_factory, confirmed=False)
    s_resp = await client.post(
        "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(mount2_id)}
    )
    assert s_resp.status_code == 201
    sid = s_resp.json()["id"]
    m_resp = await client.post(
        f"/api/v1/chat/sessions/{sid}/messages",
        headers=auth_headers(tok),
        json={"content": "查一下资料"},
    )
    assert m_resp.status_code == 200
    assert m_resp.json()["status"] == "denied_consent"
    async with db_session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == "web_chat.turn", AuditLog.target_id == mount2_id
            )
        )
        assert audit is not None
        assert audit.result == "denied_delegation"


@pytest.mark.asyncio
async def test_web_chat_privacy_modes_and_protocols(client, db_session_factory, monkeypatch):
    tok, _ = await login_user(client, "admin", "Admin@123456")
    called = []

    async def fake_post_chat(model, payload):
        called.append((model.api_protocol, payload))
        if model.api_protocol == "openai_responses":
            return {
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "responses ok"}]}
                ]
            }
        if "tools" in payload and not any(m.get("role") == "tool" for m in payload["messages"]):
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "drawer_list_accessible", "arguments": "{}"},
                                }
                            ],
                        }
                    }
                ]
            }
        return {"choices": [{"message": {"role": "assistant", "content": "chat tool ok"}}]}

    monkeypatch.setattr("app.services.agent_chat_service._post_upstream", fake_post_chat)

    # disabled blocks model call completely
    _, _, _, m_dis, _, _ = await _seed_chat_fixture(db_session_factory, privacy_mode="disabled")
    sid = (
        await client.post(
            "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(m_dis)}
        )
    ).json()["id"]
    r_dis = await client.post(
        f"/api/v1/chat/sessions/{sid}/messages",
        headers=auth_headers(tok),
        json={"content": "hello"},
    )
    assert r_dis.status_code == 200
    assert r_dis.json()["status"] == "no_model"
    assert not called

    # local_only blocks cloud model
    _, _, _, m_loc, _, _ = await _seed_chat_fixture(
        db_session_factory, privacy_mode="local_only", is_local=False
    )
    sid_loc = (
        await client.post(
            "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(m_loc)}
        )
    ).json()["id"]
    r_loc = await client.post(
        f"/api/v1/chat/sessions/{sid_loc}/messages",
        headers=auth_headers(tok),
        json={"content": "hello"},
    )
    assert r_loc.status_code == 200
    assert r_loc.json()["status"] == "no_model"
    assert not called

    # openai_chat tool loop works and persists audit + messages
    _, _, _, m_chat, _, _ = await _seed_chat_fixture(db_session_factory, protocol="openai_chat")
    sid_c = (
        await client.post(
            "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(m_chat)}
        )
    ).json()["id"]
    r_c = await client.post(
        f"/api/v1/chat/sessions/{sid_c}/messages",
        headers=auth_headers(tok),
        json={"content": "有哪些抽屉"},
    )
    assert r_c.status_code == 200
    body_c = r_c.json()
    assert body_c["status"] == "ok"
    assert body_c["assistant_message"]["content"] == "chat tool ok"
    assert body_c["assistant_message"]["tool_calls"][0]["tool"] == "drawer_list_accessible"
    async with db_session_factory() as db:
        msgs = (
            await db.execute(select(WebChatMessage).where(WebChatMessage.session_id == sid_c))
        ).scalars().all()
        assert len(msgs) == 2

    # openai_responses works cleanly
    _, _, _, m_resp, _, _ = await _seed_chat_fixture(
        db_session_factory, protocol="openai_responses"
    )
    sid_r = (
        await client.post(
            "/api/v1/chat/sessions", headers=auth_headers(tok), json={"mount_id": str(m_resp)}
        )
    ).json()["id"]
    r_r = await client.post(
        f"/api/v1/chat/sessions/{sid_r}/messages",
        headers=auth_headers(tok),
        json={"content": "hi"},
    )
    assert r_r.status_code == 200
    assert r_r.json()["status"] == "ok"
    assert r_r.json()["assistant_message"]["content"] == "responses ok"


@pytest.mark.asyncio
async def test_web_chat_cross_user_isolation(client, db_session_factory):
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    _, _, _, mount_id, _, _ = await _seed_chat_fixture(db_session_factory)
    sid = (
        await client.post(
            "/api/v1/chat/sessions",
            headers=auth_headers(admin_tok),
            json={"mount_id": str(mount_id)},
        )
    ).json()["id"]

    u_resp = await client.post(
        "/api/v1/org/users",
        headers=auth_headers(admin_tok),
        json={
            "username": "chat_other",
            "email": "chat_other@company.local",
            "password": "Password123!",
            "display_name": "Other",
            "global_role": "employee",
        },
    )
    assert u_resp.status_code in (200, 201), u_resp.text
    other_tok, _ = await login_user(client, "chat_other", "Password123!")

    assert (
        await client.get(f"/api/v1/chat/sessions/{sid}/messages", headers=auth_headers(other_tok))
    ).status_code == 404
    assert (
        await client.post(
            f"/api/v1/chat/sessions/{sid}/messages",
            headers=auth_headers(other_tok),
            json={"content": "peek"},
        )
    ).status_code == 404
    assert (
        await client.post(
            "/api/v1/chat/sessions",
            headers=auth_headers(other_tok),
            json={"mount_id": str(mount_id)},
        )
    ).status_code == 403


@pytest.mark.asyncio
async def test_runtime_ask_group_mode_excludes_personal_drawers(
    client, db_session_factory, monkeypatch
):
    async with db_session_factory() as db:
        admin = await db.scalar(
            select(User).where(User.tenant_id == DEFAULT_TENANT_ID, User.username == "admin")
        )
        priv_pool, pub_pool = await _get_pools(db, admin.id)
        pub = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name="GrpPub",
            drawer_type="company_public",
            owner_user_id=admin.id,
            quota_pool_id=pub_pool.id,
            visibility_mode="org_open",
            join_policy="auto_join",
        )
        priv = Drawer(
            tenant_id=DEFAULT_TENANT_ID,
            name="GrpPriv",
            drawer_type="personal",
            owner_user_id=admin.id,
            quota_pool_id=priv_pool.id,
        )
        provider = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f"grp_{uuid4().hex[:8]}",
            display_name="GrpLLM",
            base_url="https://mock.llm.local/v1",
            api_key_encrypted="",
            api_protocol="openai_chat",
            model_id="mock-model",
            model_name="Mock Model",
            capability_slot="text_llm",
            is_default=True,
        )
        persona = AgentPersona(
            tenant_id=DEFAULT_TENANT_ID,
            name="OrgBot",
            owner_scope="org_shared",
            owner_user_id=None,
            role_preset="default",
            system_prompt="org bot",
            default_drawer_ids_json=[],
            status="active",
        )
        from app.core.security import generate_agent_token

        raw_tok, tok_hash = generate_agent_token()
        tok = AgentToken(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            name="OrgTok",
            agent_type="custom",
            token_hash=tok_hash,
            is_active=True,
        )
        db.add_all([pub, priv, provider, persona, tok])
        await db.flush()
        mount = StewardMount(
            tenant_id=DEFAULT_TENANT_ID,
            name="OrgMount",
            mount_scope="org_group",
            runtime_type="self_runtime",
            persona_id=persona.id,
            service_agent_token_id=tok.id,
            owner_user_id=admin.id,
            model_provider_id=provider.id,
            entry_modes_json=["dm", "group"],
            allowed_scopes_json=["kb:search"],
            status="active",
        )
        grant = AgentDelegationGrant(
            tenant_id=DEFAULT_TENANT_ID,
            user_id=admin.id,
            agent_token_id=tok.id,
            scope_key="kb:search",
            constraint_json={"drawer_ids": [str(pub.id), str(priv.id)]},
            is_enabled=True,
            require_passphrase=False,
            confirmed_in_web_at=datetime.now(timezone.utc) - timedelta(days=1),
        )
        db.add_all([mount, grant])
        await db.flush()
        db.add(AgentAssignment(tenant_id=DEFAULT_TENANT_ID, mount_id=mount.id, user_id=admin.id, role="owner"))
        await db.flush()
        binding = ChannelBinding(
            tenant_id=DEFAULT_TENANT_ID,
            platform="feishu_group",
            external_chat_id="oc_test_group_1",
            display_name="测试群",
            bound_drawer_ids_json=[str(pub.id)],
            owner_mode="self_runtime",
            primary_broadcaster_mount_id=mount.id,
            responder_mount_ids_json=[str(mount.id)],
            enabled=True,
        )
        db.add(binding)
        await db.commit()
        mount_id = mount.id
        priv_name = priv.name
        pub_name = pub.name

    seen_tool_outputs = []

    async def fake_post(model, payload):
        msgs = payload["messages"]
        if not any(m.get("role") == "tool" for m in msgs):
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {"name": "drawer_list_accessible", "arguments": "{}"},
                                }
                            ],
                        }
                    }
                ]
            }
        seen_tool_outputs.extend([m["content"] for m in msgs if m.get("role") == "tool"])
        return {"choices": [{"message": {"role": "assistant", "content": "group answer"}}]}

    monkeypatch.setattr("app.services.agent_chat_service._post_upstream", fake_post)

    resp = await client.post(
        "/api/v1/stewards/runtime/ask",
        headers=auth_headers(raw_tok),
        json={
            "context": {
                "platform": "feishu_group",
                "external_chat_id": "oc_test_group_1",
                "sender_external_id": "ou_someone",
                "target_mount_id": str(mount_id),
            },
            "prompt": "列出可访问抽屉",
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "ok"
    joined = " ".join(seen_tool_outputs)
    assert pub_name in joined
    assert priv_name not in joined

    async with db_session_factory() as db:
        audit = await db.scalar(
            select(AuditLog).where(
                AuditLog.action == "steward.runtime_ask", AuditLog.target_id == mount_id
            )
        )
        assert audit is not None
        assert audit.result == "success"
