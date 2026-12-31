"""Standalone FastAPI application for the massage_store business service."""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_business_settings
from .router import router

settings = get_business_settings()
app = FastAPI(title='c-p Business Service · massage_store', version=settings.service_version)
app.add_middleware(
    CORSMiddleware,
    allow_origins=['http://localhost:4300', 'http://127.0.0.1:4300', 'http://localhost:3100'],
    allow_credentials=True, allow_methods=['*'], allow_headers=['*'],
)


@app.get('/healthz')
async def healthz():
    return {'status': 'ok', 'service': 'massage_store', 'version': settings.service_version}


app.include_router(router, prefix='/api/v1/biz/massage_store')
