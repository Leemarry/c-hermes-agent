"""Independent Agent Harness FastAPI service.

Only talks to Kernel through KernelClient (HTTP). Owns its own conversation store.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import get_harness_settings
from app.kernel_client import KernelClient, KernelClientError
from app.llm import answer_question
from app.store import ChatStore, MemoryChatStore, SqlChatStore


class AskRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    drawer_id: str | None = None


def _bearer(authorization: str) -> str:
    if not authorization.startswith('Bearer '):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail='缺少 Bearer 凭证')
    return token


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
    async def healthz():
        return {'status': 'ok', 'service': 'harness', 'version': settings.app_version}

    web_chat_file = Path(__file__).resolve().parents[1] / 'web-chat' / 'index.html'

    @app.get('/chat')
    async def web_chat():
        return FileResponse(web_chat_file, media_type='text/html; charset=utf-8')

    @app.get(f'{settings.api_v1_prefix}/healthz')
    async def v1_healthz():
        return {'status': 'ok', 'service': 'harness', 'version': settings.app_version}

    @app.get(f'{settings.api_v1_prefix}/chat/assistants')
    async def list_assistants(request: Request, authorization: str = Header(default='')):
        token = _bearer(authorization)
        kernel_client: KernelClient = request.app.state.kernel
        try:
            await kernel_client.me(token)
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        return {'assistants': [
            {'id': 'quick', 'name': '快问', 'description': '只读、零记忆、零写权限的知识库快问助手', 'read_only': True},
        ]}

    @app.get(f'{settings.api_v1_prefix}/chat/sessions')
    async def list_sessions(request: Request, authorization: str = Header(default='')):
        token = _bearer(authorization)
        kernel_client: KernelClient = request.app.state.kernel
        try:
            me = await kernel_client.me(token)
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        sessions = await request.app.state.store.list_sessions(user_id=str(me.get('id')))
        return {'sessions': sessions}

    @app.get(f'{settings.api_v1_prefix}/chat/sessions/{{session_id}}/messages')
    async def list_messages(session_id: str, request: Request, authorization: str = Header(default='')):
        token = _bearer(authorization)
        kernel_client: KernelClient = request.app.state.kernel
        try:
            me = await kernel_client.me(token)
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        messages = await request.app.state.store.list_messages(session_id=session_id, user_id=str(me.get('id')))
        if messages is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
        return {'session_id': session_id, 'messages': messages}

    @app.delete(f'{settings.api_v1_prefix}/chat/sessions/{{session_id}}')
    async def delete_session(session_id: str, request: Request, authorization: str = Header(default='')):
        token = _bearer(authorization)
        kernel_client: KernelClient = request.app.state.kernel
        try:
            me = await kernel_client.me(token)
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        deleted = await request.app.state.store.delete_session(session_id=session_id, user_id=str(me.get('id')))
        if not deleted:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
        return {'deleted': True}

    @app.post(f'{settings.api_v1_prefix}/chat/ask')
    async def ask(body: AskRequest, request: Request, authorization: str = Header(default='')):
        token = _bearer(authorization)
        kernel_client: KernelClient = request.app.state.kernel
        try:
            me = await kernel_client.me(token)
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        store: ChatStore = request.app.state.store
        user_id = str(me.get('id'))
        tenant_id = str(me.get('tenant_id') or me.get('tenant') or '')
        session_id = body.session_id
        if session_id:
            existing = await store.get_session(session_id=session_id, user_id=user_id)
            if existing is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
        else:
            session = await store.create_session(user_id=user_id, tenant_id=tenant_id, title=body.prompt[:40])
            session_id = session['id']
        await store.add_message(session_id=session_id, role='user', content=body.prompt)
        try:
            result: dict[str, Any] = await answer_question(
                kernel=kernel_client, token=token, prompt=body.prompt, drawer_id=body.drawer_id,
            )
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
        message = await store.add_message(
            session_id=session_id, role='assistant', content=result['content'], citations=result['citations'],
        )
        return {'session_id': session_id, 'message': message, **result}

    return app


app = create_app()
