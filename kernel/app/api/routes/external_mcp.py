"""External MCP server registration, SSRF-guarded probing, and delegation-pruned tool discovery."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal, require_web_session, resolve_act_as_principal
from app.core.platform_limits import default_limit
from app.core.net_guard import validate_host_resolution
from app.core.security import decrypt_secret, encrypt_secret, mask_secret
from app.db.session import get_db
from app.models.drawer import Drawer
from app.models.registry import ExternalMcpServer
from app.models.steward import AgentAssignment, StewardMount
from app.models.wiki_and_ai import AgentDelegationGrant
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.audit_service import record_audit
from app.services.permission_service import AuthPrincipal

router = APIRouter(prefix='/external-mcp', tags=['External MCP Governance'])

ALLOWED_TRANSPORTS = ('streamable_http', 'sse')
ALLOWED_AUTH_TYPES = ('none', 'bearer', 'api_key_header')
MAX_DISCOVERED_TOOLS = default_limit('max_discovered_mcp_tools')


class ExternalMcpServerCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    owner_scope: Literal['user_personal', 'org_shared'] = 'user_personal'
    endpoint_url: str = Field(..., min_length=8, max_length=512)
    transport: Literal['streamable_http', 'sse'] = 'streamable_http'
    auth_type: Literal['none', 'bearer', 'api_key_header'] = 'none'
    auth_header_name: str = Field(default='Authorization', min_length=1, max_length=64)
    credential: SecretStr | None = None
    required_scope: str = Field(default='mcp:external:call', min_length=1, max_length=64)
    allowed_tool_names: list[str] = Field(default_factory=list, max_length=64)
    is_enabled: bool = True


class ExternalMcpServerUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    endpoint_url: str | None = Field(default=None, min_length=8, max_length=512)
    transport: Literal['streamable_http', 'sse'] | None = None
    auth_type: Literal['none', 'bearer', 'api_key_header'] | None = None
    auth_header_name: str | None = Field(default=None, min_length=1, max_length=64)
    credential: SecretStr | None = None
    clear_credential: bool = False
    required_scope: str | None = Field(default=None, min_length=1, max_length=64)
    allowed_tool_names: list[str] | None = Field(default=None, max_length=64)
    is_enabled: bool | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean_tool_names(raw: list[str] | None) -> list[str]:
    return list(dict.fromkeys(str(x).strip()[:120] for x in (raw or []) if str(x).strip()))[:MAX_DISCOVERED_TOOLS]


def _clean_scope(scope: str | None) -> str:
    val = (scope or 'mcp:external:call').strip()[:64]
    if not val or val in ('*', 'all') or val.startswith('admin.'):
        raise HTTPException(status_code=400, detail='外部 MCP 不允许绑定管理或通配委托作用域')
    return val


def _mask_cred(encrypted: str | None) -> tuple[bool, str | None]:
    if not encrypted:
        return False, None
    try:
        return True, mask_secret(decrypt_secret(encrypted))
    except Exception:
        return True, '****'


def serialize_external_mcp_server(row: ExternalMcpServer) -> dict[str, Any]:
    has_cred, masked = _mask_cred(row.credential_encrypted)
    return {
        'id': str(row.id),
        'owner_scope': row.owner_scope,
        'owner_user_id': str(row.owner_user_id) if row.owner_user_id else None,
        'name': row.name,
        'endpoint_url': row.endpoint_url,
        'transport': row.transport,
        'auth_type': row.auth_type,
        'auth_header_name': row.auth_header_name,
        'has_credential': has_cred,
        'credential_masked': masked,
        'required_scope': row.required_scope,
        'allowed_tool_names': list(row.allowed_tool_names_json or []),
        'discovered_tools': list(row.discovered_tools_json or []),
        'last_probe_status': row.last_probe_status,
        'last_probe_error': row.last_probe_error,
        'last_probed_at': row.last_probed_at,
        'is_enabled': bool(row.is_enabled),
        'created_at': row.created_at,
        'updated_at': row.updated_at,
    }


async def _is_model_admin(db: AsyncSession, principal: AuthPrincipal) -> bool:
    if principal.user.global_role == 'super_admin':
        return True
    perms = set(await resolve_user_permissions(db, principal.user))
    return 'admin.models.manage' in perms


async def _validate_external_mcp_url(db: AsyncSession, principal: AuthPrincipal, raw_url: str) -> str:
    clean = (raw_url or '').strip()
    parts = urlsplit(clean) if 8 <= len(clean) <= 512 else None
    if (
        not parts
        or parts.scheme not in ('http', 'https')
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise HTTPException(status_code=400, detail='外部 MCP 服务地址不合法（仅支持不带凭据和查询参数的 http/https 地址）')
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    allow_private = await _is_model_admin(db, principal)
    try:
        await validate_host_resolution(parts.hostname, port, allow_private=allow_private)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail='安全策略拦截：仅模型管理员（admin.models.manage）可登记或探测内网/本机外部 MCP 地址',
        ) from None
    return clean


async def _get_manageable_server(
    db: AsyncSession, principal: AuthPrincipal, server_id: uuid.UUID, *, lock: bool = False
) -> ExternalMcpServer:
    stmt = select(ExternalMcpServer).where(
        ExternalMcpServer.tenant_id == principal.tenant_id,
        ExternalMcpServer.id == server_id,
    )
    row = await db.scalar(stmt.with_for_update() if lock else stmt)
    if row is None:
        raise HTTPException(status_code=404, detail='外部 MCP 服务不存在')
    if row.owner_scope == 'user_personal':
        if row.owner_user_id != principal.user.id and principal.user.global_role != 'super_admin':
            raise HTTPException(status_code=403, detail='仅本人可管理个人外部 MCP 服务')
    else:
        perms = set(await resolve_user_permissions(db, principal.user))
        if principal.user.global_role != 'super_admin' and not ({'admin.models.manage', 'admin.channels.manage'} & perms):
            raise HTTPException(status_code=403, detail='仅企业管理员可管理企业级外部 MCP 服务')
    return row


def _build_probe_headers(row: ExternalMcpServer) -> dict[str, str]:
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if row.auth_type == 'none' or not row.credential_encrypted:
        return headers
    try:
        secret = decrypt_secret(row.credential_encrypted)
    except Exception:
        return headers
    if not secret:
        return headers
    if row.auth_type == 'bearer':
        headers['Authorization'] = f'Bearer {secret}'
    elif row.auth_type == 'api_key_header':
        hdr = (row.auth_header_name or 'X-API-Key').strip()
        if hdr and '\r' not in hdr and '\n' not in hdr:
            headers[hdr] = secret
    return headers


def _sanitize_discovered_tools(raw_tools: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_tools, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_tools:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()[:120]
        if not name or name in seen:
            continue
        seen.add(name)
        desc = str(item.get('description') or '').strip()[:300]
        schema = item.get('inputSchema') if isinstance(item.get('inputSchema'), dict) else {'type': 'object', 'properties': {}}
        out.append({'name': name, 'description': desc, 'inputSchema': schema})
        if len(out) >= MAX_DISCOVERED_TOOLS:
            break
    return out


async def resolve_authorized_external_mcp_tools(
    db: AsyncSession,
    *,
    principal: AuthPrincipal,
    mount_id: uuid.UUID | None = None,
    drawer_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Return real external MCP tools strictly pruned by drawer privacy mode & AgentDelegationGrant."""
    servers = (
        await db.scalars(
            select(ExternalMcpServer)
            .where(
                ExternalMcpServer.tenant_id == principal.tenant_id,
                ExternalMcpServer.is_enabled.is_(True),
                or_(
                    ExternalMcpServer.owner_scope == 'org_shared',
                    ExternalMcpServer.owner_user_id == principal.user.id,
                ),
            )
            .order_by(ExternalMcpServer.name, ExternalMcpServer.id)
        )
    ).all()

    total_discovered = sum(len(list(s.discovered_tools_json or [])) for s in servers)

    if drawer_id is not None:
        drawer = await db.scalar(
            select(Drawer).where(
                Drawer.tenant_id == principal.tenant_id,
                Drawer.id == drawer_id,
                Drawer.status == 'active',
            )
        )
        if drawer is not None and drawer.ai_privacy_mode == 'disabled':
            return {'tools': [], 'pruned_count': total_discovered, 'privacy_blocked': True}

    token_id: uuid.UUID | None = principal.agent_token.id if principal.agent_token is not None else None
    if token_id is None and mount_id is not None:
        mount = await db.scalar(
            select(StewardMount).where(
                StewardMount.tenant_id == principal.tenant_id,
                StewardMount.id == mount_id,
                StewardMount.deleted_at.is_(None),
            )
        )
        if mount is not None:
            assigned = mount.owner_user_id == principal.user.id or (
                await db.scalar(
                    select(AgentAssignment.id).where(
                        AgentAssignment.tenant_id == principal.tenant_id,
                        AgentAssignment.mount_id == mount.id,
                        AgentAssignment.user_id == principal.user.id,
                    )
                )
                is not None
            )
            if assigned:
                token_id = mount.service_agent_token_id

    grants_by_scope: dict[str, list[AgentDelegationGrant]] | None = None
    if token_id is not None:
        grant_rows = (
            await db.scalars(
                select(AgentDelegationGrant).where(
                    AgentDelegationGrant.tenant_id == principal.tenant_id,
                    AgentDelegationGrant.agent_token_id == token_id,
                    AgentDelegationGrant.is_enabled.is_(True),
                    AgentDelegationGrant.revoked_at.is_(None),
                )
            )
        ).all()
        grants_by_scope = {}
        for g in grant_rows:
            grants_by_scope.setdefault(str(g.scope_key), []).append(g)

    allowed_tools: list[dict[str, Any]] = []
    pruned_count = 0
    for srv in servers:
        raw_tools = list(srv.discovered_tools_json or [])
        if not raw_tools:
            continue
        allowlist = {str(n).strip() for n in (srv.allowed_tool_names_json or []) if str(n).strip()}
        if grants_by_scope is not None:
            matched_grants = grants_by_scope.get(srv.required_scope, [])
            grant_ok = False
            for g in matched_grants:
                c = g.constraint_json if isinstance(g.constraint_json, dict) else {}
                srv_whitelist = c.get('mcp_server_ids')
                if isinstance(srv_whitelist, list) and srv_whitelist:
                    if str(srv.id) in {str(x) for x in srv_whitelist}:
                        grant_ok = True
                        break
                else:
                    grant_ok = True
                    break
            if not grant_ok:
                pruned_count += len(raw_tools)
                continue
        for tool in raw_tools:
            tname = str(tool.get('name') or '').strip()
            if not tname:
                continue
            if allowlist and tname not in allowlist:
                pruned_count += 1
                continue
            allowed_tools.append({
                'server_id': str(srv.id),
                'server_name': srv.name,
                'owner_scope': srv.owner_scope,
                'required_scope': srv.required_scope,
                'name': tname,
                'qualified_name': f'ext_mcp.{srv.id.hex[:8]}.{tname}',
                'description': str(tool.get('description') or ''),
                'inputSchema': tool.get('inputSchema') or {'type': 'object', 'properties': {}},
            })
    return {'tools': allowed_tools, 'pruned_count': pruned_count, 'privacy_blocked': False}


@router.get('/servers')
async def list_external_mcp_servers(
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    rows = (
        await db.scalars(
            select(ExternalMcpServer)
            .where(
                ExternalMcpServer.tenant_id == principal.tenant_id,
                or_(
                    ExternalMcpServer.owner_scope == 'org_shared',
                    ExternalMcpServer.owner_user_id == principal.user.id,
                ),
            )
            .order_by(ExternalMcpServer.owner_scope, ExternalMcpServer.created_at.desc())
        )
    ).all()
    return [serialize_external_mcp_server(r) for r in rows]


@router.post('/servers', status_code=status.HTTP_201_CREATED)
async def create_external_mcp_server(
    body: ExternalMcpServerCreate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    if body.owner_scope == 'org_shared':
        perms = set(await resolve_user_permissions(db, principal.user))
        if principal.user.global_role != 'super_admin' and not ({'admin.models.manage', 'admin.channels.manage'} & perms):
            raise HTTPException(status_code=403, detail='仅管理员可登记企业级共享外部 MCP 服务')
    clean_url = await _validate_external_mcp_url(db, principal, body.endpoint_url)
    scope = _clean_scope(body.required_scope)
    plain_secret = body.credential.get_secret_value().strip() if body.credential else ''
    row = ExternalMcpServer(
        tenant_id=principal.tenant_id,
        owner_scope=body.owner_scope,
        owner_user_id=None if body.owner_scope == 'org_shared' else principal.user.id,
        name=body.name.strip()[:120],
        endpoint_url=clean_url,
        transport=body.transport,
        auth_type=body.auth_type,
        auth_header_name=(body.auth_header_name or 'Authorization').strip()[:64],
        credential_encrypted=encrypt_secret(plain_secret) if (plain_secret and body.auth_type != 'none') else None,
        required_scope=scope,
        allowed_tool_names_json=_clean_tool_names(body.allowed_tool_names),
        discovered_tools_json=[],
        last_probe_status='untested',
        last_probe_error='',
        is_enabled=bool(body.is_enabled),
        created_by=principal.user.id,
    )
    db.add(row)
    await db.flush()
    await record_audit(
        db,
        action='external_mcp.register',
        target_type='external_mcp_server',
        target_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        detail_json={
            'name': row.name,
            'owner_scope': row.owner_scope,
            'endpoint_url': row.endpoint_url,
            'required_scope': row.required_scope,
            'has_credential': bool(row.credential_encrypted),
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return serialize_external_mcp_server(row)


@router.patch('/servers/{server_id}')
async def update_external_mcp_server(
    server_id: uuid.UUID,
    body: ExternalMcpServerUpdate,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_manageable_server(db, principal, server_id, lock=True)
    fields = body.model_fields_set
    url_changed = False
    if 'endpoint_url' in fields and body.endpoint_url is not None:
        next_url = await _validate_external_mcp_url(db, principal, body.endpoint_url)
        if next_url != row.endpoint_url:
            url_changed = True
            row.endpoint_url = next_url
            row.last_probe_status = 'untested'
            row.last_probe_error = ''
    if 'name' in fields and body.name is not None:
        row.name = body.name.strip()[:120]
    if 'transport' in fields and body.transport is not None:
        row.transport = body.transport
    if 'auth_type' in fields and body.auth_type is not None:
        row.auth_type = body.auth_type
    if 'auth_header_name' in fields and body.auth_header_name is not None:
        row.auth_header_name = body.auth_header_name.strip()[:64]
    if 'required_scope' in fields and body.required_scope is not None:
        row.required_scope = _clean_scope(body.required_scope)
    if 'allowed_tool_names' in fields and body.allowed_tool_names is not None:
        row.allowed_tool_names_json = _clean_tool_names(body.allowed_tool_names)
    if 'is_enabled' in fields and body.is_enabled is not None:
        row.is_enabled = bool(body.is_enabled)

    # Redline #8: changing endpoint_url MUST NOT reuse an old encrypted credential.
    new_secret = body.credential.get_secret_value().strip() if body.credential else ''
    if body.clear_credential or row.auth_type == 'none':
        row.credential_encrypted = None
    elif new_secret:
        row.credential_encrypted = encrypt_secret(new_secret)
    elif url_changed:
        row.credential_encrypted = None

    row.updated_at = _now()
    await db.flush()
    await record_audit(
        db,
        action='external_mcp.update',
        target_type='external_mcp_server',
        target_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        detail_json={
            'url_changed': url_changed,
            'credential_cleared_on_url_change': bool(url_changed and not new_secret),
            'is_enabled': row.is_enabled,
        },
        ip_address=principal.ip_address,
    )
    await db.commit()
    return serialize_external_mcp_server(row)


@router.delete('/servers/{server_id}')
async def delete_external_mcp_server(
    server_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_manageable_server(db, principal, server_id, lock=True)
    name = row.name
    await db.delete(row)
    await record_audit(
        db,
        action='external_mcp.delete',
        target_type='external_mcp_server',
        target_id=server_id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        detail_json={'name': name},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'status': 'deleted'}


@router.post('/servers/{server_id}/probe')
async def probe_external_mcp_server(
    server_id: uuid.UUID,
    principal: AuthPrincipal = Depends(require_web_session),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_manageable_server(db, principal, server_id, lock=True)
    # Re-validate SSRF right before network contact (blocks DNS rebinding / role downgrade)
    await _validate_external_mcp_url(db, principal, row.endpoint_url)
    headers = _build_probe_headers(row)
    ok = False
    error_msg = ''
    tools: list[dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            init_resp = await client.post(
                row.endpoint_url,
                headers=headers,
                json={
                    'jsonrpc': '2.0',
                    'id': 1,
                    'method': 'initialize',
                    'params': {'protocolVersion': '2025-03-26', 'capabilities': {}, 'clientInfo': {'name': 'enterprise-hub', 'version': '2.0'}},
                },
            )
            if init_resp.status_code >= 400:
                raise RuntimeError(f'initialize 返回 HTTP {init_resp.status_code}')
            list_resp = await client.post(
                row.endpoint_url,
                headers=headers,
                json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list', 'params': {}},
            )
            if list_resp.status_code >= 400:
                raise RuntimeError(f'tools/list 返回 HTTP {list_resp.status_code}')
            data = list_resp.json()
            if isinstance(data, dict) and data.get('error'):
                raise RuntimeError(str((data['error'] or {}).get('message') or 'MCP 错误'))
            result_obj = data.get('result') if isinstance(data, dict) else {}
            tools = _sanitize_discovered_tools((result_obj or {}).get('tools'))
            ok = True
    except Exception as exc:  # noqa: BLE001
        error_msg = f'{type(exc).__name__}: {str(exc)[:220]}'

    row.last_probed_at = _now()
    row.last_probe_status = 'ok' if ok else 'error'
    row.last_probe_error = '' if ok else error_msg
    if ok:
        row.discovered_tools_json = tools
    await db.flush()
    await record_audit(
        db,
        action='external_mcp.probe',
        target_type='external_mcp_server',
        target_id=row.id,
        tenant_id=principal.tenant_id,
        actor_user_id=principal.user.id,
        detail_json={'ok': ok, 'tool_count': len(tools), 'error': error_msg[:120]},
        ip_address=principal.ip_address,
    )
    await db.commit()
    return {'server': serialize_external_mcp_server(row), 'ok': ok, 'tool_count': len(tools), 'error': error_msg}


@router.get('/authorized-tools')
async def get_authorized_external_mcp_tools(
    mount_id: uuid.UUID | None = Query(default=None),
    drawer_id: uuid.UUID | None = Query(default=None),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_act_as_user_id: str | None = Header(default=None, alias='X-Act-As-User-Id'),
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    eff = await resolve_act_as_principal(
        db, principal=principal, x_service_token=x_service_token, x_act_as_user_id=x_act_as_user_id
    )
    return await resolve_authorized_external_mcp_tools(
        db, principal=eff, mount_id=mount_id, drawer_id=drawer_id
    )
