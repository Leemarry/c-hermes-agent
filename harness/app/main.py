"""Independent Agent Harness FastAPI service.

Only talks to Kernel through KernelClient (HTTP). Owns its own conversation store,
run store, event log and LangGraph checkpoints inside the Harness database only.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.checkpointer import PostgresCheckpointerLifecycle
from app.config import HarnessSettings, get_harness_settings
from app.kernel_client import KernelClient
from app.routes.byo import router as byo_router
from app.routes.chat import router as chat_router
from app.routes.desktop_bridge import router as desktop_bridge_router
from app.routes.internal_runtime import router as internal_runtime_router
from app.routes.runs import router as runs_router
from app.routes.skill_workshop import router as skill_workshop_router
from app.run_store import RunStore, SqlRunStore
from app.store import ChatStore, SqlChatStore

logger = logging.getLogger(__name__)

WEB_CHAT_FILE = Path(__file__).resolve().parents[1] / 'web-chat' / 'index.html'


def create_app(
    *,
    store: ChatStore | None = None,
    kernel: KernelClient | None = None,
    run_store: RunStore | None = None,
    checkpointer: object | None = None,
    run_manager: object | None = None,
    settings: HarnessSettings | None = None,
) -> FastAPI:
    settings = settings or get_harness_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.validate_production_security()
        if getattr(app.state, 'store', None) is None:
            app.state.store = SqlChatStore()
        if getattr(app.state, 'kernel', None) is None:
            app.state.kernel = KernelClient()
        if getattr(app.state, 'run_store', None) is None:
            app.state.run_store = SqlRunStore()

        lifecycle: PostgresCheckpointerLifecycle | None = None
        if getattr(app.state, 'run_manager', None) is None:
            if getattr(app.state, 'checkpointer', None) is None:
                if settings.harness_database_url:
                    try:
                        lifecycle = PostgresCheckpointerLifecycle.from_settings(settings)
                        app.state.checkpointer = await lifecycle.open()
                        app.state.checkpointer_lifecycle = lifecycle
                    except Exception as exc:
                        if not settings.harness_allow_inmemory_checkpointer:
                            raise RuntimeError(
                                f'LangGraph Postgres checkpointer 启动失败 ({type(exc).__name__}); '
                                '已禁止静默回退内存（Windows 需 SelectorEventLoop）。'
                                '如确需本地无库调试，请显式设置 HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1'
                            ) from exc
                        logger.warning(
                            'LangGraph Postgres checkpointer unavailable (%s); falling back to in-memory (explicitly allowed)',
                            type(exc).__name__,
                        )
                        lifecycle = None
                        app.state.checkpointer = None
                if getattr(app.state, 'checkpointer', None) is None:
                    if settings.harness_allow_inmemory_checkpointer:
                        from langgraph.checkpoint.memory import InMemorySaver

                        app.state.checkpointer = InMemorySaver()
                    else:
                        raise RuntimeError(
                            'LangGraph checkpointer 未配置：请设置 HARNESS_DATABASE_URL，'
                            '或仅在本地调试时显式设置 HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1'
                        )
            if getattr(app.state, 'checkpointer', None) is not None:
                try:
                    from app.run_manager import RunManager

                    app.state.run_manager = RunManager(
                        store=app.state.run_store,
                        kernel=app.state.kernel,
                        checkpointer=app.state.checkpointer,
                        settings=settings,
                    )
                except Exception as exc:  # pragma: no cover - optional dependency failure
                    logger.warning('Run manager unavailable (%s)', type(exc).__name__)
        if lifecycle is not None and getattr(app.state, 'run_manager', None) is not None:
            # Runs stuck in 'running' from a previous process can never finish; fail them closed
            # so status/SSE converge. 'awaiting_approval' runs stay resumable via PostgreSQL checkpoints.
            try:
                await app.state.run_manager.recover_orphaned_runs()
            except Exception as exc:
                logger.warning('orphaned collab run recovery skipped (%s)', type(exc).__name__)
        try:
            yield
        finally:
            manager = getattr(app.state, 'run_manager', None)
            if manager is not None:
                await manager.shutdown()
            if lifecycle is not None:
                await lifecycle.close()
            app.state.checkpointer_lifecycle = None

    app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)
    app.state.store = store
    app.state.kernel = kernel
    app.state.run_store = run_store
    app.state.checkpointer = checkpointer
    app.state.run_manager = run_manager
    app.state.checkpointer_lifecycle = None

    if run_manager is None and checkpointer is not None and kernel is not None:
        from app.run_manager import RunManager

        app.state.run_manager = RunManager(
            store=run_store or SqlRunStore(),
            kernel=kernel,
            checkpointer=checkpointer,
            settings=settings,
        )

    @app.get('/healthz')
    @app.get(f'{settings.api_v1_prefix}/healthz')
    async def healthz():
        checkpointer = getattr(app.state, 'checkpointer', None)
        if checkpointer is None:
            backend = 'none'
        elif type(checkpointer).__name__ == 'InMemorySaver':
            backend = 'memory'
        elif 'Postgres' in type(checkpointer).__name__:
            backend = 'postgres'
        else:
            backend = type(checkpointer).__name__.lower()
        return {
            'status': 'ok',
            'service': 'harness',
            'version': settings.app_version,
            # Visible so a silently degraded in-memory checkpointer is never mistaken for the
            # PostgreSQL-backed (restart-resumable) one.
            'checkpointer': backend,
            'collab_runs': getattr(app.state, 'run_manager', None) is not None,
        }

    @app.get('/chat')
    async def web_chat():
        return FileResponse(WEB_CHAT_FILE, media_type='text/html; charset=utf-8')

    app.include_router(chat_router, prefix=settings.api_v1_prefix)
    app.include_router(byo_router, prefix=settings.api_v1_prefix)
    app.include_router(skill_workshop_router, prefix=settings.api_v1_prefix)
    app.include_router(internal_runtime_router)
    app.include_router(runs_router)
    app.include_router(desktop_bridge_router)
    return app


app = create_app()
