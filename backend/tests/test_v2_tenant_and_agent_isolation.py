"""V2 Stage 1 redline tests: tenant isolation, agent assignment and secret redaction."""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.core.security import hash_password
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models import (
    AgentAssignment,
    AiModelProvider,
    AssetNode,
    AuditLog,
    ChannelBinding,
    Department,
    StewardMount,
    Tenant,
    User,
)
from app.services.bootstrap_service import provision_personal_drawer_for_user

DEFAULT_ADMIN_PASSWORD = "Admin@123456"


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _login(client, username: str, password: str, tenant_slug: str | None = None):
    payload = {"username": username, "password": password}
    if tenant_slug is not None:
        payload["tenant_slug"] = tenant_slug
    resp = await client.post("/api/v1/auth/login", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["access_token"], data["user"]


async def _seed_second_tenant(db_session_factory):
    tenant_id = uuid4()
    password = "TenantB@123456"
    async with db_session_factory() as db:
        db.add(
            Tenant(
                id=tenant_id,
                slug="tenant-b",
                name="租户 B",
                status="active",
                max_agents=10,
                max_channel_accounts=10,
                allow_employee_create_agent=True,
                allow_private_model_key=True,
                settings_json={},
            )
        )
        await db.flush()
        with tenant_scope(tenant_id):
            dept = Department(name="管理部", sort_order=0)
            db.add(dept)
            await db.flush()
            user = User(
                username="admin",
                email="admin@tenant-b.local",
                password_hash=hash_password(password),
                display_name="租户 B 管理员",
                department_id=dept.id,
                global_role="super_admin",
                status="active",
            )
            db.add(user)
            await db.flush()
            drawer = await provision_personal_drawer_for_user(db, user)
            await db.commit()
            return tenant_id, user.id, drawer.id, password


async def _mcp_call(client, token: str, name: str, args: dict, ctx: dict | None = None):
    params: dict = {"name": name, "arguments": args}
    if ctx is not None:
        params["_meta"] = {"steward": ctx}
    return await client.post(
        "/api/v1/mcp",
        headers=auth_headers(token),
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params},
    )


def _upload(client, headers, drawer_id, filename: str, body: bytes):
    return client.post(
        f"/api/v1/drawers/{drawer_id}/assets",
        headers=headers,
        files={"file": (filename, body, "text/plain")},
    )


async def test_cross_tenant_isolation_rejects_reads_search_models_and_audit(
    client, db_session_factory
):
    a_token, _ = await _login(client, "admin", DEFAULT_ADMIN_PASSWORD)
    a_headers = auth_headers(a_token)

    b_tenant_id, b_user_id, b_drawer_id, b_password = await _seed_second_tenant(db_session_factory)
    b_token, b_user = await _login(client, "admin", b_password, "tenant-b")
    b_headers = auth_headers(b_token)
    assert UUID(b_user["id"]) == b_user_id
    a_user_id = str((await _login(client, "admin", DEFAULT_ADMIN_PASSWORD))[1]["id"])

    wrong_login = await client.post(
        "/api/v1/auth/login", json={"username": "admin", "password": b_password}
    )
    assert wrong_login.status_code == 401

    a_drawers_resp = await client.get("/api/v1/drawers", headers=a_headers)
    assert a_drawers_resp.status_code == 200, a_drawers_resp.text
    a_drawers = a_drawers_resp.json()
    a_ids = {d["id"] for d in a_drawers["accessible"] + a_drawers["discoverable"]}
    a_personal = next(d for d in a_drawers["accessible"] if d["drawer_type"] == "personal")

    b_drawers_resp = await client.get("/api/v1/drawers", headers=b_headers)
    assert b_drawers_resp.status_code == 200, b_drawers_resp.text
    b_drawers = b_drawers_resp.json()
    b_ids = {d["id"] for d in b_drawers["accessible"] + b_drawers["discoverable"]}
    assert str(b_drawer_id) not in a_ids
    assert a_ids.isdisjoint(b_ids)
    assert b_drawers["accessible"][0]["id"] == str(b_drawer_id)

    marker_a = f"redpanda{uuid4().hex[:10]}"
    marker_b = f"bluepeacock{uuid4().hex[:10]}"
    asset_a = await _upload(client, a_headers, a_personal["id"], f"{marker_a}.txt", b"alpha")
    asset_b = await _upload(client, b_headers, b_drawer_id, f"{marker_b}.txt", b"bravo")
    assert asset_a.status_code == 201, asset_a.text
    assert asset_b.status_code == 201, asset_b.text
    asset_a_id = asset_a.json()["id"]
    asset_b_id = asset_b.json()["id"]

    # Direct cross-tenant read/list/wiki requests must fail closed.
    for path, headers in [
        (f"/api/v1/drawers/{b_drawer_id}/assets", a_headers),
        (f"/api/v1/drawers/{b_drawer_id}/wiki", a_headers),
        (f"/api/v1/assets/{asset_b_id}/content", a_headers),
        (f"/api/v1/assets/{asset_b_id}/lineage", a_headers),
        (f"/api/v1/drawers/{a_personal['id']}/assets", b_headers),
        (f"/api/v1/assets/{asset_a_id}/content", b_headers),
    ]:
        resp = await client.get(path, headers=headers)
        assert resp.status_code in (403, 404), (path, resp.status_code, resp.text)

    # Search must stay inside each tenant; an explicit foreign drawer_id yields no hits.
    a_search = await client.post(
        "/api/v1/search", headers=a_headers, json={"query": marker_b, "limit": 20}
    )
    assert a_search.status_code == 200, a_search.text
    assert a_search.json()["hits"] == []
    b_search_a = await client.post(
        "/api/v1/search", headers=b_headers, json={"query": marker_a, "limit": 20}
    )
    assert b_search_a.status_code == 200, b_search_a.text
    assert b_search_a.json()["hits"] == []
    b_search_b = await client.post(
        "/api/v1/search", headers=b_headers, json={"query": marker_b, "limit": 20}
    )
    assert b_search_b.status_code == 200, b_search_b.text
    assert any(hit.get("asset_id") == asset_b_id for hit in b_search_b.json()["hits"])

    cross_search = await client.post(
        "/api/v1/search",
        headers=a_headers,
        json={"query": marker_b, "drawer_id": str(b_drawer_id), "limit": 20},
    )
    assert cross_search.status_code == 200, cross_search.text
    assert cross_search.json()["hits"] == []

    # Model providers are tenant-scoped even for identical provider keys.
    secret_b = "sk-tenant-b-private-key-0123456789"
    model_b = await client.post(
        "/api/v1/admin/models",
        headers=b_headers,
        json={
            "provider": "shared-provider",
            "base_url": "https://api.example.invalid/v1",
            "api_key": secret_b,
            "model_id": "b-model",
            "model_name": "B Model",
            "capability_slot": "text_llm",
            "is_default": True,
        },
    )
    assert model_b.status_code == 201, model_b.text
    for headers, expected in [(a_headers, False), (b_headers, True)]:
        response = await client.get("/api/v1/system/capabilities", headers=headers)
        assert response.status_code == 200
        assert response.json()["has_default_text_model"] is expected
        assert (response.json()["tenant_name"] == "租户 B") is expected
        assert secret_b not in response.text
    b_model_id = model_b.json()["id"]
    assert secret_b not in model_b.text

    model_a = await client.post(
        "/api/v1/admin/models",
        headers=a_headers,
        json={
            "provider": "shared-provider",
            "base_url": "https://api.example.invalid/v1",
            "api_key": "sk-tenant-a-private-key-0123456789",
            "model_id": "a-model",
            "model_name": "A Model",
            "capability_slot": "text_llm",
            "is_default": True,
        },
    )
    assert model_a.status_code == 201, model_a.text
    a_model_id = model_a.json()["id"]
    assert a_model_id != b_model_id
    assert (await client.get("/api/v1/admin/models", headers=a_headers)).json() == [
        model_a.json()
    ]
    assert (await client.get("/api/v1/admin/models", headers=b_headers)).json() == [
        model_b.json()
    ]
    assert (
        await client.post(
            f"/api/v1/admin/models/{b_model_id}/set-default", headers=a_headers
        )
    ).status_code == 404

    # Audit ledger must also be isolated per tenant while keeping attribution.
    a_logs_resp = await client.get("/api/v1/audit/logs?limit=500", headers=a_headers)
    assert a_logs_resp.status_code == 200, a_logs_resp.text
    a_logs = a_logs_resp.json()
    assert all(entry["actor_user_id"] != str(b_user_id) for entry in a_logs)
    assert all(entry["target_id"] != asset_b_id for entry in a_logs)
    assert all(entry["target_id"] != b_model_id for entry in a_logs)

    b_logs_resp = await client.get("/api/v1/audit/logs?limit=500", headers=b_headers)
    assert b_logs_resp.status_code == 200, b_logs_resp.text
    b_logs = b_logs_resp.json()
    assert any(entry["target_id"] == asset_b_id for entry in b_logs)
    assert all(entry["target_id"] != asset_a_id for entry in b_logs)
    assert all(entry["actor_user_id"] != a_user_id for entry in b_logs)

    # ORM tenant guard is active defensively in addition to explicit route filters.
    async with db_session_factory() as db:
        with tenant_scope(b_tenant_id):
            scoped_assets = (await db.scalars(select(AssetNode))).all()
            assert {str(a.id) for a in scoped_assets} == {asset_b_id}
            assert all(a.tenant_id == b_tenant_id for a in scoped_assets)
        all_assets = (
            await db.scalars(select(AssetNode).execution_options(tenant_bypass=True))
        ).all()
        assert {asset_a_id, asset_b_id} <= {str(a.id) for a in all_assets}


async def _create_group_mount(client, db_session_factory, a_headers, *, model_override=None):
    token_resp = await client.post(
        "/api/v1/agents/tokens",
        headers=a_headers,
        json={"name": f"stage1-token-{uuid4().hex[:6]}", "agent_type": "hermes"},
    )
    assert token_resp.status_code == 201, token_resp.text
    token_data = token_resp.json()
    token_id = UUID(token_data["id"])

    persona_resp = await client.post(
        "/api/v1/stewards/personas",
        headers=a_headers,
        json={"name": f"Stage1 角色 {uuid4().hex[:6]}", "owner_scope": "org_shared"},
    )
    assert persona_resp.status_code == 201, persona_resp.text
    persona_id = persona_resp.json()["id"]

    drawers = (await client.get("/api/v1/drawers", headers=a_headers)).json()
    public_id = next(
        d["id"] for d in drawers["accessible"] if d["drawer_type"] == "company_public"
    )

    mount_body = {
        "name": f"Stage1 挂载 {uuid4().hex[:6]}",
        "mount_scope": "org_group",
        "runtime_type": "hermes",
        "persona_id": persona_id,
        "service_agent_token_id": str(token_id),
        "allowed_scopes_json": ["kb:search"],
        "entry_modes_json": ["dm", "group"],
        "status": "active",
    }
    if model_override is not None:
        mount_body["model_override_json"] = model_override
    mount_resp = await client.post(
        "/api/v1/stewards/mounts", headers=a_headers, json=mount_body
    )
    assert mount_resp.status_code == 201, mount_resp.text
    mount_data = mount_resp.json()
    mount_id = UUID(mount_data["id"])

    chat_id = f"oc_stage1_{uuid4().hex}"
    async with db_session_factory() as db:
        db.add(
            ChannelBinding(
                platform="feishu_group",
                external_chat_id=chat_id,
                display_name="Stage1 测试群",
                owner_mode="external_steward",
                bound_drawer_ids_json=[public_id],
                primary_broadcaster_mount_id=mount_id,
                responder_mount_ids_json=[str(mount_id)],
                enabled=True,
            )
        )
        await db.commit()

    deleg = await client.put(
        f"/api/v1/agents/tokens/{token_id}/delegations",
        headers=a_headers,
        json={
            "confirmed_in_web": True,
            "grants": [{"scope_key": "kb:search", "is_enabled": True}],
        },
    )
    assert deleg.status_code == 200, deleg.text

    ctx = {
        "platform": "feishu_group",
        "external_chat_id": chat_id,
        "sender_external_id": f"sender-{uuid4().hex[:8]}",
        "target_mount_id": str(mount_id),
    }
    return {
        "token": token_data["raw_token"],
        "token_id": token_id,
        "mount_id": mount_id,
        "persona_id": UUID(persona_id),
        "public_id": public_id,
        "ctx": ctx,
        "mount_data": mount_data,
    }


async def test_revoked_agent_assignment_fails_immediately_403(client, db_session_factory):
    a_token, a_user = await _login(client, "admin", DEFAULT_ADMIN_PASSWORD)
    a_headers = auth_headers(a_token)
    uid = UUID(a_user["id"])

    setup = await _create_group_mount(client, db_session_factory, a_headers)
    agent_headers = auth_headers(setup["token"])

    before = await _mcp_call(
        client, setup["token"], "steward_resolve_context", setup["ctx"], setup["ctx"]
    )
    assert before.status_code == 200, before.text
    before_result = before.json()["result"]
    assert before_result["isError"] is False, before_result
    context = json.loads(before_result["content"][0]["text"])
    assert context["mode"] == "group_mode"
    assert context["drawer_ids"] == [setup["public_id"]]

    # Removing the assignment immediately invalidates all mounted endpoints.
    async with db_session_factory() as db:
        deleted = await db.execute(
            delete(AgentAssignment).where(
                AgentAssignment.mount_id == setup["mount_id"],
                AgentAssignment.user_id == uid,
            )
        )
        assert deleted.rowcount == 1
        await db.commit()

    authorized = await client.get(
        "/api/v1/stewards/personas/authorized", headers=agent_headers
    )
    assert authorized.status_code == 403, authorized.text
    blocked = await _mcp_call(
        client, setup["token"], "steward_resolve_context", setup["ctx"], setup["ctx"]
    )
    assert blocked.status_code == 403, blocked.text

    # Restoring the assignment works until the Web-confirmed delegation is revoked.
    async with db_session_factory() as db:
        db.add(
            AgentAssignment(
                mount_id=setup["mount_id"],
                user_id=uid,
                role="owner",
                assigned_by=uid,
            )
        )
        await db.commit()
    restored = await client.get(
        "/api/v1/stewards/personas/authorized", headers=agent_headers
    )
    assert restored.status_code == 200, restored.text

    revoke = await client.put(
        f"/api/v1/agents/tokens/{setup['token_id']}/delegations",
        headers=a_headers,
        json={
            "confirmed_in_web": True,
            "grants": [{"scope_key": "kb:search", "is_enabled": False}],
        },
    )
    assert revoke.status_code == 200, revoke.text
    denied = await _mcp_call(
        client, setup["token"], "steward_resolve_context", setup["ctx"], setup["ctx"]
    )
    assert denied.status_code == 200, denied.text
    denied_result = denied.json()["result"]
    assert denied_result["isError"] is True
    assert "403" in denied_result["content"][0]["text"]

    # Audit entries retain tenant/agent/delegation attribution for both success and denial.
    async with db_session_factory() as db:
        audits = (
            await db.scalars(
                select(AuditLog).where(
                    AuditLog.target_id == setup["mount_id"],
                    AuditLog.target_type == "steward_mount",
                )
            )
        ).all()
    successes = [
        a for a in audits if a.result == "success" and a.auth_mode == "agent_mcp"
    ]
    assert successes
    assert all(a.tenant_id == DEFAULT_TENANT_ID for a in audits)
    assert all(a.agent_token_id == setup["token_id"] for a in successes)
    assert all(a.delegation_grant_id is not None for a in successes)
    assert any(a.result.startswith("denied") for a in audits)


async def test_private_mount_and_model_keys_are_never_echoed(client, db_session_factory):
    a_token, _ = await _login(client, "admin", DEFAULT_ADMIN_PASSWORD)
    a_headers = auth_headers(a_token)

    secret_override = "sk-mount-override-secret-0123456789abcdef"
    secret_provider = "sk-provider-secret-9876543210fedcba"

    setup = await _create_group_mount(
        client,
        db_session_factory,
        a_headers,
        model_override={
            "base_url": "https://api.example.invalid/v1",
            "model_id": "private-override-model",
            "api_protocol": "openai_chat",
            "temperature": 0.2,
            "api_key": secret_override,
        },
    )
    mount_text = json.dumps(setup["mount_data"], ensure_ascii=False)
    assert secret_override not in mount_text
    assert setup["mount_data"]["has_api_key"] is True
    assert setup["mount_data"]["api_key_masked"]
    assert "api_key" not in setup["mount_data"]["model_override_json"]
    assert "api_key_encrypted" not in setup["mount_data"]["model_override_json"]

    listed_mounts = await client.get("/api/v1/stewards/mounts", headers=a_headers)
    assert listed_mounts.status_code == 200, listed_mounts.text
    assert secret_override not in listed_mounts.text

    async with db_session_factory() as db:
        mount = (
            await db.execute(
                select(StewardMount).where(StewardMount.id == setup["mount_id"])
            )
        ).scalar_one()
        stored_override = mount.model_override_json or {}
        assert secret_override not in json.dumps(stored_override)
        assert stored_override.get("api_key_encrypted")
        assert secret_override not in stored_override["api_key_encrypted"]

    provider_resp = await client.post(
        "/api/v1/admin/models",
        headers=a_headers,
        json={
            "provider": "private-provider",
            "base_url": "https://api.example.invalid/v1",
            "api_key": secret_provider,
            "model_id": "private-provider-model",
            "model_name": "Private Provider",
            "capability_slot": "text_llm",
            "raw_config_json": {
                "api_key": secret_provider,
                "authorization": f"Bearer {secret_provider}",
                "note": f"credential {secret_provider}",
                "model": {"id": "private-provider-model"},
            },
        },
    )
    assert provider_resp.status_code == 201, provider_resp.text
    assert secret_provider not in provider_resp.text
    provider_id = UUID(provider_resp.json()["id"])

    listed_models = await client.get("/api/v1/admin/models", headers=a_headers)
    assert listed_models.status_code == 200, listed_models.text
    assert secret_provider not in listed_models.text

    async with db_session_factory() as db:
        provider = (
            await db.execute(
                select(AiModelProvider).where(AiModelProvider.id == provider_id)
            )
        ).scalar_one()
        assert provider.api_key_encrypted
        assert secret_provider not in provider.api_key_encrypted
        assert secret_provider not in json.dumps(provider.raw_config_json or {})

    audit_resp = await client.get("/api/v1/audit/logs?limit=500", headers=a_headers)
    assert audit_resp.status_code == 200, audit_resp.text
    assert secret_override not in audit_resp.text
    assert secret_provider not in audit_resp.text


async def test_alembic_upgrade_and_downgrade_smoke_on_isolated_database():
    settings = get_settings()
    base_url = make_url(settings.database_url)
    db_name = f"stage1_mig_{uuid4().hex[:12]}"
    migration_url = base_url.set(database=db_name).render_as_string(hide_password=False)
    admin_url = base_url.set(database="postgres").render_as_string(hide_password=False)

    admin_engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    verify_engine = None
    created = False
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'CREATE DATABASE "{db_name}"'))
            created = True

        backend_dir = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        env["DATABASE_URL"] = migration_url

        def run_alembic(*args: str) -> None:
            proc = subprocess.run(
                [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
                cwd=backend_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            assert proc.returncode == 0, proc.stdout + proc.stderr

        run_alembic("upgrade", "head")
        verify_engine = create_async_engine(migration_url)
        async with verify_engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
            assert {
                "tenants",
                "agent_assignments",
                "agent_channel_accounts",
                "web_chat_sessions",
                "web_chat_messages",
            } <= tables
            assert (
                await conn.scalar(text("SELECT id::text FROM tenants WHERE slug = 'default'"))
            ) == "00000000-0000-0000-0000-000000000001"
            assert (
                await conn.scalar(text("SELECT version_num FROM alembic_version"))
            ) == "0009_feishu_multimount"
            mount_cols = await conn.run_sync(
                lambda sync_conn: {
                    c["name"]: c for c in inspect(sync_conn).get_columns("steward_mounts")
                }
            )
            assert {
                "owner_user_id",
                "model_provider_id",
                "model_override_json",
                "entry_modes_json",
                "deleted_at",
            } <= set(mount_cols)
            token_cols = await conn.run_sync(
                lambda sync_conn: {
                    c["name"] for c in inspect(sync_conn).get_columns("agent_tokens")
                }
            )
            assert "token_secret_encrypted" in token_cols
            user_cols = await conn.run_sync(
                lambda sync_conn: {
                    c["name"]: c for c in inspect(sync_conn).get_columns("users")
                }
            )
            assert user_cols["tenant_id"]["nullable"] is False
            trigger = await conn.scalar(
                text(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE tgname = 'audit_append_only' AND NOT tgisinternal"
                )
            )
            assert trigger == "audit_append_only"
        await verify_engine.dispose()
        verify_engine = None

        run_alembic("downgrade", "0007_persona_lifecycle")
        verify_engine = create_async_engine(migration_url)
        async with verify_engine.connect() as conn:
            tables = await conn.run_sync(
                lambda sync_conn: set(inspect(sync_conn).get_table_names())
            )
            assert "tenants" not in tables
            assert "agent_assignments" not in tables
            assert (
                await conn.scalar(text("SELECT version_num FROM alembic_version"))
            ) == "0007_persona_lifecycle"
            mount_cols = await conn.run_sync(
                lambda sync_conn: {
                    c["name"] for c in inspect(sync_conn).get_columns("steward_mounts")
                }
            )
            assert "owner_user_id" not in mount_cols
        await verify_engine.dispose()
        verify_engine = None

        run_alembic("upgrade", "head")
        verify_engine = create_async_engine(migration_url)
        async with verify_engine.connect() as conn:
            assert (
                await conn.scalar(text("SELECT version_num FROM alembic_version"))
            ) == "0009_feishu_multimount"
            assert (
                await conn.scalar(text("SELECT count(*) FROM tenants WHERE slug = 'default'"))
            ) == 1
    finally:
        if verify_engine is not None:
            await verify_engine.dispose()
        if created:
            async with admin_engine.connect() as conn:
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)'))
        await admin_engine.dispose()


async def test_legacy_mount_edit_preserves_entry_and_model_settings(client, db_session_factory):
    token, _ = await _login(client, "admin", DEFAULT_ADMIN_PASSWORD)
    headers = auth_headers(token)
    setup = await _create_group_mount(
        client, db_session_factory, headers, model_override={"model_id": "local-test"}
    )
    mount = setup["mount_data"]
    path = f"/api/v1/stewards/mounts/{mount['id']}"
    fields = ("name", "mount_scope", "runtime_type", "persona_id", "service_agent_token_id")
    legacy = {field: mount[field] for field in fields}
    restricted = await client.put(
        path, headers=headers,
        json={**legacy, "entry_modes_json": ["group"], "model_override_json": {"model_id": "local-test"}},
    )
    assert restricted.status_code == 200
    legacy["name"] = "Renamed"
    edited = await client.put(path, headers=headers, json=legacy)
    assert edited.status_code == 200
    assert edited.json()["entry_modes_json"] == ["group"]
    assert edited.json()["model_override_json"]["model_id"] == "local-test"


@pytest.mark.parametrize("operation", ["insert", "update", "delete", "reassign"])
async def test_flush_requires_matching_tenant(db_session_factory, operation):
    tenant_id, _, _, _ = await _seed_second_tenant(db_session_factory)
    async with db_session_factory() as db:
        if operation == "insert":
            db.add(Department(name="Foreign", tenant_id=tenant_id, sort_order=0))
        else:
            with tenant_scope(tenant_id):
                dept = (await db.scalars(select(Department))).one()
            if operation == "update":
                dept.name = "Changed"
            elif operation == "delete":
                await db.delete(dept)
            else:
                dept.tenant_id = DEFAULT_TENANT_ID
        with pytest.raises(ValueError, match="tenant"):
            await db.flush()
        await db.rollback()
