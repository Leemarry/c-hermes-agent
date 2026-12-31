"""Conversation persistence for Harness: SQL store by default, in-memory store for unit tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import delete, select

from app.db import AsyncSessionLocal
from app.models import HarnessChatMessage, HarnessChatSession


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ChatStore(Protocol):
    async def create_session(self, *, user_id: str, tenant_id: str, title: str) -> dict[str, Any]: ...
    async def list_sessions(self, *, user_id: str) -> list[dict[str, Any]]: ...
    async def get_session(self, *, session_id: str, user_id: str) -> dict[str, Any] | None: ...
    async def delete_session(self, *, session_id: str, user_id: str) -> bool: ...
    async def add_message(self, *, session_id: str, role: str, content: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]: ...
    async def list_messages(self, *, session_id: str, user_id: str) -> list[dict[str, Any]] | None: ...


class SqlChatStore:
    async def create_session(self, *, user_id: str, tenant_id: str, title: str) -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            row = HarnessChatSession(id=str(uuid.uuid4()), user_id=user_id, tenant_id=tenant_id, title=title[:160] or '新对话')
            db.add(row)
            await db.commit()
            await db.refresh(row)
            return _session_dict(row)

    async def list_sessions(self, *, user_id: str) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(HarnessChatSession).where(HarnessChatSession.user_id == user_id)
                .order_by(HarnessChatSession.updated_at.desc()).limit(50)
            )).scalars().all()
            return [_session_dict(r) for r in rows]

    async def get_session(self, *, session_id: str, user_id: str) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessChatSession).where(
                HarnessChatSession.id == session_id, HarnessChatSession.user_id == user_id))
            return _session_dict(row) if row else None

    async def delete_session(self, *, session_id: str, user_id: str) -> bool:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessChatSession).where(
                HarnessChatSession.id == session_id, HarnessChatSession.user_id == user_id))
            if row is None:
                return False
            await db.execute(delete(HarnessChatMessage).where(HarnessChatMessage.session_id == session_id))
            await db.delete(row)
            await db.commit()
            return True

    async def add_message(self, *, session_id: str, role: str, content: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            row = HarnessChatMessage(
                id=str(uuid.uuid4()), session_id=session_id, role=role, content=content,
                citations_json=list(citations or []),
            )
            db.add(row)
            session = await db.scalar(select(HarnessChatSession).where(HarnessChatSession.id == session_id))
            if session is not None:
                session.updated_at = _now()
            await db.commit()
            return _message_dict(row)

    async def list_messages(self, *, session_id: str, user_id: str) -> list[dict[str, Any]] | None:
        async with AsyncSessionLocal() as db:
            session = await db.scalar(select(HarnessChatSession).where(
                HarnessChatSession.id == session_id, HarnessChatSession.user_id == user_id))
            if session is None:
                return None
            rows = (await db.execute(
                select(HarnessChatMessage).where(HarnessChatMessage.session_id == session_id)
                .order_by(HarnessChatMessage.created_at.asc())
            )).scalars().all()
            return [_message_dict(r) for r in rows]


class MemoryChatStore:
    """In-memory store used by tests and local smoke without PostgreSQL."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}

    async def create_session(self, *, user_id: str, tenant_id: str, title: str) -> dict[str, Any]:
        sid = str(uuid.uuid4())
        row = {
            'id': sid, 'user_id': user_id, 'tenant_id': tenant_id,
            'title': (title or '新对话')[:160], 'created_at': _now().isoformat(), 'updated_at': _now().isoformat(),
        }
        self.sessions[sid] = row
        self.messages[sid] = []
        return dict(row)

    async def list_sessions(self, *, user_id: str) -> list[dict[str, Any]]:
        rows = [dict(r) for r in self.sessions.values() if r['user_id'] == user_id]
        return sorted(rows, key=lambda r: r['updated_at'], reverse=True)

    async def get_session(self, *, session_id: str, user_id: str) -> dict[str, Any] | None:
        row = self.sessions.get(session_id)
        return dict(row) if row and row['user_id'] == user_id else None

    async def delete_session(self, *, session_id: str, user_id: str) -> bool:
        row = self.sessions.get(session_id)
        if not row or row['user_id'] != user_id:
            return False
        self.sessions.pop(session_id, None)
        self.messages.pop(session_id, None)
        return True

    async def add_message(self, *, session_id: str, role: str, content: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        row = {
            'id': str(uuid.uuid4()), 'session_id': session_id, 'role': role, 'content': content,
            'citations': list(citations or []), 'created_at': _now().isoformat(),
        }
        self.messages.setdefault(session_id, []).append(row)
        if session_id in self.sessions:
            self.sessions[session_id]['updated_at'] = _now().isoformat()
        return dict(row)

    async def list_messages(self, *, session_id: str, user_id: str) -> list[dict[str, Any]] | None:
        if await self.get_session(session_id=session_id, user_id=user_id) is None:
            return None
        return [dict(r) for r in self.messages.get(session_id, [])]


def _session_dict(row: HarnessChatSession) -> dict[str, Any]:
    return {
        'id': row.id, 'user_id': row.user_id, 'tenant_id': row.tenant_id, 'title': row.title,
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _message_dict(row: HarnessChatMessage) -> dict[str, Any]:
    return {
        'id': row.id, 'session_id': row.session_id, 'role': row.role, 'content': row.content,
        'citations': list(row.citations_json or []),
        'created_at': row.created_at.isoformat() if row.created_at else None,
    }
