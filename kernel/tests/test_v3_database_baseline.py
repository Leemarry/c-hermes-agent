import pytest
from alembic import command
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.core.tenant import DEFAULT_TENANT_ID
from app.db.base import Base


def test_single_initial_revision(alembic_config):
    scripts = ScriptDirectory.from_config(alembic_config)
    assert [rev.revision for rev in scripts.walk_revisions()] == [
        '20270115_p3_desktop_devices', '20270114_p2_artifacts_mcp', '20270113_p1_quota_skill_spec', '20270112_retrieval_hnsw_outline', '20270111_chat_context_compact', '20270110_p4_harness_reg', '20270109_p3_fork_events', '20270108_collab_flow_tpl', '20270107_collab_task_exec', '20270106_collab_step_skill', '20270105_agent_token_kind', '20270104_drop_oauth_sessions', '20270103_collab_task_canvas_pos', '20270102_collab_task_assignees', '20270101_collab_tasks_chat', '20261231_chat_session_archive', '20261231_registered_services', '20261231_user_model_profiles', '20261230_unified_chat', '20261230_perm_reqs', 'v3_initial',
    ]


async def test_v3_structure_and_append_only(db_session_factory):
    def check(connection):
        schema = inspect(connection)
        assert set(schema.get_table_names()) == set(Base.metadata.tables) | {'alembic_version'}
        for name, table in Base.metadata.tables.items():
            columns = {col['name']: col for col in schema.get_columns(name)}
            assert set(columns) == set(table.columns.keys()), name
            assert {col for col, info in columns.items() if not info['nullable']} == {
                col.name for col in table.columns if not col.nullable
            }, name
            indexes = {idx['name']: idx for idx in schema.get_indexes(name)}
            for index in table.indexes:
                assert index.name in indexes, (name, index.name)
                assert bool(index.unique) == indexes[index.name]['unique'], (name, index.name)
                if index.dialect_options['postgresql'].get('where') is not None:
                    assert indexes[index.name]['dialect_options'].get('postgresql_where'), (name, index.name)
            foreign_keys = {
                (tuple(fk['constrained_columns']), fk['referred_table'], tuple(fk['referred_columns']),
                 fk['options'].get('ondelete'))
                for fk in schema.get_foreign_keys(name)
            }
            assert foreign_keys == {
                (tuple(fk.column_keys), fk.referred_table.name, tuple(el.column.name for el in fk.elements),
                 fk.ondelete)
                for fk in table.foreign_key_constraints
            }, name
        extensions = set(connection.scalars(text('SELECT extname FROM pg_extension')))
        assert {'vector', 'pg_trgm'} <= extensions
        assert connection.scalar(text("SELECT id FROM tenants WHERE slug='default'")) == DEFAULT_TENANT_ID
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '20270115_p3_desktop_devices'
        assert connection.scalar(text('SELECT count(*) FROM users')) > 0
        for sql in ("UPDATE audit_logs SET result='x'", 'DELETE FROM audit_logs', 'TRUNCATE audit_logs'):
            with pytest.raises(DBAPIError, match='append-only'), connection.begin_nested():
                connection.execute(text(sql))
        for index in (
            'ix_document_chunks_content_trgm', 'ix_access_requests_status_created',
            'ix_asset_nodes_drawer_deleted_updated', 'ix_event_deliveries_user_read_created',
        ):
            assert connection.scalar(text('SELECT to_regclass(:name)'), {'name': index}) == index

    async with db_session_factory() as db:
        await (await db.connection()).run_sync(check)


async def test_v3_downgrade_preserves_baseline(db_session_factory, alembic_config):
    def reject(connection):
        alembic_config.attributes['connection'] = connection
        with pytest.raises(RuntimeError, match='cannot be downgraded'), connection.begin_nested():
            command.downgrade(alembic_config, 'base')
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '20270115_p3_desktop_devices'

    async with db_session_factory() as db:
        await (await db.connection()).run_sync(reject)


@pytest.mark.parametrize('old_revision', [None, 'v2_retired'])
async def test_v3_refuses_existing_schema_without_changes(db_session_factory, alembic_config, old_revision):
    def reject(connection):
        connection.execute(text('DELETE FROM alembic_version'))
        if old_revision:
            connection.execute(text('INSERT INTO alembic_version VALUES (:rev)'), {'rev': old_revision})
        alembic_config.attributes['connection'] = connection
        error = pytest.raises(CommandError, match='v2_retired') if old_revision else pytest.raises(
            DBAPIError, match='empty public schema'
        )
        with error, connection.begin_nested():
            command.upgrade(alembic_config, 'head')
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == old_revision
        assert connection.scalar(text('SELECT count(*) FROM users')) > 0

    async with db_session_factory() as db:
        await (await db.connection()).run_sync(reject)
