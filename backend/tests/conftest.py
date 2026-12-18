import hashlib
import os

os.environ["SKIP_STARTUP_BOOTSTRAP"] = "1"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.services import storage_service
from app.services.bootstrap_service import bootstrap_initial_data


@pytest.fixture
async def db_session_factory():
    settings = get_settings()
    engine = create_async_engine(settings.database_url, echo=False)
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
    async with session_factory() as db:
        await bootstrap_initial_data(db)

    yield session_factory

    await engine.dispose()


@pytest.fixture
async def client(db_session_factory, monkeypatch):
    # In-memory object store mock for deterministic fast tests (no external MinIO dependency needed in unit tests)
    mem_store: dict[str, bytes] = {}

    async def fake_store_asset_blob(data: bytes, mime_type: str):
        sha256 = hashlib.sha256(data).hexdigest()
        obj_key = f"blobs/{sha256[:2]}/{sha256}"
        mem_store[obj_key] = data
        thumb_key = None
        if mime_type.startswith("image/") and mime_type != "image/svg+xml":
            thumb = storage_service.make_thumbnail_webp(data)
            if thumb:
                thumb_key = f"thumbs/{sha256[:2]}/{sha256}.webp"
                mem_store[thumb_key] = thumb
        return sha256, obj_key, thumb_key

    async def fake_read_object_bytes(object_key: str) -> bytes:
        return mem_store[object_key]

    monkeypatch.setattr("app.services.storage_service.store_asset_blob", fake_store_asset_blob)
    monkeypatch.setattr("app.services.storage_service.read_object_bytes", fake_read_object_bytes)
    monkeypatch.setattr("app.api.routes.assets.store_asset_blob", fake_store_asset_blob)
    monkeypatch.setattr("app.api.routes.assets.read_object_bytes", fake_read_object_bytes)
    monkeypatch.setattr("app.api.routes.mcp.store_asset_blob", fake_store_asset_blob)
    monkeypatch.setattr("app.services.pipeline_service.read_object_bytes", fake_read_object_bytes)

    async def override_get_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()
