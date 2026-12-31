"""Independent Agent Harness FastAPI service.

Only talks to Kernel through KernelClient (HTTP). Owns its own conversation store.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.routes.chat import router as chat_router
from app.config import get_harness_settings
from app.kernel_client import KernelClient
from app.store import ChatStore, SqlChatStore

WEB_CHAT_FILE = Path(__file__).resolve().parents[1] / 'web-chat' / 'index.html'


def create_app(*, store: ChatStore | None = None, kernel: KernelClient | None = None) -> FastAPI:
    settings = get_harness_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if getattr(app.state, 'store', None) is None:
            app.state.store = SqlChatStore()
        if getattr(app.state, 'kernel', None) is None:
            app.state.kernel = KernelClient()
        yield

    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    app.state.store = store
    app.state.kernel = kernel

    @app.get('/healthz')
    @app.get(f'{settings.api_v1_prefix}/healthz')
    async def healthz():
        return {'status': 'ok', 'service': 'harness', 'version': settings.app_version}

    @app.get('/chat')
    async def web_chat():
        return FileResponse(WEB_CHAT_FILE, media_type='text/html; charset=utf-8')

    app.include_router(chat_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()
