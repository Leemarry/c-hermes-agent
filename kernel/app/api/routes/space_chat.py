"""REST routes for in-app space light chat (SpaceChat — strictly 6 boundaries).

Prefix: /api/v1/drawers/{drawer_id}/chat
Strictly aligned with contracts/collab-contracts-spec.md.
No social feeds, audio/video calls, sticker packs, read animations, or IM friend lists.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, resolve_act_as_principal
from app.db.session import get_db
from app.models.collab import SpaceChatMessage
from app.schemas.collab import SpaceChatMessageCreate, SpaceChatMessageListOut, SpaceChatMessageOut
from app.services.audit_service import record_audit
from app.services.collab_service import (
    authorize_collab_drawer,
    get_or_create_space_chat_room,
    list_space_chat_messages,
    validate_space_chat_payload,
)
from app.services.event_service import publish_event, resolve_related_recipients
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/drawers/{drawer_id}/chat', tags=['Space Chat'])


def _has_structured_slash_commands(payload: dict) -> bool:
    """Return True when the structured composer attached explicit "/" Token(s) (command or skill)."""
    commands = payload.get('commands')
    return isinstance(commands, list) and any(
        isinstance(item, dict)
        and (item.get('kind') in ('command', 'skill') or item.get('trigger') == '/')
        for item in commands
    )


@router.get('/messages', response_model=SpaceChatMessageListOut)
async def get_space_chat_messages(
    drawer_id: uuid.UUID,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='view_meta',
        agent_scope='collab:read',
        audit_action='space_chat.list',
        audit_target_type='space_chat_room',
        target_id=drawer_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
    )
    room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
    messages, next_cursor, has_more = await list_space_chat_messages(
        db,
        room=room,
        cursor=cursor,
        limit=limit,
    )
    await db.commit()
    return SpaceChatMessageListOut(
        room_id=room.id,
        drawer_id=ctx.drawer.id,
        messages=[SpaceChatMessageOut.model_validate(m) for m in messages],
        next_cursor=next_cursor,
        has_more=has_more,
    )


@router.post('/messages', response_model=SpaceChatMessageOut, status_code=status.HTTP_201_CREATED)
async def post_space_chat_message(
    drawer_id: uuid.UUID,
    body: SpaceChatMessageCreate,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
    x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id'),
):
    principal = await resolve_act_as_principal(
        db, principal=principal, x_service_token=x_service_token, x_act_as_user_id=x_act_as_user_id
    )
    triggers_ai = bool(body.mentions_assistant or body.msg_type == 'ai_command')
    ctx = await authorize_collab_drawer(
        db,
        principal,
        drawer_id=drawer_id,
        required_capability='view_meta',
        agent_scope='collab:propose',
        audit_action='space_chat.post',
        audit_target_type='space_chat_message',
        target_id=drawer_id,
        x_service_token=x_service_token,
        x_model_source=x_model_source,
        require_ai_privacy_check=triggers_ai,
    )
    if body.msg_type == 'system_event' and not ctx.is_service_call and principal.agent_token is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='普通成员不可直接发送 system_event 系统事件消息。',
        )

    room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
    cleaned_payload = await validate_space_chat_payload(
        db,
        drawer=ctx.drawer,
        principal=principal,
        room=room,
        reply_to_message_id=body.reply_to_message_id,
        payload_json=body.payload_json,
    )

    effective_msg_type = body.msg_type
    if body.mentions_assistant:
        cleaned_payload['mentions_assistant'] = True
        if effective_msg_type == 'text':
            effective_msg_type = 'ai_command'
    elif effective_msg_type == 'ai_command':
        # Structured slash commands already carry their explicit command Token(s);
        # keep them distinct from an @助手 mention so notifications/audit don't
        # misreport "/命令" as "@助手". Legacy clients without structured commands
        # keep the old behaviour.
        cleaned_payload['mentions_assistant'] = not _has_structured_slash_commands(cleaned_payload)

    if principal.agent_token is not None:
        sender_type = 'agent'
        sender_user_id: uuid.UUID | None = principal.user.id
        sender_agent_token_id: uuid.UUID | None = principal.agent_token.id
    elif ctx.is_service_call and body.sender_type in ('agent', 'system'):
        sender_type = body.sender_type
        sender_user_id = principal.user.id if sender_type == 'agent' else None
        sender_agent_token_id = None
    else:
        sender_type = 'user'
        sender_user_id = principal.user.id
        sender_agent_token_id = None

    msg = SpaceChatMessage(
        tenant_id=principal.tenant_id,
        room_id=room.id,
        drawer_id=ctx.drawer.id,
        sender_type=sender_type,
        sender_user_id=sender_user_id,
        sender_agent_token_id=sender_agent_token_id,
        msg_type=effective_msg_type,
        content_text=body.content_text.strip(),
        reply_to_message_id=body.reply_to_message_id,
        payload_json=cleaned_payload,
    )
    db.add(msg)
    await db.flush()

    await record_audit(
        db,
        action='space_chat.post',
        target_type='space_chat_message',
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        delegation_grant_id=ctx.delegation_grant.id if ctx.delegation_grant else None,
        target_id=msg.id,
        drawer_id=ctx.drawer.id,
        detail_json={
            'room_id': str(room.id),
            'sender_type': sender_type,
            'msg_type': effective_msg_type,
            'mentions_assistant': bool(cleaned_payload.get('mentions_assistant')),
            **(
                {
                    'triggered_by_user_id': str(getattr(principal, 'triggered_by_user_id', None)),
                    'execution_identity': 'collab_task_assignee',
                }
                if getattr(principal, 'triggered_by_user_id', None) is not None
                else {}
            ),
        },
        ip_address=principal.ip_address,
    )

    if cleaned_payload.get('mentions_assistant'):
        recipients = await resolve_related_recipients(
            db,
            drawer=ctx.drawer,
            actor_user_id=principal.user.id,
            exclude_actor=False,
        )
        if recipients:
            await publish_event(
                db,
                event_type='collab.chat.assistant_mentioned',
                summary=f'协作空间轻群聊 @助手：{msg.content_text[:80]}',
                recipient_user_ids=recipients,
                drawer_id=ctx.drawer.id,
                context={
                    'room_id': str(room.id),
                    'message_id': str(msg.id),
                    'drawer_id': str(ctx.drawer.id),
                    'actor_user_id': str(principal.user.id),
                },
                urgency='normal',
                notify_mode='members',
            )

    await db.commit()
    await db.refresh(msg)
    return SpaceChatMessageOut.model_validate(msg)
