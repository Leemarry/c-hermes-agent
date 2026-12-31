"""Harness-owned database session factory (never connects to Kernel database)."""
from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_harness_settings

_settings = get_harness_settings()
engine = create_async_engine(_settings.harness_database_url, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False, autoflush=False)
