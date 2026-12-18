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
    ChannelBindingWrite,
    DrawerRecentDigestIn,
    ExternalIdentityLinkCreate,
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


async def test_steward_migration_round_trip_and_append_only(db_session_factory):
    # Exercise actual migration DDL in a transaction-local schema, independent of create_all.
    def check(conn):
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).parents[1] / "alembic"))
        scripts = ScriptDirectory.from_config(cfg)
        revision = scripts.get_revision("0005_steward_mounts")
        conn.execute(text("CREATE SCHEMA test_steward_ddl"))
        conn.execute(text("SET LOCAL search_path TO test_steward_ddl, public"))
        tables = {"agent_personas", "steward_mounts", "external_identity_links", "channel_bindings"}
        with Operations.context(MigrationContext.configure(conn)):
            for step in reversed(list(scripts.walk_revisions(head=revision.revision))):
                step.module.upgrade()
            for table in tables:
                cols = inspect(conn).get_columns(table, schema="test_steward_ddl")
                assert {c["name"] for c in cols} == set(Base.metadata.tables[table].columns.keys())
            for sql in [
                "DELETE FROM audit_logs",
                "UPDATE audit_logs SET result='x'",
                "TRUNCATE audit_logs",
            ]:
                with pytest.raises(DBAPIError, match="append-only"), conn.begin_nested():
                    conn.execute(text(sql))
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
            revision.module.downgrade()
            assert not tables.intersection(inspect(conn).get_table_names(schema="test_steward_ddl"))
            assert conn.scalar(text("SELECT is_active FROM agent_tokens")) is False
            revision.module.upgrade()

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
