"""Desktop worker device pairing, policy redlines, revocation, and double-signature audit support (Doc 32 Phase 3)."""
from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, get_db
from app.core.auth_modes import AuthMode
from app.models.org import User
from app.models.registry import DesktopWorkerDevice
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/desktop-bridge', tags=['Desktop Bridge'])

DEFAULT_ALLOWED_CMD_PREFIXES = ['git status', 'git diff', 'python', 'node', 'npm']


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_device_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def enforce_desktop_policy_redlines(
    *,
    workspace_mode: str,
    require_confirm_write: bool,
    require_confirm_exec: bool,
    allowed_command_prefixes: list[str] | None = None,
) -> dict[str, Any]:
    """Security-Exceeding Redline:
    NEVER allow full-disk access or auto-approved file writes / shell commands.
    """
    if workspace_mode != 'single_dir_whitelist':
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='安全红线：桌面端默认且仅允许单目录白名单模式，禁止开启全盘访问',
        )
    if not require_confirm_write:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='安全红线：写本地文件必须弹出原生确认窗，禁止默认自动放行',
        )
    if not require_confirm_exec:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail='安全红线：终端命令执行必须弹出原生确认窗，禁止默认自动放行',
        )
    prefixes = [
        str(p).strip()
        for p in (allowed_command_prefixes if allowed_command_prefixes is not None else DEFAULT_ALLOWED_CMD_PREFIXES)
        if str(p).strip()
    ][:20]
    return {
        'workspace_mode': 'single_dir_whitelist',
        'require_confirm_write': True,
        'require_confirm_exec': True,
        'allowed_command_prefixes': prefixes,
    }


def _serialize_device(device: DesktopWorkerDevice) -> dict[str, Any]:
    policy = dict(device.policy_json or {})
    return {
        'id': str(device.id),
        'user_id': str(device.user_id),
        'device_name': device.device_name,
        'device_fingerprint': device.device_fingerprint,
        'platform': device.platform,
        'app_version': device.app_version,
        'allowed_root_label': device.allowed_root_label,
        'policy': {
            'workspace_mode': policy.get('workspace_mode', 'single_dir_whitelist'),
            'require_confirm_write': bool(policy.get('require_confirm_write', True)),
            'require_confirm_exec': bool(policy.get('require_confirm_exec', True)),
            'allowed_command_prefixes': list(policy.get('allowed_command_prefixes') or DEFAULT_ALLOWED_CMD_PREFIXES),
        },
        'status': device.status,
        'last_seen_at': device.last_seen_at.isoformat() if device.last_seen_at else None,
        'revoked_at': device.revoked_at.isoformat() if device.revoked_at else None,
        'created_at': device.created_at.isoformat() if device.created_at else None,
    }


class PairDesktopDeviceRequest(BaseModel):
    device_name: str = Field(min_length=1, max_length=120)
    device_fingerprint: str = Field(default='', max_length=128)
    platform: Literal['windows', 'macos', 'linux'] = 'windows'
    app_version: str = Field(default='3.0.0', max_length=32)
    allowed_root_label: str = Field(default='', max_length=255)
    workspace_mode: str = Field(default='single_dir_whitelist', max_length=40)
    require_confirm_write: bool = True
    require_confirm_exec: bool = True
    allowed_command_prefixes: list[str] | None = None


class UpdateDesktopPolicyRequest(BaseModel):
    device_name: str | None = Field(default=None, min_length=1, max_length=120)
    allowed_root_label: str | None = Field(default=None, max_length=255)
    workspace_mode: str = Field(default='single_dir_whitelist', max_length=40)
    require_confirm_write: bool = True
    require_confirm_exec: bool = True
    allowed_command_prefixes: list[str] | None = None


def _require_web_user(principal: AuthPrincipal) -> None:
    if principal.auth_mode != AuthMode.WEB_SESSION.value:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail='桌面端设备配对与策略调整仅允许本人在 Web 会话内操作',
        )


@router.get('/devices')
async def list_my_desktop_devices(
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.execute(
            select(DesktopWorkerDevice)
            .where(
                DesktopWorkerDevice.tenant_id == principal.tenant_id,
                DesktopWorkerDevice.user_id == principal.user.id,
            )
            .order_by(DesktopWorkerDevice.created_at.desc())
        )
    ).scalars().all()
    return {'devices': [_serialize_device(d) for d in rows]}


@router.post('/devices/pair', status_code=status.HTTP_201_CREATED)
async def pair_desktop_device(
    body: PairDesktopDeviceRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    _require_web_user(principal)
    policy = enforce_desktop_policy_redlines(
        workspace_mode=body.workspace_mode,
        require_confirm_write=body.require_confirm_write,
        require_confirm_exec=body.require_confirm_exec,
        allowed_command_prefixes=body.allowed_command_prefixes,
    )
    raw_token = f'dh_desk_{secrets.token_urlsafe(32)}'
    device = DesktopWorkerDevice(
        tenant_id=principal.tenant_id,
        user_id=principal.user.id,
        device_name=body.device_name.strip(),
        device_fingerprint=body.device_fingerprint.strip(),
        platform=body.platform,
        app_version=body.app_version.strip() or '3.0.0',
        allowed_root_label=body.allowed_root_label.strip(),
        policy_json=policy,
        bridge_token_hash=hash_device_token(raw_token),
        status='active',
    )
    db.add(device)
    await db.flush()
    await record_audit(
        db,
        action='desktop_device.paired',
        target_type='desktop_worker_device',
        target_id=device.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        detail_json={
            'desktop_device_id': str(device.id),
            'device_name': device.device_name,
            'platform': device.platform,
            'workspace_mode': policy['workspace_mode'],
            'require_confirm_write': True,
            'require_confirm_exec': True,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {
        'device': _serialize_device(device),
        'device_token': raw_token,
        'token_notice': '该设备令牌仅展示一次，请仅保存到本机桌面客户端，切勿粘贴进聊天或代码仓库。',
    }


@router.patch('/devices/{device_id}/policy')
async def update_desktop_device_policy(
    device_id: uuid.UUID,
    body: UpdateDesktopPolicyRequest,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    _require_web_user(principal)
    device = await db.scalar(
        select(DesktopWorkerDevice).where(
            DesktopWorkerDevice.tenant_id == principal.tenant_id,
            DesktopWorkerDevice.user_id == principal.user.id,
            DesktopWorkerDevice.id == device_id,
        )
    )
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到该桌面设备')
    if device.status != 'active':
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='该桌面设备已吊销，请重新配对')
    policy = enforce_desktop_policy_redlines(
        workspace_mode=body.workspace_mode,
        require_confirm_write=body.require_confirm_write,
        require_confirm_exec=body.require_confirm_exec,
        allowed_command_prefixes=body.allowed_command_prefixes,
    )
    if body.device_name is not None:
        device.device_name = body.device_name.strip()
    if body.allowed_root_label is not None:
        device.allowed_root_label = body.allowed_root_label.strip()
    device.policy_json = policy
    device.updated_at = utcnow()
    await record_audit(
        db,
        action='desktop_device.policy_updated',
        target_type='desktop_worker_device',
        target_id=device.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        detail_json={
            'desktop_device_id': str(device.id),
            'allowed_root_label': device.allowed_root_label,
            'workspace_mode': policy['workspace_mode'],
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'device': _serialize_device(device)}


@router.post('/devices/{device_id}/revoke')
async def revoke_desktop_device(
    device_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    _require_web_user(principal)
    device = await db.scalar(
        select(DesktopWorkerDevice).where(
            DesktopWorkerDevice.tenant_id == principal.tenant_id,
            DesktopWorkerDevice.user_id == principal.user.id,
            DesktopWorkerDevice.id == device_id,
        )
    )
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到该桌面设备')
    now = utcnow()
    device.status = 'revoked'
    device.revoked_at = now
    device.updated_at = now
    await record_audit(
        db,
        action='desktop_device.revoked',
        target_type='desktop_worker_device',
        target_id=device.id,
        actor_user_id=principal.user.id,
        auth_mode=principal.auth_mode,
        detail_json={'desktop_device_id': str(device.id), 'device_name': device.device_name},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'device': _serialize_device(device)}


async def verify_desktop_device_token(db: AsyncSession, raw_token: str) -> tuple[DesktopWorkerDevice, User]:
    """Fail-closed verification of outbound desktop worker token + user active status."""
    cleaned = (raw_token or '').strip()
    if not cleaned.startswith('dh_desk_') or len(cleaned) < 20:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无效的桌面设备令牌')
    token_hash = hash_device_token(cleaned)
    device = await db.scalar(
        select(DesktopWorkerDevice).where(DesktopWorkerDevice.bridge_token_hash == token_hash)
    )
    if not device or device.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='桌面设备未绑定或已被吊销')
    user = await db.scalar(
        select(User).where(User.id == device.user_id, User.tenant_id == device.tenant_id)
    )
    if not user or user.status != 'active':
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='所属员工账号已停用，桌面桥接已自动失效')
    device.last_seen_at = utcnow()
    return device, user
