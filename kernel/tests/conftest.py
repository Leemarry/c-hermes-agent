import hashlib
import os
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_SHARED_LIBS = Path(__file__).resolve().parents[2] / 'shared-libs'
if _SHARED_LIBS.is_dir() and str(_SHARED_LIBS) not in sys.path:
    sys.path.insert(0, str(_SHARED_LIBS))

os.environ['SKIP_STARTUP_BOOTSTRAP'] = '1'
os.environ.setdefault('BOOTSTRAP_DEMO_SUBADMIN_PASSWORD', 'SubAdmin@123')
os.environ.setdefault('BOOTSTRAP_DEMO_USER_PASSWORD', 'User@123456')

from app.core.config import get_settings  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services import storage_service  # noqa: E402
from app.services.bootstrap_service import bootstrap_initial_data  # noqa: E402


@pytest.fixture
def alembic_config():
    config = Config()
    config.set_main_option('script_location', str(Path(__file__).resolve().parents[1] / 'alembic'))
    return config


@pytest.fixture
async def db_session_factory(alembic_config):
    settings = get_settings()
    database_url = make_url(settings.database_url)
    database_name = database_url.database or ''
    normalized_database_name = database_name.lower()
    if not (
        normalized_database_name.endswith('_test') or normalized_database_name.endswith('-test')
    ):
        raise RuntimeError(
            '集成测试会重建数据库表，DATABASE_URL 必须指向名称以 _test 或 -test 结尾的专用数据库。'
        )
    engine = create_async_engine(settings.database_url, echo=False)

    def migrate(connection):
        alembic_config.attributes['connection'] = connection
        command.upgrade(alembic_config, 'head')

    try:
        async with engine.begin() as conn:
            await conn.execute(text('DROP SCHEMA public CASCADE'))
            await conn.execute(text('CREATE SCHEMA public'))
            await conn.run_sync(migrate)
        session_factory = async_sessionmaker(
            bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False
        )
        async with session_factory() as db:
            await bootstrap_initial_data(db, seed_demo_users=True)
        yield session_factory
    finally:
        await engine.dispose()


@pytest.fixture
def asset_storage(monkeypatch):
    if os.environ.get('TEST_REAL_MINIO') == '1':
        settings = get_settings()
        if not settings.minio_bucket.endswith('-test') or not settings.minio_endpoint.startswith(
            '127.0.0.1:'
        ):
            raise RuntimeError('真实对象测试仅允许使用本机独立的 -test 桶')
        return
    mem_store: dict[str, bytes] = {}

    async def fake_store_asset_blob(data: bytes, mime_type: str):
        sha256 = hashlib.sha256(data).hexdigest()
        obj_key = f'blobs/{sha256[:2]}/{sha256}'
        mem_store[obj_key] = data
        thumb_key = None
        if mime_type.startswith('image/') and mime_type != 'image/svg+xml':
            thumb = storage_service.make_thumbnail_webp(data)
            if thumb:
                thumb_key = f'thumbs/{sha256[:2]}/{sha256}.webp'
                mem_store[thumb_key] = thumb
        return (sha256, obj_key, thumb_key)

    async def fake_read_object_bytes(object_key: str) -> bytes:
        return mem_store[object_key]

    monkeypatch.setattr('app.services.storage_service.store_asset_blob', fake_store_asset_blob)
    monkeypatch.setattr('app.services.storage_service.read_object_bytes', fake_read_object_bytes)
    monkeypatch.setattr('app.api.routes.assets.store_asset_blob', fake_store_asset_blob)
    monkeypatch.setattr('app.api.routes.assets.read_object_bytes', fake_read_object_bytes)
    monkeypatch.setattr('app.api.routes.mcp.store_asset_blob', fake_store_asset_blob)
    monkeypatch.setattr('app.api.routes.mcp.read_object_bytes', fake_read_object_bytes)
    monkeypatch.setattr('app.services.pipeline_service.read_object_bytes', fake_read_object_bytes)


@pytest.fixture
async def client(asset_storage, db_session_factory):
    async def override_get_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url='http://test') as ac:
        yield ac
    app.dependency_overrides.clear()
