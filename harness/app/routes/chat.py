"""Chat routes for the independent Agent Harness service."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.dependencies import Caller, get_caller
from app.kernel_client import KernelClientError
from app.llm import answer_question
from app.schemas import AskRequest, AskResponse
from app.store import ChatStore

router = APIRouter(prefix='/chat', tags=['chat'])

_ASSISTANTS = [
    {'id': 'quick', 'name': '快问', 'description': '只读、零记忆、零写权限的知识库快问助手', 'read_only': True},
]


def _store(request: Request) -> ChatStore:
    return request.app.state.store


@router.get('/assistants')
async def list_assistants(caller: Caller = Depends(get_caller)):
    del caller
    return {'assistants': _ASSISTANTS}


@router.get('/sessions')
async def list_sessions(request: Request, caller: Caller = Depends(get_caller)):
    sessions = await _store(request).list_sessions(user_id=caller.user_id)
    return {'sessions': sessions}


@router.get('/sessions/{session_id}/messages')
async def list_messages(session_id: str, request: Request, caller: Caller = Depends(get_caller)):
    messages = await _store(request).list_messages(session_id=session_id, user_id=caller.user_id)
    if messages is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    return {'session_id': session_id, 'messages': messages}


@router.delete('/sessions/{session_id}')
async def delete_session(session_id: str, request: Request, caller: Caller = Depends(get_caller)):
    deleted = await _store(request).delete_session(session_id=session_id, user_id=caller.user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    return {'deleted': True}


@router.post('/ask', response_model=AskResponse)
async def ask(body: AskRequest, request: Request, caller: Caller = Depends(get_caller)):
    store = _store(request)
    session_id = body.session_id
    if session_id:
        existing = await store.get_session(session_id=session_id, user_id=caller.user_id)
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    else:
        session = await store.create_session(
            user_id=caller.user_id, tenant_id=caller.tenant_id, title=body.prompt[:40],
        )
        session_id = session['id']

    await store.add_message(session_id=session_id, role='user', content=body.prompt)
    try:
        result = await answer_question(
            kernel=request.app.state.kernel,
            token=caller.token,
            prompt=body.prompt,
            drawer_id=body.drawer_id,
        )
    except KernelClientError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc

    message = await store.add_message(
        session_id=session_id,
        role='assistant',
        content=result['content'],
        citations=result['citations'],
    )
    return {'session_id': session_id, 'message': message, **result}
