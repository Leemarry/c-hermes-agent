"""Collaborative external signed callback and cross-space 4-group Todo Center routes."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_internal_service
from app.api.routes.collab_shared import collab_audit as _audit
from app.api.routes.collab_shared import collab_auth as _auth
from app.core.config import get_settings
from app.db.session import get_db
from app.models.collab import (
    CollabGoal,
    CollabTask,
    CollabTaskAssignee,
    PlanChangeProposal,
    SpaceChatMessage,
)
from app.schemas.collab import ExternalCallbackIn, ExternalCallbackOut
from app.services.collab_service import decide_proposal, get_or_create_space_chat_room
from app.services.event_service import get_redis_client
from app.services.permission_service import AuthPrincipal, resolve_drawer_access

router = APIRouter(tags=['Collaborative Callbacks'])

_USED_EXTERNAL_CALLBACKS: dict[str, int] = {}


def _verify_external_callback_token(token: str, *, secret: str, expected_drawer_id: uuid.UUID) -> dict:
    if not token or '.' not in token:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无效的外部回调签名凭证')
    b64, sig = token.split('.', 1)
    expected_sig = hmac.new(secret.encode('utf-8'), b64.encode('ascii'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调签名校验失败')
    padded = b64 + '=' * (-len(b64) % 4)
    try:
        payload = json.loads(base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8'))
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调载荷无法解析') from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调载荷格式无效')
    now_ts = int(time.time())
    exp = int(payload.get('e') or 0)
    if exp <= now_ts:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调凭证已过期')
    if str(payload.get('d') or '') != str(expected_drawer_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调空间不匹配')
    kind = str(payload.get('k') or '')
    action = str(payload.get('a') or '')
    if kind not in ('proposal_card', 'action_gate_card') or action not in ('approve', 'counter_propose', 'reject'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='外部回调类型或动作不在白名单内')
    return {
        'drawer_id': str(expected_drawer_id),
        'target_id': str(payload.get('t') or ''),
        'kind': kind,
        'action': action,
        'expires_at': exp,
    }


async def _claim_external_callback_once(token: str, *, expires_at: int) -> bool:
    digest = hashlib.sha256(token.encode('utf-8')).hexdigest()
    ttl = max(60, min(86400, expires_at - int(time.time()) + 60))
    try:
        redis_conn = get_redis_client()
        claimed = await redis_conn.set(f'collab:extcb:{digest}', '1', nx=True, ex=ttl)
        return bool(claimed)
    except Exception:  # noqa: BLE001
        pass
    now_ts = int(time.time())
    for k, exp_v in list(_USED_EXTERNAL_CALLBACKS.items()):
        if exp_v <= now_ts:
            _USED_EXTERNAL_CALLBACKS.pop(k, None)
    if digest in _USED_EXTERNAL_CALLBACKS:
        return False
    _USED_EXTERNAL_CALLBACKS[digest] = expires_at
    return True


@router.post(
    '/external-callback',
    response_model=ExternalCallbackOut,
    dependencies=[Depends(require_internal_service)],
)
async def handle_external_collab_callback(
    drawer_id: uuid.UUID,
    body: ExternalCallbackIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    secret = (get_settings().collab_external_callback_secret or '').strip()
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='未配置外部通道回调签名密钥（COLLAB_EXTERNAL_CALLBACK_SECRET）',
        )
    verified = _verify_external_callback_token(
        body.callback_token, secret=secret, expected_drawer_id=drawer_id
    )
    if not await _claim_external_callback_once(body.callback_token, expires_at=verified['expires_at']):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该外部回调已处理，禁止重放')
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        f'collab.external_callback.{verified["kind"]}',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    kind = verified['kind']
    action = verified['action']
    target_id = verified['target_id']
    applied = False
    if kind == 'proposal_card':
        try:
            proposal_uuid = uuid.UUID(target_id)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail='提案编号格式无效') from exc
        proposal = await decide_proposal(
            db,
            ctx=ctx,
            principal=principal,
            proposal_id=proposal_uuid,
            action=action,  # type: ignore[arg-type]
            counter_note=body.counter_note,
        )
        applied = proposal.status == 'approved'
        detail = f'已通过外部通道（{body.channel}）处理计划变更提案：{proposal.status}'
    else:
        if action == 'approve':
            room = await get_or_create_space_chat_room(db, drawer=ctx.drawer)
            msg = SpaceChatMessage(
                tenant_id=principal.tenant_id,
                room_id=room.id,
                drawer_id=ctx.drawer.id,
                sender_type='system',
                sender_user_id=None,
                sender_agent_token_id=principal.agent_token.id if principal.agent_token else None,
                msg_type='system_event',
                content_text=f'已通过外部通道确认高危动作（gate={target_id}）',
                payload_json={
                    'gate_id': target_id,
                    'source': 'external_channel',
                    'channel': body.channel,
                    'confirmed_by_user_id': str(principal.user.id),
                },
            )
            db.add(msg)
            applied = True
            detail = f'已通过外部通道（{body.channel}）确认执行高危动作'
        else:
            detail = f'已通过外部通道（{body.channel}）拒绝高危动作，未执行外部写入'
    await _audit(
        db,
        principal,
        ctx,
        action='collab.external_callback',
        target_type='drawer',
        target_id=ctx.drawer.id,
        detail={
            'source': 'external_channel',
            'channel': body.channel,
            'kind': kind,
            'target_id': target_id,
            'action': action,
            'applied': applied,
        },
    )
    await db.commit()
    return ExternalCallbackOut(
        kind=kind, target_id=target_id, action=action, applied=applied, detail=detail
    )


global_router = APIRouter(prefix='/collab', tags=['Collaborative Todos'])


@global_router.get('/my-todos')
async def list_my_collab_todos(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """Real-time SQL-ACL 4-group Todo Center aggregation across all accessible collab projects."""
    from datetime import datetime, timezone

    from sqlalchemy import or_

    from app.models.drawer import Drawer
    from app.services.search_service import compute_user_acl_filters

    acl_map = await compute_user_acl_filters(
        db, principal.user, agent=bool(principal.agent_token)
    )
    collab_acl = {
        did: acc
        for did, acc in acl_map.items()
        if acc.drawer.drawer_type == 'collab' and acc.drawer.status == 'active'
    }
    if not collab_acl:
        return {
            'assigned_to_me': [],
            'ai_drafts_waiting_me': [],
            'pending_collab_approvals': [],
            'completed_recent': [],
            'counts': {
                'assigned_to_me': 0,
                'ai_drafts_waiting_me': 0,
                'pending_collab_approvals': 0,
                'completed_recent': 0,
                'total_actionable': 0,
            },
        }
    drawer_ids = list(collab_acl.keys())
    drawer_map: dict[uuid.UUID, Drawer] = {did: acc.drawer for did, acc in collab_acl.items()}
    access_map = {
        did: await resolve_drawer_access(db, principal.user, d)
        for did, d in drawer_map.items()
    }
    uid = principal.user.id
    now = datetime.now(timezone.utc)

    goals = (
        await db.scalars(
            select(CollabGoal).where(
                CollabGoal.tenant_id == principal.tenant_id,
                CollabGoal.drawer_id.in_(drawer_ids),
            )
        )
    ).all()
    goal_map = {g.id: g for g in goals}

    assigned_task_ids = set(
        (
            await db.scalars(
                select(CollabTaskAssignee.task_id).where(
                    CollabTaskAssignee.tenant_id == principal.tenant_id,
                    CollabTaskAssignee.drawer_id.in_(drawer_ids),
                    CollabTaskAssignee.user_id == uid,
                )
            )
        ).all()
    )

    all_tasks = (
        await db.scalars(
            select(CollabTask).where(
                CollabTask.tenant_id == principal.tenant_id,
                CollabTask.drawer_id.in_(drawer_ids),
                or_(
                    CollabTask.assignee_user_id == uid,
                    CollabTask.id.in_(assigned_task_ids) if assigned_task_ids else False,
                    CollabTask.status == 'waiting_approval',
                    CollabTask.status == 'done',
                ),
            )
        )
    ).all()

    priority_rank = {'urgent': 0, 'high': 1, 'medium': 2, 'low': 3}

    def _task_item(t: CollabTask) -> dict:
        g = goal_map.get(t.goal_id)
        d = drawer_map[t.drawer_id]
        overdue = bool(t.due_at and t.due_at < now and t.status != 'done')
        return {
            'id': str(t.id),
            'drawer_id': str(t.drawer_id),
            'drawer_name': d.name,
            'goal_id': str(t.goal_id),
            'goal_title': g.title if g else '',
            'title': t.title,
            'step_code': t.step_code,
            'status': t.status,
            'priority': t.priority,
            'executor_kind': t.executor_kind,
            'output_format': t.output_format,
            'due_at': t.due_at,
            'is_overdue': overdue,
            'deliverable_note': t.deliverable_note,
            'deliverable_asset_id': str(t.deliverable_asset_id) if t.deliverable_asset_id else None,
            'progress_note': t.progress_note,
            'updated_at': t.updated_at,
        }

    assigned_to_me: list[dict] = []
    ai_drafts_waiting_me: list[dict] = []
    completed_recent: list[dict] = []

    for t in all_tasks:
        is_mine = t.assignee_user_id == uid or t.id in assigned_task_ids
        g = goal_map.get(t.goal_id)
        d = drawer_map[t.drawer_id]
        acc = access_map[t.drawer_id]
        can_review = (
            is_mine
            or (g is not None and g.owner_user_id == uid)
            or d.owner_user_id == uid
            or acc.allows('edit_any')
        )
        if t.status in ('todo', 'in_progress', 'blocked') and is_mine:
            assigned_to_me.append(_task_item(t))
        elif t.status == 'waiting_approval' and can_review:
            ai_drafts_waiting_me.append(_task_item(t))
        elif t.status == 'done' and (is_mine or (g is not None and g.owner_user_id == uid)):
            completed_recent.append({'kind': 'task', **_task_item(t)})

    assigned_to_me.sort(
        key=lambda x: (
            0 if x['is_overdue'] else 1,
            x['due_at'] or datetime.max.replace(tzinfo=timezone.utc),
            priority_rank.get(x['priority'], 9),
        )
    )
    ai_drafts_waiting_me.sort(key=lambda x: x['updated_at'], reverse=True)

    # Pending PlanChangeProposals & high-risk action gates
    proposals = (
        await db.scalars(
            select(PlanChangeProposal)
            .where(
                PlanChangeProposal.tenant_id == principal.tenant_id,
                PlanChangeProposal.drawer_id.in_(drawer_ids),
                PlanChangeProposal.status == 'pending',
                PlanChangeProposal.expires_at > now,
            )
            .order_by(PlanChangeProposal.created_at.desc())
            .limit(40)
        )
    ).all()
    pending_collab_approvals: list[dict] = []
    for p in proposals:
        acc = access_map[p.drawer_id]
        d = drawer_map[p.drawer_id]
        g = goal_map.get(p.goal_id)
        if acc.allows('edit_own') or d.owner_user_id == uid or (g is not None and g.owner_user_id == uid):
            pending_collab_approvals.append(
                {
                    'kind': 'plan_proposal',
                    'id': str(p.id),
                    'drawer_id': str(p.drawer_id),
                    'drawer_name': d.name,
                    'goal_id': str(p.goal_id),
                    'goal_title': g.title if g else '',
                    'title': p.summary or '计划变更提案待审批',
                    'changes_count': len(p.changes_json or []),
                    'expires_at': p.expires_at,
                    'created_at': p.created_at,
                }
            )

    gate_msgs = (
        await db.scalars(
            select(SpaceChatMessage)
            .where(
                SpaceChatMessage.tenant_id == principal.tenant_id,
                SpaceChatMessage.drawer_id.in_(drawer_ids),
                SpaceChatMessage.msg_type == 'action_gate_card',
            )
            .order_by(SpaceChatMessage.created_at.desc())
            .limit(30)
        )
    ).all()
    for gm in gate_msgs:
        payload = gm.payload_json if isinstance(gm.payload_json, dict) else {}
        if str(payload.get('status') or 'pending') != 'pending':
            continue
        acc = access_map[gm.drawer_id]
        d = drawer_map[gm.drawer_id]
        if acc.allows('edit_own') or d.owner_user_id == uid:
            pending_collab_approvals.append(
                {
                    'kind': 'action_gate',
                    'id': str(gm.id),
                    'drawer_id': str(gm.drawer_id),
                    'drawer_name': d.name,
                    'goal_id': str(payload.get('goal_id') or ''),
                    'goal_title': str(payload.get('goal_title') or ''),
                    'title': gm.content_text or str(payload.get('action_summary') or '高危外部动作待确认'),
                    'gate_id': str(payload.get('gate_id') or gm.id),
                    'created_at': gm.created_at,
                }
            )

    completed_recent.sort(key=lambda x: x['updated_at'], reverse=True)
    completed_recent = completed_recent[:25]

    counts = {
        'assigned_to_me': len(assigned_to_me),
        'ai_drafts_waiting_me': len(ai_drafts_waiting_me),
        'pending_collab_approvals': len(pending_collab_approvals),
        'completed_recent': len(completed_recent),
        'total_actionable': (
            len(assigned_to_me) + len(ai_drafts_waiting_me) + len(pending_collab_approvals)
        ),
    }
    return {
        'assigned_to_me': assigned_to_me,
        'ai_drafts_waiting_me': ai_drafts_waiting_me,
        'pending_collab_approvals': pending_collab_approvals,
        'completed_recent': completed_recent,
        'counts': counts,
    }
