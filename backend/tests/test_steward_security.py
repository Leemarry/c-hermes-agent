"""Exercise the real JSON-RPC boundary on a fresh Postgres, before either B branch is merged."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models import (
    AgentPersona,
    AgentToken,
    AssetNode,
    AssetShare,
    AuditLog,
    ChannelBinding,
    Collection,
    CollectionGrant,
    Drawer,
    DrawerGrant,
    ExternalIdentityLink,
    OriginRecord,
    StewardMount,
    User,
    WikiPage,
    WikiRevision,
)
from test_phase1_invariants import auth_headers, login_user


async def call(client, token, name, args, context=None, *, denied=False, path="/api/v1/mcp"):
    params = {"name": name, "arguments": args}
    if context is not None:
        params["_meta"] = {"steward": context}
    response = await client.post(
        path,
        headers=auth_headers(token),
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": params,
        },
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    content = result["content"][0]["text"]
    assert result["isError"] is denied, content
    if denied:
        assert "403" in content or "422" in content, content
        return
    return json.loads(content)


async def delegate(client, setup, *grants):
    response = await client.put(
        f"/api/v1/agents/tokens/{setup.token_id}/delegations",
        headers=auth_headers(setup.web),
        json={"confirmed_in_web": True, "grants": list(grants)},
    )
    assert response.status_code == 200, response.text


@pytest.fixture
async def setup_mount(client, db_session_factory):
    async def create(scope="org_group", *, username="admin", consent=True):
        group = scope == "org_group"
        hosted = scope == "user_personal_hosted"
        web, user = await login_user(
            client, username, "Admin@123456" if username == "admin" else "User@123456"
        )
        token = (
            await client.post(
                "/api/v1/agents/tokens",
                headers=auth_headers(web),
                json={"name": scope, "agent_type": "custom" if hosted else "hermes"},
            )
        ).json()
        uid = UUID(user["id"])
        token_id = UUID(token["id"])
        platform = "feishu_group" if group else "feishu_dm"
        sender = f"external-{username}"
        scopes = ["kb:search", "file:read", "governance:approve_access", "file:submit_public"]
        async with db_session_factory() as db:
            drawers = (await db.scalars(select(Drawer))).all()
            own = next(
                d.id for d in drawers if d.owner_user_id == uid and d.drawer_type == "personal"
            )
            other = next(
                d.id for d in drawers if d.owner_user_id != uid and d.drawer_type == "personal"
            )
            public = next(d.id for d in drawers if d.visibility_mode == "org_open")
            vip = next(d.id for d in drawers if d.visibility_mode == "discoverable")
            persona = AgentPersona(
                name="PM",
                owner_scope="org_shared" if group else "user_personal",
                owner_user_id=None if group else uid,
                allowed_extension_slots_json=["shell"],
            )
            link = (
                None
                if group
                else ExternalIdentityLink(
                    user_id=uid,
                    platform=platform,
                    external_user_id=sender,
                    verified_at=datetime.now(timezone.utc),
                )
            )
            db.add(persona)
            if link:
                db.add(link)
            await db.flush()
            mount = StewardMount(
                name="PM",
                persona_id=persona.id,
                mount_scope=scope,
                runtime_type="self_runtime" if hosted else "hermes",
                service_agent_token_id=token_id,
                allowed_scopes_json=scopes,
                status="active",
                allowed_extension_slots_json=["shell"],
            )
            db.add(mount)
            await db.flush()
            chat = str(uuid4())
            bound = [public, own, other] if group else [public, vip, own, other]
            binding = ChannelBinding(
                platform=platform,
                external_chat_id=chat,
                display_name="研发",
                external_identity_link_id=link.id if link else None,
                owner_mode="self_runtime" if hosted else "external_steward",
                bound_drawer_ids_json=list(map(str, bound)),
                enabled=True,
                responder_mount_ids_json=[str(mount.id)],
                primary_broadcaster_mount_id=mount.id,
            )
            db.add(binding)
            await db.commit()
            ctx = dict(
                platform=platform,
                external_chat_id=chat,
                sender_external_id=sender,
                target_mount_id=str(mount.id),
            )
            s = SimpleNamespace(
                web=web,
                uid=uid,
                token=token["raw_token"],
                token_id=token_id,
                own=own,
                other=other,
                public=public,
                vip=vip,
                ctx=ctx,
                mount=mount,
                binding=binding,
                persona=persona,
                link=link,
            )
        if consent:
            await delegate(client, s, *[dict(scope_key=k, is_enabled=True) for k in scopes])
        return s

    return create


async def test_group_isolation_sql_search_and_wiki(client, setup_mount, db_session_factory):
    s = await setup_mount()
    async with db_session_factory() as db:
        pages = []
        for d in [s.public, s.own, s.vip, s.other]:
            page = WikiPage(drawer_id=d, title="needle", slug="needle", content_md=str(d))
            db.add(page)
            pages.append(page)
        await db.flush()
        db.add(
            WikiRevision(
                wiki_page_id=pages[0].id,
                revision_num=1,
                status="candidate_pending",
                content_md="unpublished-secret",
            )
        )
        origin = OriginRecord(
            origin_uploader_id=s.uid,
            origin_drawer_id=s.other,
            origin_filename="needle",
            origin_sha256="a" * 64,
        )
        db.add(origin)
        await db.flush()
        asset = AssetNode(
            drawer_id=s.other,
            origin_id=origin.id,
            title="needle",
            mime_type="text/plain",
            created_by=s.uid,
        )
        db.add(asset)
        await db.flush()
        db.add(AssetShare(asset_id=asset.id, target_user_id=s.uid, shared_by=s.uid))
        await db.commit()
    out = await call(client, s.token, "steward_resolve_context", s.ctx)
    assert out["mode"] == "group_mode" and out["drawer_ids"] == [str(s.public)]
    assert out["allowed_extension_slots"] == []
    assert set(out["allowed_tools"]) >= {"kb_federated_search", "wiki_read_and_cite"}
    assert "access_request_decide" not in out["allowed_tools"]
    assert "file_upload_text_or_base64" not in out["allowed_tools"]
    listed = await call(client, s.token, "drawer_list_accessible", {}, s.ctx)
    assert [d["id"] for d in listed["accessible"]] == [str(s.public)] and not listed["discoverable"]
    hits = await call(
        client, s.token, "kb_federated_search", {"query": "needle"}, s.ctx, path="/mcp"
    )
    assert [h["drawer_id"] for h in hits["hits"]] == [str(s.public)]
    wiki = await call(client, s.token, "wiki_read_and_cite", {"page_id": str(pages[0].id)}, s.ctx)
    assert wiki["content_md"] == str(s.public) and "unpublished-secret" not in str(wiki)
    for page in pages[1:]:
        await call(
            client,
            s.token,
            "kb_federated_search",
            {"query": "needle", "drawer_id": str(page.drawer_id)},
            s.ctx,
            denied=True,
        )
        await call(
            client, s.token, "wiki_read_and_cite", {"page_id": str(page.id)}, s.ctx, denied=True
        )
    await call(
        client,
        s.token,
        "access_request_decide",
        {"request_id": str(uuid4()), "decision": "approve"},
        s.ctx,
        denied=True,
    )
    async with db_session_factory() as db:
        rows = (
            await db.scalars(select(AuditLog).where(AuditLog.agent_token_id == s.token_id))
        ).all()
        assert any(r.result.startswith("denied") for r in rows)
        assert any(r.action == "steward.resolve_context" and r.result == "success" for r in rows)
        assert all(
            r.actor_user_id == s.uid and r.auth_mode == "agent_mcp" and r.delegation_grant_id
            for r in rows
            if r.result == "success"
        )


async def test_no_context_bypass_or_role_and_chat_switch(client, setup_mount, db_session_factory):
    a, b = await setup_mount(), await setup_mount()
    for path in ["/mcp", "/api/v1/mcp"]:
        await call(client, a.token, "drawer_list_accessible", {}, denied=True, path=path)
    for path in ["/api/v1/drawers", "/api/v1/audit/logs", "/api/v1/notifications/summary"]:
        assert (await client.get(path, headers=auth_headers(a.token, "mcp"))).status_code == 403
    for bad in [
        b.ctx,
        a.ctx | {"external_chat_id": b.ctx["external_chat_id"]},
        a.ctx | {"target_mount_id": str(b.mount.id)},
        a.ctx | {"platform": "feishu_dm"},
        a.ctx | {"drawer_ids": [str(a.own)]},
    ]:
        await call(client, a.token, "steward_resolve_context", bad, denied=True)
    await call(client, a.web, "steward_resolve_context", a.ctx, denied=True)
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, a.binding.id)
        binding.responder_mount_ids_json = [str(a.mount.id), str(b.mount.id)]
        binding.bound_drawer_ids_json = [str(a.public), str(a.vip)]
        (await db.get(AgentPersona, a.persona.id)).default_drawer_ids_json = [str(a.public)]
        (await db.get(AgentPersona, b.persona.id)).default_drawer_ids_json = [str(a.vip)]
        (await db.get(StewardMount, b.mount.id)).allowed_scopes_json = ["kb:search"]
        await db.commit()
    same_chat = b.ctx | {"external_chat_id": a.ctx["external_chat_id"]}
    out = await call(client, b.token, "steward_resolve_context", same_chat)
    assert out["drawer_ids"] == [str(a.vip)] and "wiki_read_and_cite" not in out["allowed_tools"]
    assert (await call(client, a.token, "steward_resolve_context", a.ctx))["drawer_ids"] == [
        str(a.public)
    ]
    await call(client, a.token, "drawer_list_accessible", {}, same_chat, denied=True)
    async with db_session_factory() as db:
        (await db.get(ChannelBinding, a.binding.id)).enabled = False
        (await db.get(StewardMount, b.mount.id)).status = "disabled"
        await db.commit()
    await call(client, a.token, "drawer_list_accessible", {}, a.ctx, denied=True)
    await call(client, b.token, "drawer_list_accessible", {}, b.ctx, denied=True)
    await call(client, b.token, "drawer_list_accessible", {}, denied=True)


@pytest.mark.parametrize(
    "scope,mode",
    [("user_personal_byo", "dm_mode"), ("user_personal_hosted", "personal_hosted_mode")],
)
async def test_verified_dm_and_hosted_tenant_require_live_consent(
    scope, mode, client, setup_mount, db_session_factory
):
    s = await setup_mount(scope, consent=False)
    await call(client, s.token, "steward_resolve_context", s.ctx, denied=True)
    await delegate(
        client,
        s,
        dict(
            scope_key="kb:search",
            is_enabled=True,
            constraint_json={"drawer_ids": [str(s.own), str(s.other)]},
        ),
        dict(
            scope_key="file:read", is_enabled=True, constraint_json={"drawer_ids": [str(s.public)]}
        ),
        dict(scope_key="governance:approve_access", is_enabled=True, require_passphrase=True),
    )
    async with db_session_factory() as db:
        # Even an explicit accidental grant on a different tenant's personal drawer must not cross the boundary.
        db.add(DrawerGrant(drawer_id=s.other, subject_type="user", subject_id=s.uid, role="editor"))
        await db.commit()
    out = await call(client, s.token, "steward_resolve_context", s.ctx)
    assert out["mode"] == mode and set(out["drawer_ids"]) == {str(s.own), str(s.public)}
    assert out["tool_drawer_ids"]["kb_federated_search"] == [str(s.own)]
    assert out["tool_drawer_ids"]["wiki_read_and_cite"] == [str(s.public)]
    assert "access_request_decide" not in out["allowed_tools"]
    await call(
        client,
        s.token,
        "steward_resolve_context",
        s.ctx | {"sender_external_id": "someone-else"},
        denied=True,
    )
    await call(
        client,
        s.token,
        "kb_federated_search",
        dict(drawer_id=str(s.public), query="a"),
        s.ctx,
        denied=True,
    )
    await delegate(client, s, dict(scope_key="kb:search", is_enabled=False))
    await call(client, s.token, "drawer_list_accessible", {}, s.ctx, denied=True)
    await delegate(
        client, s, dict(scope_key="kb:search", is_enabled=True, constraint_json={"drawer_ids": []})
    )
    await call(client, s.token, "drawer_list_accessible", {}, s.ctx, denied=True)
    async with db_session_factory() as db:
        (await db.get(ExternalIdentityLink, s.link.id)).verified_at = None
        await db.commit()
    await call(client, s.token, "steward_resolve_context", s.ctx, denied=True)
    async with db_session_factory() as db:
        link = await db.get(ExternalIdentityLink, s.link.id)
        link.verified_at = datetime.now(timezone.utc)
        link.user_id = await db.scalar(select(User.id).where(User.username == "zhangsan"))
        await db.commit()
    await call(client, s.token, "steward_resolve_context", s.ctx, denied=True)


async def test_live_collab_revocation_and_collection_deny(client, setup_mount, db_session_factory):
    s = await setup_mount(username="zhangsan")
    admin, _ = await login_user(client, "admin", "Admin@123456")
    res = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(admin),
        json={
            "name": "collab",
            "drawer_type": "collab",
            "carve_quota_mb": 10,
            "initial_member_ids": [str(s.uid)],
        },
    )
    assert res.status_code == 201, res.text
    did = UUID(res.json()["id"])
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding.id)
        binding.bound_drawer_ids_json = [str(did), str(s.vip)]
        col = await db.scalar(select(Collection.id).where(Collection.drawer_id == did))
        db.add(
            CollectionGrant(collection_id=col, subject_type="user", subject_id=s.uid, effect="deny")
        )
        db.add(WikiPage(drawer_id=did, collection_id=col, slug="hidden", title="needle"))
        db.add(WikiPage(drawer_id=did, slug="log", page_type="log", title="needle"))
        grant = await db.scalar(
            select(DrawerGrant).where(DrawerGrant.drawer_id == did, DrawerGrant.subject_id == s.uid)
        )
        await db.commit()
    out = await call(client, s.token, "steward_resolve_context", s.ctx)
    assert out["drawer_ids"] == [str(did)]
    assert (await call(client, s.token, "kb_federated_search", {"query": "needle"}, s.ctx))[
        "hits"
    ] == []
    kick = await client.delete(
        f"/api/v1/drawers/{did}/grants/{grant.id}", headers=auth_headers(admin)
    )
    assert kick.status_code == 204
    await call(client, s.token, "kb_federated_search", {"query": "needle"}, s.ctx, denied=True)
    async with db_session_factory() as db:
        (await db.get(AgentToken, s.token_id)).is_active = False
        await db.commit()
    assert (await client.post("/mcp", headers=auth_headers(s.token), json={})).status_code == 401
