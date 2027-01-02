"""Conversation persistence for Harness: SQL store by default, in-memory store for unit tests."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import delete, select

from app.db import AsyncSessionLocal
from app.models import HarnessChatMessage, HarnessChatSession, HarnessToolPayload


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ChatStore(Protocol):
    async def create_session(
        self,
        *,
        user_id: str,
        tenant_id: str,
        title: str,
        mode: str = 'quick',
        mount_id: str | None = None,
        drawer_ids: list[str] | None = None,
    ) -> dict[str, Any]: ...
    async def list_sessions(self, *, user_id: str) -> list[dict[str, Any]]: ...
    async def get_session(self, *, session_id: str, user_id: str) -> dict[str, Any] | None: ...
    async def delete_session(self, *, session_id: str, user_id: str) -> bool: ...
    async def add_message(self, *, session_id: str, role: str, content: str, citations: list[dict[str, Any]] | None = None) -> dict[str, Any]: ...
    async def list_messages(self, *, session_id: str, user_id: str) -> list[dict[str, Any]] | None: ...
    async def update_session_compaction(
        self,
        *,
        session_id: str,
        user_id: str,
        state_card_json: dict[str, Any] | None,
        compacted_through_message_id: str | None,
        compacted_turns_count: int,
        context_tokens_estimate: int,
    ) -> dict[str, Any] | None: ...
    async def save_tool_payload(
        self,
        *,
        session_id: str,
        turn_no: int,
        ref_id: str,
        tool_name: str,
        asset_id: str | None,
        version_num: int | None,
        summary_line: str,
        payload_json: dict[str, Any],
    ) -> dict[str, Any]: ...
    async def list_tool_payloads(self, *, session_id: str) -> list[dict[str, Any]]: ...


class SqlChatStore:
    async def create_session(
        self,
        *,
        user_id: str,
        tenant_id: str,
        title: str,
        mode: str = 'quick',
        mount_id: str | None = None,
        drawer_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            row = HarnessChatSession(
                id=str(uuid.uuid4()),
                user_id=user_id,
                tenant_id=tenant_id,
                title=title[:160] or '新对话',
                mode=mode or 'quick',
                mount_id=mount_id,
                drawer_ids_json=list(drawer_ids or []),
            )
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
            await db.execute(delete(HarnessToolPayload).where(HarnessToolPayload.session_id == session_id))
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

    async def update_session_compaction(
        self,
        *,
        session_id: str,
        user_id: str,
        state_card_json: dict[str, Any] | None,
        compacted_through_message_id: str | None,
        compacted_turns_count: int,
        context_tokens_estimate: int,
    ) -> dict[str, Any] | None:
        async with AsyncSessionLocal() as db:
            row = await db.scalar(select(HarnessChatSession).where(
                HarnessChatSession.id == session_id, HarnessChatSession.user_id == user_id))
            if row is None:
                return None
            row.state_card_json = state_card_json
            row.compacted_through_message_id = compacted_through_message_id
            row.compacted_turns_count = int(compacted_turns_count or 0)
            row.context_tokens_estimate = int(context_tokens_estimate or 0)
            row.updated_at = _now()
            await db.commit()
            await db.refresh(row)
            return _session_dict(row)

    async def save_tool_payload(
        self,
        *,
        session_id: str,
        turn_no: int,
        ref_id: str,
        tool_name: str,
        asset_id: str | None,
        version_num: int | None,
        summary_line: str,
        payload_json: dict[str, Any],
    ) -> dict[str, Any]:
        async with AsyncSessionLocal() as db:
            row = HarnessToolPayload(
                id=str(uuid.uuid4()),
                session_id=session_id,
                turn_no=int(turn_no),
                ref_id=ref_id[:64],
                tool_name=tool_name[:64],
                asset_id=asset_id,
                version_num=version_num,
                summary_line=summary_line,
                payload_json=dict(payload_json or {}),
            )
            db.add(row)
            await db.commit()
            return {
                'id': row.id, 'session_id': row.session_id, 'turn_no': row.turn_no,
                'ref_id': row.ref_id, 'tool_name': row.tool_name, 'summary_line': row.summary_line,
            }

    async def list_tool_payloads(self, *, session_id: str) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(HarnessToolPayload).where(HarnessToolPayload.session_id == session_id)
                .order_by(HarnessToolPayload.created_at.asc())
            )).scalars().all()
            return [
                {
                    'id': r.id, 'session_id': r.session_id, 'turn_no': r.turn_no,
                    'ref_id': r.ref_id, 'tool_name': r.tool_name, 'asset_id': r.asset_id,
                    'version_num': r.version_num, 'summary_line': r.summary_line,
                    'payload_json': r.payload_json,
                }
                for r in rows
            ]


class MemoryChatStore:
    """In-memory store used by tests and local smoke without PostgreSQL."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, Any]]] = {}
        self.tool_payloads: dict[str, list[dict[str, Any]]] = {}

    async def create_session(
        self,
        *,
        user_id: str,
        tenant_id: str,
        title: str,
        mode: str = 'quick',
        mount_id: str | None = None,
        drawer_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        sid = str(uuid.uuid4())
        row = {
            'id': sid, 'user_id': user_id, 'tenant_id': tenant_id,
            'title': (title or '新对话')[:160],
            'mode': mode or 'quick',
            'mount_id': mount_id,
            'drawer_ids': list(drawer_ids or []),
            'state_card': None,
            'compacted_through_message_id': None,
            'compacted_turns_count': 0,
            'context_tokens_estimate': 0,
            'created_at': _now().isoformat(), 'updated_at': _now().isoformat(),
        }
        self.sessions[sid] = row
        self.messages[sid] = []
        self.tool_payloads[sid] = []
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
        self.tool_payloads.pop(session_id, None)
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

    async def update_session_compaction(
        self,
        *,
        session_id: str,
        user_id: str,
        state_card_json: dict[str, Any] | None,
        compacted_through_message_id: str | None,
        compacted_turns_count: int,
        context_tokens_estimate: int,
    ) -> dict[str, Any] | None:
        row = self.sessions.get(session_id)
        if not row or row['user_id'] != user_id:
            return None
        row['state_card'] = state_card_json
        row['compacted_through_message_id'] = compacted_through_message_id
        row['compacted_turns_count'] = int(compacted_turns_count or 0)
        row['context_tokens_estimate'] = int(context_tokens_estimate or 0)
        row['updated_at'] = _now().isoformat()
        return dict(row)

    async def save_tool_payload(
        self,
        *,
        session_id: str,
        turn_no: int,
        ref_id: str,
        tool_name: str,
        asset_id: str | None,
        version_num: int | None,
        summary_line: str,
        payload_json: dict[str, Any],
    ) -> dict[str, Any]:
        item = {
            'id': str(uuid.uuid4()), 'session_id': session_id, 'turn_no': int(turn_no),
            'ref_id': ref_id, 'tool_name': tool_name, 'asset_id': asset_id,
            'version_num': version_num, 'summary_line': summary_line,
            'payload_json': dict(payload_json or {}),
        }
        self.tool_payloads.setdefault(session_id, []).append(item)
        return dict(item)

    async def list_tool_payloads(self, *, session_id: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.tool_payloads.get(session_id, [])]


def _session_dict(row: HarnessChatSession) -> dict[str, Any]:
    return {
        'id': row.id, 'user_id': row.user_id, 'tenant_id': row.tenant_id, 'title': row.title,
        'mode': getattr(row, 'mode', 'quick') or 'quick',
        'mount_id': getattr(row, 'mount_id', None),
        'drawer_ids': list(getattr(row, 'drawer_ids_json', None) or []),
        'state_card': getattr(row, 'state_card_json', None),
        'compacted_through_message_id': getattr(row, 'compacted_through_message_id', None),
        'compacted_turns_count': int(getattr(row, 'compacted_turns_count', 0) or 0),
        'context_tokens_estimate': int(getattr(row, 'context_tokens_estimate', 0) or 0),
        'created_at': row.created_at.isoformat() if row.created_at else None,
        'updated_at': row.updated_at.isoformat() if row.updated_at else None,
    }


def _message_dict(row: HarnessChatMessage) -> dict[str, Any]:
    return {
        'id': row.id, 'session_id': row.session_id, 'role': row.role, 'content': row.content,
        'citations': list(row.citations_json or []),
        'created_at': row.created_at.isoformat() if row.created_at else None,
    }
