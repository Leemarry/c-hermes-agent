"""Collaboration run routes for the Agent Harness service.

Contract paths (01-contracts-spec.md section 4.3):
    GET    /api/harness/runs/{run_id}/inbox
    POST   /api/harness/runs/{run_id}/inbox
    POST   /api/harness/runs/{run_id}/inbox/{item_id}/promote
    DELETE /api/harness/runs/{run_id}/inbox/{item_id}
    POST   /api/harness/runs/{run_id}/resume
Harness-specific supporting endpoints (documented in lane-b-harness.md):
    POST   /api/harness/runs
    GET    /api/harness/runs/{run_id}
    GET    /api/harness/runs/{run_id}/events   (AG-UI style SSE)
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from app.dependencies import Caller, get_caller
from app.run_events import sse_frame
from app.run_manager import (
    RunConflictError,
    RunManager,
    RunNotFoundError,
    RunPermissionError,
    RunUpstreamError,
    RunValidationError,
)
from app.schemas import ActionGateResumeRequest, InboxCreateRequest, InboxModeUpdateRequest, RunCreateRequest, RunResumeRequest

router = APIRouter(prefix='/api/harness', tags=['collab-runs'])


def _manager(request: Request) -> RunManager:
    manager = getattr(request.app.state, 'run_manager', None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='协作运行管理器尚未初始化',
        )
    return manager


def _translate_error(exc: Exception) -> HTTPException:
    if isinstance(exc, RunNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, RunPermissionError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, RunConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, RunValidationError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, RunUpstreamError):
        return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))
    return HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail='运行服务内部错误')


@router.get('/runs')
async def list_runs(
    request: Request,
    drawer_id: str,
    goal_id: str | None = None,
    active_only: bool = False,
    limit: int = 50,
    caller: Caller = Depends(get_caller),
):
    manager = _manager(request)
    try:
        runs = await manager.list_runs(
            token=caller.token,
            user_id=caller.user_id,
            drawer_id=drawer_id,
            goal_id=goal_id,
            active_only=active_only,
            limit=limit,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return {'drawer_id': drawer_id, 'runs': runs}


@router.post('/runs', status_code=status.HTTP_201_CREATED)
async def create_run(
    body: RunCreateRequest,
    request: Request,
    caller: Caller = Depends(get_caller),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
):
    manager = _manager(request)
    clean_assignee = (body.assignee_user_id or '').strip() or None
    if clean_assignee and clean_assignee != caller.user_id:
        expected = (getattr(manager.settings, 'internal_service_token', '') or '').strip()
        if not expected or not hmac.compare_digest(x_service_token or '', expected):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail='跨用户指定任务负责人执行身份仅允许内部服务调用',
            )
    try:
        run = await manager.start_run(
            token=caller.token,
            user_id=caller.user_id,
            tenant_id=caller.tenant_id,
            drawer_id=body.drawer_id,
            goal_id=body.goal_id,
            room_id=body.room_id,
            prompt=body.prompt,
            mode=body.mode,
            permission_tier=body.permission_tier,
            skill_ids=body.skill_ids,
            action_request=body.action_request.model_dump() if body.action_request else None,
            task_id=body.task_id,
            assignee_user_id=clean_assignee,
            executor_kind=body.executor_kind,
            output_format=body.output_format,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return run


@router.post('/runs/{run_id}/action-gate', status_code=status.HTTP_202_ACCEPTED)
async def resume_action_gate(run_id: str, body: ActionGateResumeRequest, request: Request,
                             caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        run = await manager.resume_action_gate(
            run_id=run_id,
            token=caller.token,
            user_id=caller.user_id,
            gate_id=body.gate_id,
            action=body.action,
            note=body.note,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return run


@router.get('/runs/{run_id}')
async def get_run(run_id: str, request: Request, caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        return await manager.get_run(run_id=run_id, user_id=caller.user_id, token=caller.token)
    except Exception as exc:
        raise _translate_error(exc) from exc


@router.post('/runs/{run_id}/cancel')
async def cancel_run(run_id: str, request: Request, caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        return await manager.cancel_run(run_id=run_id, token=caller.token, user_id=caller.user_id)
    except Exception as exc:
        raise _translate_error(exc) from exc


@router.post('/runs/{run_id}/resume', status_code=status.HTTP_202_ACCEPTED)
async def resume_run(run_id: str, body: RunResumeRequest, request: Request,
                     caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        run = await manager.resume_run(
            run_id=run_id,
            token=caller.token,
            user_id=caller.user_id,
            proposal_id=body.proposal_id,
            action=body.action,
            counter_note=body.counter_note,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return run


@router.get('/runs/{run_id}/events')
async def stream_run_events(
    run_id: str,
    request: Request,
    after_seq: int = 0,
    follow: bool = True,
    last_event_id: str | None = Header(default=None, alias='Last-Event-ID'),
    caller: Caller = Depends(get_caller),
):
    manager = _manager(request)
    try:
        await manager._require_run(run_id=run_id, user_id=caller.user_id, token=caller.token, need='view')
    except Exception as exc:
        raise _translate_error(exc) from exc

    effective_after = max(0, after_seq)
    if effective_after == 0 and last_event_id:
        # Standard SSE reconnect: browsers / Lane D send Last-Event-ID with the last seen seq.
        try:
            effective_after = max(0, int(str(last_event_id).strip()))
        except ValueError:
            effective_after = 0

    async def event_generator():
        async for envelope in manager.iter_events(
            run_id=run_id, user_id=caller.user_id, after_seq=effective_after, follow=follow,
            token=caller.token,
        ):
            if envelope is None:
                yield ': ping\n\n'
            else:
                yield sse_frame(envelope)

    return StreamingResponse(
        event_generator(),
        media_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no',
        },
    )


@router.get('/runs/{run_id}/inbox')
async def list_inbox(run_id: str, request: Request, caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        items = await manager.list_inbox(run_id=run_id, user_id=caller.user_id, token=caller.token)
    except Exception as exc:
        raise _translate_error(exc) from exc
    return {'run_id': run_id, 'items': items}


@router.post('/runs/{run_id}/inbox', status_code=status.HTTP_201_CREATED)
async def queue_inbox_item(run_id: str, body: InboxCreateRequest, request: Request,
                           caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        item = await manager.queue_inbox_item(
            run_id=run_id,
            user_id=caller.user_id,
            tenant_id=caller.tenant_id,
            content=body.content,
            mode=body.mode,
            token=caller.token,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return item


@router.patch('/runs/{run_id}/inbox/{item_id}')
async def update_inbox_mode(run_id: str, item_id: str, body: InboxModeUpdateRequest, request: Request,
                            caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        item = await manager.update_inbox_mode(
            run_id=run_id, user_id=caller.user_id, item_id=item_id, mode=body.mode, token=caller.token,
        )
    except Exception as exc:
        raise _translate_error(exc) from exc
    return item


@router.post('/runs/{run_id}/inbox/{item_id}/promote')
async def promote_inbox_item(run_id: str, item_id: str, request: Request,
                             caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        item = await manager.promote_inbox_item(run_id=run_id, user_id=caller.user_id, item_id=item_id, token=caller.token)
    except Exception as exc:
        raise _translate_error(exc) from exc
    return item


@router.delete('/runs/{run_id}/inbox/{item_id}')
async def cancel_inbox_item(run_id: str, item_id: str, request: Request,
                            caller: Caller = Depends(get_caller)):
    manager = _manager(request)
    try:
        item = await manager.cancel_inbox_item(run_id=run_id, user_id=caller.user_id, item_id=item_id, token=caller.token)
    except Exception as exc:
        raise _translate_error(exc) from exc
    return {'cancelled': True, 'item': item}
