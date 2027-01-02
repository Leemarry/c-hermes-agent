import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.api.routes import (
    agents,
    agents_hub,
    assets,
    audit,
    auth,
    biz_registry,
    channel_runtime,
    chat,
    collab,
    desktop_bridge,
    identity,
    drawers,
    external_mcp,
    governance,
    harness_registry,
    insights,
    internal_biz,
    internal_harness,
    mcp,
    models_admin,
    notifications,
    org,
    relays,
    search,
    skill_library,
    space_chat,
    stewards,
    system,
    wiki,
    workstation,
)
from app.core.config import get_settings
from app.core.redaction import redact_secrets
from app.db.session import AsyncSessionLocal
from app.services.bootstrap_service import bootstrap_initial_data
from app.services.storage_service import ensure_bucket

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.validate_production_security()
    if os.getenv('SKIP_STARTUP_BOOTSTRAP') != '1':
        await ensure_bucket()
        async with AsyncSessionLocal() as db:
            await bootstrap_initial_data(db, seed_demo_users=settings.bootstrap_seed_demo_users)
    yield


app = FastAPI(title=settings.app_name, version=settings.app_version, lifespan=lifespan)


@app.exception_handler(RequestValidationError)
async def _redacted_validation_exception_handler(_: Request, exc: RequestValidationError):
    """Never echo api_key/password/token values inside FastAPI 422 validation error payloads."""
    sanitized = []
    for err in exc.errors():
        item = dict(err)
        if 'input' in item:
            item['input'] = redact_secrets(item['input'])
        sanitized.append(item)
    return JSONResponse(status_code=422, content={'detail': jsonable_encoder(sanitized)})
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'],
    allow_headers=[
        'Authorization',
        'Content-Type',
        'Accept',
        'X-Model-Source',
        'Last-Event-ID',
        'Idempotency-Key',
    ],
)


@app.get('/healthz', tags=['System'])
async def healthz():
    return {'status': 'ok', 'version': settings.app_version}


api_prefix = settings.api_v1_prefix
app.add_api_route(f'{api_prefix}/healthz', healthz, methods=['GET'], tags=['System'])
app.include_router(auth.router, prefix=api_prefix)
app.include_router(system.router, prefix=api_prefix)
app.include_router(org.router, prefix=api_prefix)
app.include_router(drawers.router, prefix=api_prefix)
app.include_router(assets.router, prefix=api_prefix)
app.include_router(wiki.router, prefix=api_prefix)
app.include_router(search.router, prefix=api_prefix)
app.include_router(governance.router, prefix=api_prefix)
app.include_router(notifications.router, prefix=api_prefix)
app.include_router(agents.router, prefix=api_prefix)
app.include_router(agents_hub.router, prefix=api_prefix)
app.include_router(models_admin.router, prefix=api_prefix)
app.include_router(audit.router, prefix=api_prefix)
app.include_router(stewards.router, prefix=api_prefix)
app.include_router(channel_runtime.router, prefix=api_prefix)
app.include_router(chat.router, prefix=api_prefix)
app.include_router(identity.router, prefix=api_prefix)
app.include_router(mcp.router, prefix=api_prefix)
app.include_router(external_mcp.router, prefix=api_prefix)
app.include_router(desktop_bridge.router, prefix=api_prefix)
app.include_router(skill_library.router, prefix=api_prefix)
app.include_router(insights.router, prefix=api_prefix)
app.include_router(relays.router, prefix=api_prefix)
app.include_router(workstation.router, prefix=api_prefix)
app.include_router(biz_registry.router, prefix=api_prefix)
app.include_router(harness_registry.router, prefix=api_prefix)
app.include_router(collab.router, prefix=api_prefix)
app.include_router(collab.global_router, prefix=api_prefix)
app.include_router(space_chat.router, prefix=api_prefix)
app.include_router(internal_harness.router, prefix=api_prefix)
app.include_router(internal_biz.router, prefix=api_prefix)

# Business services are independent processes registered via module.yaml (app.biz_registry),
# never imported or mounted in-process by Kernel.
