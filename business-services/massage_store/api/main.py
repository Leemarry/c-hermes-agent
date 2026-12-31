"""Standalone FastAPI application for the massage_store business service."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_business_settings
from .router import router

logger = logging.getLogger(__name__)
settings = get_business_settings()


async def _register_with_kernel() -> None:
    manifest_path = Path(__file__).resolve().parents[1] / 'module.yaml'
    if not manifest_path.is_file() or not settings.kernel_base_url or not settings.internal_service_token:
        return
    try:
        payload = yaml.safe_load(manifest_path.read_text(encoding='utf-8')) or {}
        if not isinstance(payload, dict) or not payload.get('id'):
            return
        if settings.public_api_base_url:
            payload['api_base_url'] = settings.public_api_base_url
        if settings.public_web_entry_url:
            payload['web_entry_url'] = settings.public_web_entry_url
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.post(
                settings.kernel_base_url.rstrip('/') + '/api/v1/biz-registry/services',
                headers={'X-Service-Token': settings.internal_service_token},
                json=payload,
            )
            if resp.status_code >= 300:
                logger.warning('Kernel service registration returned %s: %s', resp.status_code, resp.text[:200])
    except Exception as exc:
        logger.warning('Kernel service registration skipped: %s', type(exc).__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await _register_with_kernel()
    yield


app = FastAPI(title='c-p Business Service · massage_store', version=settings.service_version, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=['http://localhost:4300', 'http://127.0.0.1:4300', 'http://localhost:3100'],
    allow_credentials=True, allow_methods=['*'], allow_headers=['*'],
)


@app.get('/healthz')
async def healthz():
    return {'status': 'ok', 'service': 'massage_store', 'version': settings.service_version}


app.include_router(router, prefix='/api/v1/biz/massage_store')
