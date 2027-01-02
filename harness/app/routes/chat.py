"""Chat routes for the thin Agent Harness service (Fast Lane + Hermes My Assistant + 200-turn compaction)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from adapters.hermes import HermesAgentAdapter
from app.compaction import (
    AUTO_COMPACT_RATIO,
    HOT_WINDOW_KEEP_MESSAGES,
    compute_context_usage,
    merge_into_state_card,
    render_state_card_prompt,
    search_session_history,
    validate_and_prune_state_card,
)
from app.dependencies import Caller, get_caller
from app.kernel_client import KernelClientError
from app.llm import answer_question
from app.schemas import AskRequest, AskResponse, CompactRequest
from app.store import ChatStore

router = APIRouter(prefix='/chat', tags=['chat'])

_ASSISTANTS = [
    {'id': 'quick', 'name': '快问', 'description': '只读、零个人记忆、零写权限的高并发快车道知识库助手', 'read_only': True, 'lane': 'fast_lane'},
    {'id': 'assistant', 'name': '我的助手', 'description': '三端合一（网页/飞书/微信）满血开源 Hermes 执行通道', 'read_only': False, 'lane': 'hermes'},
]


def _store(request: Request) -> ChatStore:
    return request.app.state.store


def _uncompacted_slice(all_messages: list[dict], marker_id: str | None) -> list[dict]:
    if not marker_id:
        return list(all_messages)
    idx = next((i for i, m in enumerate(all_messages) if str(m.get('id')) == str(marker_id)), None)
    return list(all_messages[idx + 1:]) if idx is not None else list(all_messages)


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


@router.get('/sessions/{session_id}/history-search')
async def search_history(
    session_id: str,
    request: Request,
    q: str = Query(..., min_length=1, max_length=200),
    turn_start: int | None = Query(default=None, ge=1),
    turn_end: int | None = Query(default=None, ge=1),
    limit: int = Query(default=6, ge=1, le=20),
    caller: Caller = Depends(get_caller),
):
    store = _store(request)
    if await store.get_session(session_id=session_id, user_id=caller.user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    tr = (turn_start, turn_end) if (turn_start is not None and turn_end is not None and turn_end >= turn_start) else None
    hits = await search_session_history(
        store, session_id=session_id, user_id=caller.user_id, query=q, turn_range=tr, limit=limit
    )
    return {'session_id': session_id, 'query': q, 'total': len(hits), 'matches': hits}


@router.post('/sessions/{session_id}/compact')
async def compact_session(
    session_id: str,
    request: Request,
    body: CompactRequest = CompactRequest(),
    caller: Caller = Depends(get_caller),
):
    store = _store(request)
    session = await store.get_session(session_id=session_id, user_id=caller.user_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    all_messages = await store.list_messages(session_id=session_id, user_id=caller.user_id) or []
    uncompacted = _uncompacted_slice(all_messages, session.get('compacted_through_message_id'))
    keep = min(4, max(2, len(uncompacted) // 3)) if len(uncompacted) >= 3 else len(uncompacted)
    if len(uncompacted) <= keep:
        usage = compute_context_usage(state_card=session.get('state_card'), recent_messages=uncompacted)
        return {'compacted': False, 'compacted_messages': 0, 'state_card': session.get('state_card'), 'context_usage': usage}

    to_compact = uncompacted[:-keep]
    kept_recent = uncompacted[-keep:]
    merged = merge_into_state_card(session.get('state_card'), messages_to_compact=to_compact, focus=body.focus)
    validated_card, gate_stats = await validate_and_prune_state_card(
        request.app.state.kernel, token=caller.token, state_card=merged
    )
    usage = compute_context_usage(state_card=validated_card, recent_messages=kept_recent)
    updater = getattr(store, 'update_session_compaction', None)
    if updater is not None:
        await updater(
            session_id=session_id,
            user_id=caller.user_id,
            state_card_json=validated_card,
            compacted_through_message_id=validated_card.get('compacted_through_message_id'),
            compacted_turns_count=int(validated_card.get('compacted_turns_count') or 0),
            context_tokens_estimate=usage['used_tokens'],
        )
    return {
        'compacted': True,
        'compacted_messages': len(to_compact),
        'gate_stats': gate_stats,
        'state_card': validated_card,
        'context_usage': usage,
    }


@router.delete('/sessions/{session_id}')
async def delete_session(session_id: str, request: Request, caller: Caller = Depends(get_caller)):
    deleted = await _store(request).delete_session(session_id=session_id, user_id=caller.user_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    return {'deleted': True}


@router.post('/ask', response_model=AskResponse)
async def ask(body: AskRequest, request: Request, caller: Caller = Depends(get_caller)):
    store = _store(request)
    kernel = request.app.state.kernel
    session_id = body.session_id
    if session_id:
        session = await store.get_session(session_id=session_id, user_id=caller.user_id)
        if session is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='会话不存在')
    else:
        session = await store.create_session(
            user_id=caller.user_id,
            tenant_id=caller.tenant_id,
            title=body.prompt[:40],
            mode=body.mode,
            mount_id=body.mount_id,
            drawer_ids=[body.drawer_id] if body.drawer_id else [],
        )
        session_id = session['id']

    # Support inline /compact [focus] command directly in chat input
    stripped = body.prompt.strip()
    if stripped == '/compact' or stripped.startswith('/compact '):
        focus = stripped[len('/compact'):].strip()
        comp = await compact_session(session_id=session_id, request=request, body=CompactRequest(focus=focus), caller=caller)
        note = (
            f"已完成上下文结构化压缩（归档 {comp['compacted_messages']} 条历史消息，当前占用 {comp['context_usage']['percent']}%）。"
            if comp['compacted']
            else f"当前历史消息较短，暂无需压缩（上下文占用 {comp['context_usage']['percent']}%）。"
        )
        return {
            'session_id': session_id,
            'content': note,
            'status': 'ok',
            'citations': [],
            'expanded_terms': [],
            'model_used': 'compactor',
            'model_error': None,
            'engine': 'compactor',
            'compacted': bool(comp['compacted']),
            'context_usage': comp['context_usage'],
            'artifacts': [],
        }

    # Pre-turn ACL & version gate on existing compacted state card + auto-compact if >= 75%
    all_prior = await store.list_messages(session_id=session_id, user_id=caller.user_id) or []
    uncompacted_prior = _uncompacted_slice(all_prior, session.get('compacted_through_message_id'))
    state_card = session.get('state_card')
    if state_card:
        state_card, _ = await validate_and_prune_state_card(kernel, token=caller.token, state_card=state_card)

    pre_usage = compute_context_usage(
        state_card=state_card,
        recent_messages=[*uncompacted_prior, {'role': 'user', 'content': body.prompt}],
    )
    auto_compacted = False
    if len(uncompacted_prior) >= HOT_WINDOW_KEEP_MESSAGES + 6 or pre_usage['ratio'] >= AUTO_COMPACT_RATIO:
        if len(uncompacted_prior) > HOT_WINDOW_KEEP_MESSAGES:
            to_compact = uncompacted_prior[:-HOT_WINDOW_KEEP_MESSAGES]
            uncompacted_prior = uncompacted_prior[-HOT_WINDOW_KEEP_MESSAGES:]
            state_card = merge_into_state_card(state_card, messages_to_compact=to_compact)
            state_card, _ = await validate_and_prune_state_card(kernel, token=caller.token, state_card=state_card)
            auto_compacted = True
            updater = getattr(store, 'update_session_compaction', None)
            if updater is not None:
                post_c_usage = compute_context_usage(state_card=state_card, recent_messages=uncompacted_prior)
                await updater(
                    session_id=session_id,
                    user_id=caller.user_id,
                    state_card_json=state_card,
                    compacted_through_message_id=state_card.get('compacted_through_message_id'),
                    compacted_turns_count=int(state_card.get('compacted_turns_count') or 0),
                    context_tokens_estimate=post_c_usage['used_tokens'],
                )

    await store.add_message(session_id=session_id, role='user', content=body.prompt)
    state_card_text = render_state_card_prompt(state_card)
    history_window = [{'role': m.get('role', 'user'), 'content': m.get('content', '')} for m in uncompacted_prior[-12:]]

    engine_used = 'fast_lane'
    artifacts: list[dict] = []
    if body.mode == 'assistant':
        adapter = getattr(request.app.state, 'hermes_adapter', None) or HermesAgentAdapter(kernel=kernel)
        mount_resolver = getattr(kernel, 'mount_context', None)
        hermes_res = None
        if mount_resolver is not None:
            try:
                mctx = await mount_resolver(caller.token, mount_id=body.mount_id, drawer_id=body.drawer_id)
                if mctx.get('available') and (await adapter.check_capabilities()).get('mcp'):
                    prompt_with_card = (
                        f"【本会话已核验状态卡】\n{state_card_text}\n\n【当前用户消息】\n{body.prompt}"
                        if state_card_text
                        else body.prompt
                    )
                    hermes_res = await adapter.execute_turn(
                        tenant_id=str(mctx['tenant_id']),
                        context={
                            'platform': 'web_dm',
                            'external_chat_id': f'web:{session_id}',
                            'sender_external_id': str(mctx['user_id']),
                            'target_mount_id': str(mctx['mount_id']),
                        },
                        token_hash=str(mctx['token_hash']),
                        prompt=prompt_with_card,
                        idempotency_key=f'web-dm:{session_id}:{len(all_prior)}',
                    )
            except Exception:
                hermes_res = None
        if hermes_res is not None:
            engine_used = 'hermes'
            artifacts = list(hermes_res.get('artifacts') or [])
            result = {
                'content': hermes_res['content'],
                'status': 'ok',
                'citations': [],
                'expanded_terms': [],
                'model_used': 'hermes-sandbox',
                'model_error': None,
            }
        else:
            try:
                result = await answer_question(
                    kernel=kernel,
                    token=caller.token,
                    prompt=body.prompt,
                    drawer_id=body.drawer_id,
                    state_card_text=state_card_text,
                    history_messages=history_window,
                )
            except KernelClientError as exc:
                raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc
            engine_used = 'fast_lane_fallback'
    else:
        try:
            result = await answer_question(
                kernel=kernel,
                token=caller.token,
                prompt=body.prompt,
                drawer_id=body.drawer_id,
                state_card_text=state_card_text,
                history_messages=history_window,
            )
        except KernelClientError as exc:
            raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc

    message = await store.add_message(
        session_id=session_id,
        role='assistant',
        content=result['content'],
        citations=result['citations'],
    )
    post_usage = compute_context_usage(
        state_card=state_card,
        recent_messages=[
            *uncompacted_prior,
            {'role': 'user', 'content': body.prompt},
            {'role': 'assistant', 'content': result['content']},
        ],
    )
    return {
        'session_id': session_id,
        'message': message,
        'engine': engine_used,
        'compacted': auto_compacted,
        'context_usage': post_usage,
        'artifacts': artifacts,
        **result,
    }
