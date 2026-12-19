import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from pydantic import ValidationError
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.db.base import Base
from app.schemas import DelegationUpdateBatch
from app.schemas.steward import (
    AgentPersonaCreate,
    AgentPersonaOut,
    AgentPersonaUpdate,
    ChannelBindingWrite,
    DrawerRecentDigestIn,
    ExternalIdentityLinkCreate,
    PersonalPersonaCreate,
    PersonalPersonaUpdate,
    StewardMountWrite,
    StewardResolveContextIn,
)
from test_phase1_invariants import auth_headers, login_user


def test_contract_defaults_and_invalid_combinations():
    group = dict(platform="feishu_group", external_chat_id="chat", display_name="群")
    binding = ChannelBindingWrite(**group)
    assert not binding.enabled and not binding.allow_ingest_files and binding.max_agent_hops == 2
    assert DrawerRecentDigestIn().since_hours == 24
    mount = dict(
        name="PM",
        runtime_type="hermes",
        mount_scope="org_group",
        persona_id=uuid4(),
        service_agent_token_id=uuid4(),
    )
    assert StewardMountWrite(**mount).status == "disabled"
    for invalid in [
        {"platform": "feishu_dm"},
        {"max_agent_hops": 0},
        {"max_agent_hops": 9},
        {"external_identity_link_id": uuid4()},
        {"realtime_broadcast_enabled": True},
        {"enabled": True},
        {"enabled": "true"},
        {"bound_drawer_ids_json": [str(mount["persona_id"])] * 2},
    ]:
        with pytest.raises(ValidationError):
            ChannelBindingWrite(**(group | invalid))
    for model, body in [
        (AgentPersonaCreate, dict(owner_scope="user_personal", name="PM")),
        (StewardMountWrite, mount | {"mount_scope": "user_personal_hosted"}),
        (StewardMountWrite, mount | {"allowed_scopes_json": ["file:delete"]}),
        (
            ExternalIdentityLinkCreate,
            dict(user_id=uuid4(), platform="email", external_user_id="a", verified_at=None),
        ),
        (
            StewardResolveContextIn,
            dict(
                platform="email",
                external_chat_id="a",
                target_mount_id=uuid4(),
                sender_external_id=" ",
            ),
        ),
        (DelegationUpdateBatch, {"grants": []}),
        (DelegationUpdateBatch, {"confirmed_in_web": "true", "grants": []}),
        (DrawerRecentDigestIn, {"since_hours": -1}),
    ]:
        with pytest.raises(ValidationError):
            model.model_validate(body)

    update = AgentPersonaUpdate(name=" 角色A ", status="disabled")
    assert update.name == "角色A" and update.status == "disabled"
    personal = PersonalPersonaCreate(name="我的角色", role_preset="custom")
    assert personal.name == "我的角色" and personal.role_preset == "custom"
    assert PersonalPersonaUpdate(name="我的角色", status="active").status == "active"
    for model, body in [
        (AgentPersonaUpdate, {"name": "缺状态"}),
        (AgentPersonaUpdate, {"name": "非法状态", "status": "deleted"}),
        (AgentPersonaUpdate, {"name": "伪造属主", "status": "active", "owner_user_id": str(uuid4())}),
        (AgentPersonaUpdate, {"name": "伪造范围", "status": "active", "owner_scope": "org_shared"}),
        (AgentPersonaUpdate, {"name": "伪造ID", "status": "active", "id": str(uuid4())}),
        (PersonalPersonaCreate, {"name": "伪造属主", "owner_user_id": str(uuid4())}),
        (PersonalPersonaCreate, {"name": "写入状态", "status": "disabled"}),
        (PersonalPersonaUpdate, {"name": "缺状态"}),
        (PersonalPersonaUpdate, {"name": "非法", "status": "active", "owner_scope": "user_personal"}),
    ]:
        with pytest.raises(ValidationError):
            model.model_validate(body)
    out = AgentPersonaOut.model_validate(
        {"id": str(uuid4()), "name": "默认活跃", "owner_scope": "org_shared"}
    )
    assert out.status == "active"
    disabled_out = AgentPersonaOut.model_validate(
        {"id": str(uuid4()), "name": "停用", "owner_scope": "org_shared", "status": "disabled"}
    )
    assert disabled_out.status == "disabled"
    with pytest.raises(ValidationError):
        AgentPersonaOut.model_validate(
            {"id": str(uuid4()), "name": "坏状态", "owner_scope": "org_shared", "status": "x"}
        )


async def test_steward_migration_round_trip_and_append_only(db_session_factory):
    # Exercise actual migration DDL in a transaction-local schema, independent of create_all.
    def check(conn):
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).parents[1] / "alembic"))
        scripts = ScriptDirectory.from_config(cfg)
        revision = scripts.get_revision("0009_feishu_multimount")
        steps = list(reversed(list(scripts.walk_revisions(head=revision.revision))))
        conn.execute(text("CREATE SCHEMA test_steward_ddl"))
        conn.execute(text("SET LOCAL search_path TO test_steward_ddl, public"))
        tables = {
            "agent_personas",
            "steward_mounts",
            "external_identity_links",
            "channel_bindings",
            "channel_delivery_logs",
            "external_identity_auth_sessions",
            "agent_assignments",
            "agent_channel_accounts",
            "web_chat_sessions",
            "web_chat_messages",
        }

        def persona_columns():
            return {
                c["name"]: c
                for c in inspect(conn).get_columns("agent_personas", schema="test_steward_ddl")
            }

        def persona_constraints():
            return {
                c["name"]
                for c in inspect(conn).get_check_constraints(
                    "agent_personas", schema="test_steward_ddl"
                )
            }

        with Operations.context(MigrationContext.configure(conn)):
            by_revision = {step.revision: step for step in steps}
            for step in steps:
                step.module.upgrade()
                if step.revision == "0007_persona_lifecycle":
                    break
            conn.execute(
                text("""INSERT INTO users (id,username,email,password_hash,display_name,created_at)
                VALUES (gen_random_uuid(),'test','test@example.org','-','test',now())""")
            )
            conn.execute(
                text("""INSERT INTO agent_tokens (id,user_id,name,token_hash,created_at)
                SELECT gen_random_uuid(),id,'test','test',now() FROM users""")
            )
            conn.execute(
                text("""INSERT INTO agent_personas (id,name,owner_scope)
                VALUES (gen_random_uuid(),'test','org_shared')""")
            )
            conn.execute(
                text("""INSERT INTO steward_mounts
                (id,name,mount_scope,runtime_type,persona_id,service_agent_token_id)
                SELECT gen_random_uuid(),'test','org_group','hermes',p.id,t.id
                FROM agent_personas p, agent_tokens t""")
            )
            by_revision["0008_multitenant_agents"].module.upgrade()
            by_revision["0009_feishu_multimount"].module.upgrade()
            for table in tables | {"tenants"}:
                cols = inspect(conn).get_columns(table, schema="test_steward_ddl")
                assert {c["name"] for c in cols} == set(Base.metadata.tables[table].columns.keys())
            assert conn.scalar(text("SELECT id::text FROM tenants WHERE slug='default'")) == (
                "00000000-0000-0000-0000-000000000001"
            )
            cols = persona_columns()
            assert cols["status"]["nullable"] is False
            assert cols["deleted_at"]["nullable"] is True
            assert "ck_persona_status" in persona_constraints()
            for sql in [
                "DELETE FROM audit_logs",
                "UPDATE audit_logs SET result='x'",
                "TRUNCATE audit_logs",
            ]:
                with pytest.raises(DBAPIError, match="append-only"), conn.begin_nested():
                    conn.execute(text(sql))
            assert conn.execute(
                text("SELECT status, deleted_at FROM agent_personas")
            ).one() == ("active", None)
            assert conn.scalar(
                text("SELECT tenant_id::text FROM steward_mounts")
            ) == "00000000-0000-0000-0000-000000000001"
            assert conn.scalar(text("SELECT count(*) FROM agent_assignments")) == 1
            by_revision["0009_feishu_multimount"].module.downgrade()
            by_revision["0008_multitenant_agents"].module.downgrade()
            assert "tenants" not in inspect(conn).get_table_names(schema="test_steward_ddl")
            assert "agent_assignments" not in inspect(conn).get_table_names(schema="test_steward_ddl")
            assert "status" in persona_columns()
            by_revision["0007_persona_lifecycle"].module.downgrade()
            cols = persona_columns()
            assert "status" not in cols and "deleted_at" not in cols
            assert "ck_persona_status" not in persona_constraints()
            by_revision["0007_persona_lifecycle"].module.upgrade()
            assert conn.scalar(text("SELECT status FROM agent_personas")) == "active"
            by_revision["0008_multitenant_agents"].module.upgrade()
            by_revision["0009_feishu_multimount"].module.upgrade()
            assert conn.scalar(text("SELECT count(*) FROM agent_assignments")) == 1
            for rev in (
                "0009_feishu_multimount",
                "0008_multitenant_agents",
                "0007_persona_lifecycle",
                "0006_channel_runtime",
                "0005_steward_mounts",
            ):
                by_revision[rev].module.downgrade()
            assert not tables.intersection(inspect(conn).get_table_names(schema="test_steward_ddl"))
            assert conn.scalar(text("SELECT is_active FROM agent_tokens")) is False
            for rev in (
                "0005_steward_mounts",
                "0006_channel_runtime",
                "0007_persona_lifecycle",
                "0008_multitenant_agents",
                "0009_feishu_multimount",
            ):
                by_revision[rev].module.upgrade()
            for step in reversed(steps):
                step.module.downgrade()
            assert inspect(conn).get_table_names(schema="test_steward_ddl") == []
            for step in steps:
                step.module.upgrade()

    async with db_session_factory() as db:
        await (await db.connection()).run_sync(check)


async def test_competing_quota_carves_do_not_oversell(client):
    token, _ = await login_user(client, "zhangsan", "User@123456")
    headers = auth_headers(token)
    results = await asyncio.gather(
        *(
            client.post(
                "/api/v1/drawers",
                headers=headers,
                json={"name": name, "drawer_type": "collab", "carve_quota_mb": 6144},
            )
            for name in ("A", "B")
        )
    )
    assert sorted(r.status_code for r in results) == [201, 400]
    me = (await client.get("/api/v1/auth/me", headers=headers)).json()
    assert me["master_quota"]["allocated_to_children_bytes"] == 6 * 1024**3
