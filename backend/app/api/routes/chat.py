"""Web single-chat endpoints backed by each Agent's independent model and strict ACL."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_web_session
from app.api.routes.agents_hub import _get_mount
from app.db.session import get_db
from app.models.steward import AgentPersona, StewardMount, WebChatMessage, WebChatSession
from app.services.agent_chat_service import run_agent_turn
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix="/chat", tags=["Web Chat"])


class ChatSessionCreate(BaseModel):
    mount_id: uuid.UUID
    title: str = Field(default="新对话", max_length=160)


class ChatMessageCreate(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)


def _assert_mount_dm_enabled(mount: StewardMount) -> None:
    if mount.status != "active":
        raise HTTPException(status_code=403, detail="该助手已停用")
    modes = mount.entry_modes_json or ["dm", "group"]
    if "dm" not in modes:
        raise HTTPException(status_code=403, detail="该助手已关闭站内/私聊入口")


@router.get("/sessions")
async def list_chat_sessions(
    mount_id: uuid.UUID | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(WebChatSession).where(
        WebChatSession.tenant_id == principal.tenant_id,
        WebChatSession.user_id == principal.user.id,
    )
    if mount_id is not None:
        stmt = stmt.where(WebChatSession.mount_id == mount_id)
    rows = (
        await db.execute(stmt.order_by(WebChatSession.updated_at.desc()).limit(60))
    ).scalars().all()
    return [
        {
            "id": str(r.id),
            "mount_id": str(r.mount_id),
            "title": r.title,
            "created_at": r.created_at,
            "updated_at": r.updated_at,
        }
        for r in rows
    ]


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
async def create_chat_session(
    body: ChatSessionCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    mount = await _get_mount(db, principal, body.mount_id, manage=False)
    _assert_mount_dm_enabled(mount)
    title = body.title.strip() or "新对话"
    session = WebChatSession(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        mount_id=mount.id,
        title=title[:160],
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return {
        "id": str(session.id),
        "mount_id": str(session.mount_id),
        "title": session.title,
        "created_at": session.created_at,
        "updated_at": session.updated_at,
    }


@router.get("/sessions/{session_id}/messages")
async def list_chat_messages(
    session_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(WebChatSession).where(
            WebChatSession.id == session_id,
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
        )
    )
    if session is None:
        raise HTTPException(status_code=404, detail="对话不存在")
    rows = (
        await db.execute(
            select(WebChatMessage)
            .where(
                WebChatMessage.tenant_id == principal.tenant_id,
                WebChatMessage.session_id == session.id,
            )
            .order_by(WebChatMessage.created_at.asc())
            .limit(200)
        )
    ).scalars().all()
    return [
        {
            "id": str(m.id),
            "role": m.role,
            "content": m.content,
            "citations": m.citations_json or [],
            "tool_calls": m.tool_calls_json or [],
            "created_at": m.created_at,
        }
        for m in rows
    ]


@router.post("/sessions/{session_id}/messages")
async def send_chat_message(
    session_id: uuid.UUID,
    body: ChatMessageCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(WebChatSession).where(
            WebChatSession.id == session_id,
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
        )
    )
    if session is None:
        raise HTTPException(status_code=404, detail="对话不存在")
    mount = await _get_mount(db, principal, session.mount_id, manage=False)
    _assert_mount_dm_enabled(mount)
    persona = await db.scalar(
        select(AgentPersona).where(
            AgentPersona.tenant_id == principal.tenant_id,
            AgentPersona.id == mount.persona_id,
        )
    )

    prev = (
        await db.execute(
            select(WebChatMessage)
            .where(
                WebChatMessage.tenant_id == principal.tenant_id,
                WebChatMessage.session_id == session.id,
            )
            .order_by(WebChatMessage.created_at.desc())
            .limit(8)
        )
    ).scalars().all()
    history = [{"role": m.role, "content": m.content} for m in reversed(prev)]

    prompt_text = body.content.strip()
    if not prompt_text:
        raise HTTPException(status_code=422, detail="消息内容不能为空")

    user_msg = WebChatMessage(
        tenant_id=principal.tenant_id,
        session_id=session.id,
        role="user",
        content=prompt_text,
    )
    db.add(user_msg)
    if session.title == "新对话":
        session.title = prompt_text[:28]
    session.updated_at = datetime.now(timezone.utc)
    await db.flush()

    turn = await run_agent_turn(
        db,
        user=principal.user,
        mount=mount,
        persona=persona,
        prompt=prompt_text,
        history=history,
        mode="dm_mode",
    )

    audit_entry = await record_audit(
        db,
        action="web_chat.turn",
        target_type="steward_mount",
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        auth_mode="web_session",
        agent_token_id=mount.service_agent_token_id,
        delegation_grant_id=turn["grant_ids"][0] if turn["grant_ids"] else None,
        target_id=mount.id,
        result="denied_delegation" if turn["status"] == "denied_consent" else "success",
        detail_json={
            "session_id": str(session.id),
            "model_label": turn["model_label"],
            "status": turn["status"],
            "citations_count": len(turn["citations"]),
        },
        ip_address=principal.ip_address,
    )

    assistant_msg = WebChatMessage(
        tenant_id=principal.tenant_id,
        session_id=session.id,
        role="assistant",
        content=turn["content"],
        citations_json=turn["citations"],
        tool_calls_json=turn["tool_calls"],
        audit_log_id=audit_entry.id,
    )
    db.add(assistant_msg)
    await db.commit()

    return {
        "session_title": session.title,
        "user_message": {
            "id": str(user_msg.id),
            "role": "user",
            "content": user_msg.content,
            "citations": [],
            "tool_calls": [],
            "created_at": user_msg.created_at,
        },
        "assistant_message": {
            "id": str(assistant_msg.id),
            "role": "assistant",
            "content": assistant_msg.content,
            "citations": assistant_msg.citations_json,
            "tool_calls": assistant_msg.tool_calls_json,
            "created_at": assistant_msg.created_at,
        },
        "model_label": turn["model_label"],
        "status": turn["status"],
    }


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat_session(
    session_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    session = await db.scalar(
        select(WebChatSession).where(
            WebChatSession.id == session_id,
            WebChatSession.tenant_id == principal.tenant_id,
            WebChatSession.user_id == principal.user.id,
        )
    )
    if session:
        await db.delete(session)
        await db.commit()
