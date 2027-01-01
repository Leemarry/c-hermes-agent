"""OpenAI-compatible BYO client endpoint owned by Harness.

Hard-forces model_source='external' on every Kernel search so BYO clients are authoritatively
capped at cloud_allowed spaces (never local_only or disabled).
"""
from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.dependencies import Caller, get_caller
from app.kernel_client import KernelClientError
from app.runtime_services.ask_service import dedupe_hits, format_citations

router = APIRouter(prefix='/byo', tags=['BYO Ecosystem'])


class ByoMessage(BaseModel):
    role: str
    content: str


class ByoChatCompletionRequest(BaseModel):
    model: str = Field(default='byo-external', min_length=1, max_length=120)
    messages: list[ByoMessage] = Field(min_length=1)
    drawer_id: str | None = None
    limit: int = Field(default=6, ge=1, le=20)


@router.post('/chat/completions')
async def byo_chat_completions(
    body: ByoChatCompletionRequest,
    request: Request,
    x_harness_key: str | None = Header(default=None, alias='X-Harness-Key'),
    caller: Caller = Depends(get_caller),
):
    user_msgs = [m.content.strip() for m in body.messages if m.role == 'user' and m.content.strip()]
    if not user_msgs:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail='messages 中至少需要一条非空 user 消息',
        )
    prompt = user_msgs[-1]
    kernel = request.app.state.kernel
    try:
        search_kwargs: dict[str, Any] = {
            'limit': body.limit,
            'drawer_id': body.drawer_id,
            # Hard redline: BYO clients ALWAYS declare model_source='external' so Kernel caps to cloud_allowed.
            'model_source': 'external',
        }
        if x_harness_key:
            search_kwargs['harness_key'] = x_harness_key
        search_res = await kernel.search(caller.token, prompt, **search_kwargs)
    except KernelClientError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc

    privacy_blocked = bool(search_res.get('privacy_blocked'))
    if privacy_blocked:
        answer = str(
            search_res.get('blocked_reason')
            or '当前空间受隐私策略保护，BYO 外部客户端仅可访问 cloud_allowed 空间。'
        )
        citations: list[dict[str, Any]] = []
    else:
        hits = dedupe_hits(list(search_res.get('hits') or []), max_items=body.limit)
        citations = format_citations(hits)
        if not hits:
            answer = '在当前允许 BYO 读取的 cloud_allowed 空间中没有找到相关资料。'
        else:
            lines = [
                f"[{idx}] 《{c['title']}》：{c['excerpt']}"
                for idx, c in enumerate(citations, start=1)
            ]
            answer = '以下为 BYO 客户端在 cloud_allowed 权限范围内检索到的可核验资料：\n' + '\n'.join(lines)

    return {
        'id': f'chatcmpl_byo_{uuid.uuid4().hex[:16]}',
        'object': 'chat.completion',
        'created': int(time.time()),
        'model': body.model,
        'model_source': 'external',
        'privacy_blocked': privacy_blocked,
        'citations': citations,
        'choices': [
            {
                'index': 0,
                'message': {'role': 'assistant', 'content': answer},
                'finish_reason': 'stop',
            }
        ],
    }
