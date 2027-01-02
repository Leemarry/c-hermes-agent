"""Agent Hub channel binding, Feishu/WeChat pairing, runtime token, and assignment routes."""
import hashlib
import json
import logging
import secrets
import uuid
from dataclasses import dataclass
from typing import Annotated, Awaitable, Callable
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import require_internal_service, require_super_admin_web, require_web_session
from app.core.config import get_settings
from app.core.security import decrypt_secret, encrypt_secret
from app.db.session import get_db
from app.models import (
    AgentAssignment, AgentChannelAccount, AgentToken,
    ChannelBinding, Drawer, ExternalIdentityLink, StewardMount, User,
)
from app.schemas.steward import FeishuCommand, FeishuResult, WeixinResult
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal, resolve_drawer_access

from app.api.routes.agents_hub_helpers import (
    ACTIVE_CHANNEL_STATUSES,
    AssignmentWrite,
    CHANNEL_PLATFORMS,
    RESERVING_CHANNEL_ACTIONS,
    _assignment_for,
    _err,
    _now,
    _parse_json_model,
    _serialize_assignment,
)
from app.api.routes.agents_hub_models_routes import (
    _hub_get_mount,
    _hub_get_tenant,
)

router = APIRouter(tags=['Agents Hub'])
logger = logging.getLogger(__name__)
DB = Annotated[AsyncSession, Depends(get_db)]
Web = Annotated[AuthPrincipal, Depends(require_web_session)]
Svc = Annotated[None, Depends(require_internal_service)]
async def _upsert_dm_pairing(
    db: AsyncSession, *, tenant_id: uuid.UUID, user: User, mount: StewardMount, platform: str,
    ext_user_id: str, ext_chat_id: str, display_suffix: str, platform_label: str, conflict_msg: str,
    on_conflict: Callable[[], Awaitable[None]] | None = None,
) -> int:
    now = _now()
    link = await db.scalar(select(ExternalIdentityLink).where(ExternalIdentityLink.tenant_id == tenant_id, ExternalIdentityLink.platform == platform, ExternalIdentityLink.external_user_id == ext_user_id))
    if link is not None and link.user_id != user.id:
        if on_conflict:
            await on_conflict()
        raise _err(409, f'该{platform_label}账号已绑定其他用户，请先解绑后再试')
    if link is None:
        link = ExternalIdentityLink(tenant_id=tenant_id, user_id=user.id, platform=platform, external_user_id=ext_user_id, verified_at=now)
        db.add(link)
        await db.flush()
    else:
        link.verified_at = now
    if await _assignment_for(db, tenant_id, mount.id, user.id) is None:
        db.add(AgentAssignment(tenant_id=tenant_id, mount_id=mount.id, user_id=user.id, role='owner'))
    active_drawers = (await db.scalars(select(Drawer).where(Drawer.tenant_id == tenant_id, Drawer.status == 'active', Drawer.ai_privacy_mode != 'disabled'))).all()
    acc_ids = [str(d.id) for d in active_drawers if (acc := await resolve_drawer_access(db, user, d)).has_access and not acc.via_audit_ticket]
    owner_mode = 'self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward'
    binding = await db.scalar(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.platform == platform, ChannelBinding.external_chat_id == ext_chat_id))
    if binding is not None:
        if binding.external_identity_link_id != link.id:
            if on_conflict:
                await on_conflict()
            raise _err(409, conflict_msg)
        responders = list(binding.responder_mount_ids_json or [])
        if str(mount.id) not in responders:
            responders.append(str(mount.id))
        binding.owner_mode, binding.responder_mount_ids_json, binding.enabled = owner_mode, responders, True
        binding.bound_drawer_ids_json = list(dict.fromkeys([*(binding.bound_drawer_ids_json or []), *acc_ids]))
        if binding.primary_broadcaster_mount_id is None:
            binding.primary_broadcaster_mount_id = mount.id
    else:
        db.add(ChannelBinding(tenant_id=tenant_id, platform=platform, external_chat_id=ext_chat_id, external_identity_link_id=link.id, display_name=f'{user.display_name} {display_suffix}'[:120], bound_drawer_ids_json=acc_ids, owner_mode=owner_mode, primary_broadcaster_mount_id=mount.id, responder_mount_ids_json=[str(mount.id)], max_agent_hops=2, realtime_broadcast_enabled=False, allow_ingest_files=True, enabled=True))
    return len(acc_ids)


@router.get('/internal/runtime-token/{mount_id}')
async def internal_runtime_token(mount_id: uuid.UUID, response: Response, db: DB, _svc: Svc) -> dict:
    """Internal-only: resolve the mount's service token for the multi-mount Feishu bridge."""
    mount = await db.scalar(select(StewardMount).where(StewardMount.id == mount_id, StewardMount.deleted_at.is_(None)))
    if mount is None:
        raise _err(404, 'Agent 不存在')
    if mount.status != 'active':
        raise _err(409, '该助手已停用')
    token = await db.scalar(select(AgentToken).where(AgentToken.id == mount.service_agent_token_id, AgentToken.tenant_id == mount.tenant_id))
    if token is None or not token.is_active:
        raise _err(403, '该助手的专用 Token 已失效')
    if token.expires_at is not None and token.expires_at <= _now():
        raise _err(403, '该助手的专用 Token 已过期')
    if not token.token_secret_encrypted:
        raise _err(409, '该助手的运行时令牌不可用，请重新创建助手')
    try:
        raw = decrypt_secret(token.token_secret_encrypted)
    except Exception:
        raise _err(409, '该助手的加密凭据无法解密，请重新创建助手') from None
    if not raw or hashlib.sha256(raw.encode('utf-8')).hexdigest() != token.token_hash:
        raise _err(409, '该助手的运行时令牌不可用，请删除后重新创建助手')
    response.headers['Cache-Control'], response.headers['Pragma'] = 'no-store', 'no-cache'
    return {'mount_id': str(mount.id), 'tenant_id': str(mount.tenant_id), 'token_hash': token.token_hash, 'agent_type': token.agent_type, 'runtime_token': raw}


@router.post('/{mount_id}/feishu/pair-code')
async def create_feishu_pair_code(mount_id: uuid.UUID, request: Request, response: Response, db: DB, principal: Web) -> dict:
    """Create a 5-minute one-time 6-digit code so the mount owner can claim Feishu DM without OAuth."""
    from app.services.event_service import get_redis_client
    mount = await _hub_get_mount(db, principal, mount_id, manage=True)
    if mount.status != 'active':
        raise _err(409, '该助手已停用，无法生成配对码')
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if token is None or not token.is_active:
        raise _err(403, '该助手的专用 Token 已失效')
    if token.user_id != principal.user.id:
        raise _err(403, '仅该助手拥有者本人可生成私聊配对码；其他员工请创建自己的助手或等待管理员在「管理后台 → 通道与日志」授权')
    code = f'{secrets.randbelow(1_000_000):06d}'
    digest = hashlib.sha256(f'{mount.id}:{code}'.encode('utf-8')).hexdigest()
    await get_redis_client().set(f'feishu_pair:{digest}', json.dumps({'tenant_id': str(principal.tenant_id), 'mount_id': str(mount.id), 'user_id': str(principal.user.id)}), ex=300)
    await record_audit(db, action='agent_hub.feishu_pair_code_create', target_type='steward_mount', target_id=mount.id, tenant_id=principal.tenant_id, actor_user_id=principal.user.id, detail_json={'expires_in': 300}, ip_address=request.client.host if request.client else '')
    await db.commit()
    response.headers['Cache-Control'] = 'no-store'
    return {'code': code, 'command': f'/bind {code}', 'expires_in': 300}


@router.post('/internal/feishu-pair')
async def internal_feishu_pair(request: Request, db: DB, _svc: Svc) -> dict:
    """Internal-only: consume a 6-digit pairing code and bind the sender's Feishu DM to the owner."""
    from app.services.event_service import get_redis_client
    raw_body = await request.body()
    if len(raw_body) > 4096:
        raise _err(422, '请求参数不合法')
    try:
        body = json.loads(raw_body or b'{}')
        mount_id = uuid.UUID(str(body.get('mount_id') or ''))
        code = str(body.get('code') or '').strip()
        ext_user_id = str(body.get('external_user_id') or '').strip()
        ext_chat_id = str(body.get('external_chat_id') or '').strip()
    except (ValueError, TypeError, AttributeError):
        raise _err(422, '配对参数不合法') from None
    if not code.isdigit() or len(code) != 6 or any(not v or len(v) > 255 or any(ch.isspace() for ch in v) for v in (ext_user_id, ext_chat_id)):
        raise _err(422, '配对参数格式不合法')
    redis = get_redis_client()
    fail_key = f'feishu_pair_fail:{mount_id}:{ext_user_id}'
    if int(await redis.get(fail_key) or 0) >= 5:
        raise _err(429, '错误尝试次数过多，请 5 分钟后再试')
    raw_state = await redis.getdel(f"feishu_pair:{hashlib.sha256(f'{mount_id}:{code}'.encode('utf-8')).hexdigest()}")
    if not raw_state:
        if await redis.incr(fail_key) == 1:
            await redis.expire(fail_key, 300)
        raise _err(400, '配对码无效或已过期，请在网页「我的助手 → 飞书机器人」重新生成')
    state = json.loads(raw_state)
    tenant_id, user_id = uuid.UUID(state['tenant_id']), uuid.UUID(state['user_id'])
    if str(mount_id) != state.get('mount_id'):
        raise _err(400, '配对码与当前助手不匹配')
    mount = await db.scalar(select(StewardMount).where(StewardMount.id == mount_id, StewardMount.tenant_id == tenant_id, StewardMount.deleted_at.is_(None)))
    user = await db.scalar(select(User).where(User.id == user_id, User.tenant_id == tenant_id, User.status == 'active'))
    if mount is None or mount.status != 'active' or user is None:
        raise _err(403, '助手或账号已停用')
    if 'dm' not in (mount.entry_modes_json or ['dm', 'group']):
        raise _err(409, '该助手已关闭私聊入口，请先开启私聊后再配对')
    token = await db.scalar(select(AgentToken).where(AgentToken.id == mount.service_agent_token_id, AgentToken.tenant_id == tenant_id, AgentToken.is_active.is_(True)))
    if token is None or token.user_id != user.id:
        raise _err(403, '助手凭证校验失败')
    count = await _upsert_dm_pairing(
        db, tenant_id=tenant_id, user=user, mount=mount, platform='feishu_dm',
        ext_user_id=ext_user_id, ext_chat_id=ext_chat_id, display_suffix='飞书私聊', platform_label='飞书',
        conflict_msg='该飞书私聊已绑定其他身份，请联系管理员在「管理后台 → 通道与日志」处理',
    )
    await redis.delete(fail_key)
    await record_audit(db, action='agent_hub.feishu_pair_confirm', target_type='steward_mount', target_id=mount.id, tenant_id=tenant_id, actor_user_id=user.id, agent_token_id=token.id, detail_json={'platform': 'feishu_dm', 'external_chat_id': ext_chat_id, 'drawers_count': count}, ip_address=request.client.host if request.client else '')
    await db.commit()
    return {'status': 'paired', 'user_name': user.display_name, 'mount_name': mount.name, 'drawers_count': count}




async def _get_target_user(db: AsyncSession, tenant_id: uuid.UUID, user_id: uuid.UUID) -> User:
    user = await db.scalar(select(User).where(User.tenant_id == tenant_id, User.id == user_id))
    if user is None or user.status != 'active':
        raise _err(404, '员工不存在或已停用')
    return user


@router.post('/{mount_id}/assignments', status_code=status.HTTP_201_CREATED)
async def add_assignment(mount_id: uuid.UUID, body: AssignmentWrite, db: DB, principal: Web) -> dict:
    require_super_admin_web(principal)
    mount = await _hub_get_mount(db, principal, mount_id, manage=True, lock=True)
    await _get_target_user(db, principal.tenant_id, body.user_id)
    if await _assignment_for(db, principal.tenant_id, mount.id, body.user_id) is not None:
        raise _err(409, '该员工已分配此 Agent')
    assignment = AgentAssignment(tenant_id=principal.tenant_id, mount_id=mount.id, user_id=body.user_id, role=body.role, assigned_by=principal.user.id)
    db.add(assignment)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise _err(409, '该员工已分配此 Agent') from None
    await record_audit(db, action='agent_hub.assignment_add', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'assignment_id': str(assignment.id), 'user_id': str(body.user_id), 'role': body.role}, ip_address=principal.ip_address)
    await db.commit()
    return _serialize_assignment(assignment)


async def _remove_assignment_impl(db: AsyncSession, principal: AuthPrincipal, mount_id: uuid.UUID, user_id: uuid.UUID) -> None:
    require_super_admin_web(principal)
    mount = await _hub_get_mount(db, principal, mount_id, manage=True, lock=True)
    assignment = await db.scalar(select(AgentAssignment).where(AgentAssignment.tenant_id == principal.tenant_id, AgentAssignment.mount_id == mount.id, AgentAssignment.user_id == user_id).with_for_update())
    if assignment is None:
        raise _err(404, '分配记录不存在')
    role = assignment.role
    await db.delete(assignment)
    await record_audit(db, action='agent_hub.assignment_remove', target_type='steward_mount', target_id=mount.id, actor_user_id=principal.user.id, tenant_id=principal.tenant_id, detail_json={'user_id': str(user_id), 'role': role}, ip_address=principal.ip_address)
    await db.commit()


@router.delete('/{mount_id}/assignments', status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment(mount_id: uuid.UUID, request: Request, db: DB, principal: Web, user_id: uuid.UUID | None = Query(default=None)) -> None:
    body_user_id: uuid.UUID | None = None
    raw_body = await request.body()
    if raw_body.strip():
        try:
            parsed = json.loads(raw_body)
            uid_raw = parsed.get('user_id') or parsed.get('employee_id') if isinstance(parsed, dict) else None
            if not uid_raw:
                raise ValueError
            body_user_id = uuid.UUID(str(uid_raw))
        except (ValueError, TypeError):
            raise _err(422, '请提供员工 ID') from None
    target_user_id = user_id or body_user_id
    if target_user_id is None:
        raise _err(422, '请提供员工 ID')
    await _remove_assignment_impl(db, principal, mount_id, target_user_id)


@router.delete('/{mount_id}/assignments/{user_id}', status_code=status.HTTP_204_NO_CONTENT)
async def remove_assignment_by_path(mount_id: uuid.UUID, user_id: uuid.UUID, db: DB, principal: Web) -> None:
    await _remove_assignment_impl(db, principal, mount_id, user_id)


def _normalize_platform(raw: str) -> str:
    platform = CHANNEL_PLATFORMS.get(raw.strip().lower())
    if platform is None:
        raise _err(400, '当前仅支持飞书机器人通道')
    return platform


def _ensure_token_usable(token: AgentToken) -> None:
    if not token.is_active:
        raise _err(400, 'Agent Token 已停用')
    if token.expires_at is not None and token.expires_at <= _now():
        raise _err(400, 'Agent Token 已过期')


async def _ensure_channel_quota(db: AsyncSession, tenant_id: uuid.UUID, *, exclude_account_id: uuid.UUID | None = None) -> None:
    tenant = await _hub_get_tenant(db, tenant_id, lock=True)
    stmt = select(func.count()).select_from(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.status.in_(ACTIVE_CHANNEL_STATUSES))
    if exclude_account_id is not None:
        stmt = stmt.where(AgentChannelAccount.id != exclude_account_id)
    if (await db.scalar(stmt) or 0) >= tenant.max_channel_accounts:
        raise _err(400, '租户通道账号配额已满')


@dataclass(frozen=True)
class _ChannelReservation:
    tenant_id: uuid.UUID
    account_id: uuid.UUID
    created: bool = False
    reserved: bool = False
    previous_status: str | None = None

    @property
    def needs_release(self) -> bool:
        return self.created or self.reserved


async def _reserve_channel_slot(db: AsyncSession, *, tenant_id: uuid.UUID, mount_id: uuid.UUID, platform: str) -> _ChannelReservation:
    """Serialize channel slot allocation per tenant and commit before external I/O."""
    try:
        tenant = await _hub_get_tenant(db, tenant_id, lock=True)
    except HTTPException:
        await db.rollback()
        raise
    row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_id, AgentChannelAccount.platform == platform).with_for_update().execution_options(populate_existing=True))
    if row is not None and row.status in ACTIVE_CHANNEL_STATUSES:
        account_id = row.id
        await db.commit()
        return _ChannelReservation(tenant_id=tenant_id, account_id=account_id)
    active = await db.scalar(select(func.count()).select_from(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.status.in_(ACTIVE_CHANNEL_STATUSES))) or 0
    if active >= tenant.max_channel_accounts:
        await db.rollback()
        raise _err(400, '租户通道账号配额已满')
    created, previous_status = row is None, None if row is None else row.status
    if row is None:
        row = AgentChannelAccount(tenant_id=tenant_id, mount_id=mount_id, platform=platform, account_label='', external_app_id=None, bot_open_id=None, credentials_encrypted='', status='pending')
        db.add(row)
    else:
        row.status = 'pending'
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise _err(409, '关联状态已变化，请重新打开机器人设置') from None
    account_id = row.id
    await db.commit()
    return _ChannelReservation(tenant_id=tenant_id, account_id=account_id, created=created, reserved=True, previous_status=previous_status)


async def _release_channel_reservation(db: AsyncSession, reservation: _ChannelReservation | None) -> None:
    if reservation is None or not reservation.needs_release:
        return
    try:
        row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == reservation.tenant_id, AgentChannelAccount.id == reservation.account_id).with_for_update().execution_options(populate_existing=True))
        if row is None or row.status != 'pending':
            await db.rollback()
            return
        if reservation.created:
            await db.delete(row)
        else:
            row.status = reservation.previous_status or 'unconfigured'
        await db.commit()
    except Exception:
        await db.rollback()
        logger.warning('Failed to release channel reservation', exc_info=True)


def _desired_channel_status(command: FeishuCommand, output: FeishuResult) -> str:
    if command.action == 'unlink':
        return 'unconfigured'
    result = {'linked': 'connected', 'waiting': 'pending', 'ready': 'pending', 'idle': 'unconfigured'}[output.state]
    if command.action == 'verify' and command.app_secret is not None and output.state == 'idle':
        return 'pending'
    return 'unconfigured' if command.action == 'cancel' and output.state != 'linked' else result


@router.post('/{mount_id}/channels/{platform}/bind')
async def bind_channel(mount_id: uuid.UUID, platform: str, request: Request, response: Response, db: DB, principal: Web) -> FeishuResult | WeixinResult:
    normalized_platform = _normalize_platform(platform)
    mount = await _hub_get_mount(db, principal, mount_id, manage=True)
    command: FeishuCommand = await _parse_json_model(request, FeishuCommand, '请检查飞书操作、应用凭据或扫码会话', max_bytes=100000)
    token = await db.scalar(select(AgentToken).where(AgentToken.tenant_id == principal.tenant_id, AgentToken.id == mount.service_agent_token_id))
    if token is None or (token.user_id != principal.user.id and principal.user.global_role != 'super_admin'):
        raise _err(403, '只能管理与本人专用 Token 绑定的 Agent 通道')
    if command.action not in ('status', 'unlink', 'cancel'):
        _ensure_token_usable(token)
    if command.action in RESERVING_CHANNEL_ACTIONS and not token.token_secret_encrypted:
        raise _err(400, '该助手的运行时令牌不可用，请删除后重新创建助手再绑定飞书')
    config = get_settings()
    if len(config.internal_service_token) < 32:
        raise _err(503, '请配置 INTERNAL_SERVICE_TOKEN 并启动 hermes-agent 服务')
    payload = command.model_dump(mode='json', exclude_none=True)
    if command.app_secret:
        payload['app_secret'] = command.app_secret.get_secret_value()
    tenant_id, mount_uuid, token_uuid, actor_id, actor_ip = principal.tenant_id, mount.id, token.id, principal.user.id, principal.ip_address
    headers = {'X-Service-Token': config.internal_service_token, 'X-Mount-ID': str(mount_uuid), 'X-Token-Hash': token.token_hash}
    reservation = await _reserve_channel_slot(db, tenant_id=tenant_id, mount_id=mount_uuid, platform=normalized_platform) if command.action in RESERVING_CHANNEL_ACTIONS else None
    if reservation is None:
        await db.commit()
    try:
        try:
            target_path = '/manage/weixin' if normalized_platform == 'weixin' else '/manage'
            async with httpx.AsyncClient(timeout=35, trust_env=False) as client:
                result = await client.post(config.effective_hermes_url + target_path, headers=headers, json=payload)
            if result.status_code != 200:
                messages = {401: '请核对两个服务的 INTERNAL_SERVICE_TOKEN', 403: '此 Hermes 服务的专用 Token 与当前挂载不匹配', 409: '关联状态已变化，请重新打开设置', 410: '二维码或确认会话已失效，请重新开始', 422: '平台未能验证机器人，请检查应用凭据、机器人能力和发布状态', 424: '无法读取群列表，请检查群信息权限和应用发布状态后刷新'}
                raise _err(502, messages.get(result.status_code, '通道服务暂不可用，请稍后重试'))
            output = (WeixinResult if normalized_platform == 'weixin' else FeishuResult).model_validate(result.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning('hermes-agent call failed platform=%s action=%s err=%s', normalized_platform, command.action, type(exc).__name__)
            raise _err(502, '无法连接 hermes-agent 服务，请检查配置') from None
    except Exception:
        await _release_channel_reservation(db, reservation)
        raise
    desired_status = _desired_channel_status(command, output)
    existing = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_uuid, AgentChannelAccount.platform == normalized_platform))
    should_write = existing is not None or output.state in ('waiting', 'ready', 'linked') or (command.action == 'verify' and command.app_secret is not None)
    channel_status = desired_status
    dup_msg = '该微信账号已绑定其他助手' if normalized_platform == 'weixin' else '该飞书应用已绑定其他助手'
    try:
        if should_write:
            await _hub_get_tenant(db, tenant_id, lock=True)
            row = await db.scalar(select(AgentChannelAccount).where(AgentChannelAccount.tenant_id == tenant_id, AgentChannelAccount.mount_id == mount_uuid, AgentChannelAccount.platform == normalized_platform).with_for_update().execution_options(populate_existing=True))
            if reservation is not None and reservation.created and desired_status == 'unconfigured':
                if row is not None:
                    await db.delete(row)
                channel_status = 'unconfigured'
            else:
                if (row is None or row.status == 'unconfigured') and desired_status != 'unconfigured':
                    await _ensure_channel_quota(db, tenant_id, exclude_account_id=row.id if row else None)
                if row is None:
                    row = AgentChannelAccount(tenant_id=tenant_id, mount_id=mount_uuid, platform=normalized_platform, account_label='', external_app_id=None, bot_open_id=None, credentials_encrypted='', status='unconfigured')
                    db.add(row)
                if desired_status == 'unconfigured':
                    row.status, row.external_app_id, row.bot_open_id, row.credentials_encrypted, row.last_error, row.account_label = 'unconfigured', None, None, '', None, ''
                else:
                    row.status = desired_status
                    if command.action == 'verify' and command.app_secret is not None:
                        row.credentials_encrypted = encrypt_secret(json.dumps({'app_id': command.app_id or '', 'app_secret': command.app_secret.get_secret_value()}, separators=(',', ':')))
                        if output.app_id or command.app_id:
                            row.external_app_id = output.app_id or command.app_id
                    else:
                        if output.app_id or command.app_id:
                            row.external_app_id = output.app_id or command.app_id
                        if not row.credentials_encrypted and row.external_app_id:
                            row.credentials_encrypted = encrypt_secret(json.dumps({'app_id': row.external_app_id}, separators=(',', ':')))
                    if output.bot_name:
                        row.account_label = output.bot_name[:120]
                    elif output.app_id and not row.account_label:
                        row.account_label = output.app_id[:120]
                    row.last_error = None
                    if output.online:
                        row.last_heartbeat_at = _now()
                try:
                    await db.flush()
                except IntegrityError:
                    raise _err(409, dup_msg) from None
                channel_status = row.status
        if normalized_platform == 'weixin' and command.action == 'unlink':
            for b in (await db.scalars(select(ChannelBinding).where(ChannelBinding.tenant_id == tenant_id, ChannelBinding.platform == 'weixin_dm', ChannelBinding.enabled.is_(True)))).all():
                responders = [str(m) for m in (b.responder_mount_ids_json or []) if str(m) != str(mount_uuid)]
                if len(responders) != len(b.responder_mount_ids_json or []) or b.primary_broadcaster_mount_id == mount_uuid:
                    b.responder_mount_ids_json = responders
                    if b.primary_broadcaster_mount_id == mount_uuid:
                        b.primary_broadcaster_mount_id = uuid.UUID(responders[0]) if responders else None
                    if not responders and b.primary_broadcaster_mount_id is None:
                        b.enabled = False
        ext_wx_user = getattr(output, 'external_user_id', None) if normalized_platform == 'weixin' else None
        if command.action == 'confirm' and output.state == 'linked' and ext_wx_user:
            owner_user = await db.scalar(select(User).where(User.id == principal.user.id, User.tenant_id == tenant_id, User.status == 'active'))
            if owner_user is not None:
                async def _unlink_wx() -> None:
                    try:
                        async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                            await client.post(config.effective_hermes_url + '/manage/weixin', headers=headers, json={'action': 'unlink'})
                    except httpx.HTTPError:
                        pass
                await _upsert_dm_pairing(
                    db, tenant_id=tenant_id, user=owner_user, mount=mount, platform='weixin_dm',
                    ext_user_id=ext_wx_user, ext_chat_id=ext_wx_user, display_suffix='个人微信', platform_label='微信',
                    conflict_msg='该微信私聊已绑定其他身份，请联系管理员在「管理后台 → 通道与日志」处理', on_conflict=_unlink_wx,
                )
        if command.action not in ('status', 'poll'):
            await record_audit(db, action=f'agent_hub.channel_{command.action}', target_type='steward_mount', target_id=mount_uuid, actor_user_id=actor_id, tenant_id=tenant_id, agent_token_id=token_uuid, detail_json={'platform': normalized_platform, 'feishu_state': output.state, 'channel_status': channel_status}, ip_address=actor_ip)
        await db.commit()
    except HTTPException:
        await db.rollback()
        await _release_channel_reservation(db, reservation)
        raise
    except IntegrityError:
        await db.rollback()
        await _release_channel_reservation(db, reservation)
        raise _err(409, dup_msg) from None
    except Exception:
        await db.rollback()
        await _release_channel_reservation(db, reservation)
        raise
    response.headers['Cache-Control'] = 'no-store'
    return output
