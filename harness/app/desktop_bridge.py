"""Clean-Room Safe Outbound Worker MCP Reverse Bridge Gateway (Doc 32 Phase 3).

Responsibilities:
- Multi-device outbound worker session management (WS reverse tunnel + HTTP pull/push fallback, zero inbound ports).
- Mirror of the 10-layer path guardrail and command guardrail before dispatching any tool call.
- Security-exceeding redlines: single-directory whitelist only; write_file / run_command / save_screenshot
  MUST require explicit native confirmation dialog (`decision=allow`, `approval_confirmed=True`) and NEVER auto-approve.
"""
from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

MAX_REL_PATH_LEN = 512
MAX_WRITE_BYTES = 2 * 1024 * 1024

WINDOWS_RESERVED_STEMS = frozenset({
    'con', 'prn', 'aux', 'nul',
    'com1', 'com2', 'com3', 'com4', 'com5', 'com6', 'com7', 'com8', 'com9',
    'lpt1', 'lpt2', 'lpt3', 'lpt4', 'lpt5', 'lpt6', 'lpt7', 'lpt8', 'lpt9',
})

BLOCKED_SEGMENTS = frozenset({
    '.git', 'node_modules', '.ssh', '.aws', '.gnupg', '.kube',
    'windows', 'system32', 'syswow64', 'appdata', 'programdata',
    'etc', 'proc', 'sys', 'dev',
})

FORBIDDEN_SHELL_TOKENS = ('&&', '||', ';', '|', '`', '$(', '>', '<', '\n', '\r')
DESTRUCTIVE_SUBSTRINGS = (
    'rm -rf', 'del /f', 'format ', 'mkfs', 'shutdown', 'reboot',
    'powershell -enc', 'curl ', 'wget ', 'certutil', 'reg delete',
)

ALLOWED_BRIDGE_TOOLS = frozenset({'list_files', 'read_file', 'write_file', 'run_command', 'save_screenshot'})
CONFIRM_REQUIRED_TOOLS = frozenset({'write_file', 'run_command', 'save_screenshot'})


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_blocked_segment(seg: str) -> bool:
    lower = seg.strip().lower()
    if not lower:
        return True
    if lower in BLOCKED_SEGMENTS:
        return True
    stem = lower.split('.', 1)[0]
    if stem in WINDOWS_RESERVED_STEMS:
        return True
    return (
        lower == '.env'
        or lower.startswith('.env.')
        or lower.endswith('.env')
        or lower.endswith('.local.md')
        or lower.endswith('.pem')
        or lower.endswith('.key')
        or lower.endswith('.p12')
        or lower.endswith('.pfx')
        or lower.endswith('.kdbx')
        or lower.startswith('id_rsa')
        or lower.startswith('id_ed25519')
        or lower.startswith('credentials')
        or lower.startswith('secrets')
        or lower in ('.npmrc', '.netrc', 'ntuser.dat')
    )


def validate_bridge_relative_path(relative_path: str) -> str:
    """10-Layer Path Guardrail (Python mirror of desktop/src-tauri/src/guardrails.rs)."""
    raw = str(relative_path or '')
    # Layer 1: Non-empty, max length, no NUL/control chars
    if not raw or len(raw) > MAX_REL_PATH_LEN or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError('无效的相对路径')
    # Layer 2: Reject absolute paths, drive prefixes, UNC paths, alternate data streams
    if raw.startswith(('/', '\\')) or ':' in raw or raw.startswith(('//', '\\\\')):
        raise ValueError('禁止访问授权目录以外的绝对路径或盘符路径')
    # Layer 4: Reject home tilde & shell/env expansions
    if raw.startswith('~') or '%' in raw or '$' in raw:
        raise ValueError('禁止在路径中使用环境变量或主目录展开')
    normalized = raw.replace('\\', '/')
    parts = normalized.split('/')
    clean_parts: list[str] = []
    for seg in parts:
        # Layer 3: Block parent traversal, empty segments, and dot segments
        if seg in ('', '.', '..'):
            raise ValueError('禁止路径穿越')
        if seg.endswith(' ') or seg.endswith('.'):
            raise ValueError('路径片段末尾不允许包含空格或点号')
        # Layer 5, 6, 7: Reserved Windows names, system dirs, secret/key/cert files
        if _is_blocked_segment(seg):
            raise ValueError('敏感文件或系统目录已拦截')
        clean_parts.append(seg)
    if not clean_parts:
        raise ValueError('无效的相对路径')
    return '/'.join(clean_parts)


def validate_bridge_command(command: str) -> str:
    trimmed = str(command or '').strip()
    if not trimmed or len(trimmed) > 512:
        raise ValueError('无效的终端命令')
    for tok in FORBIDDEN_SHELL_TOKENS:
        if tok in trimmed:
            raise ValueError('安全红线：禁止包含管道、重定向或命令串接符号')
    lower = trimmed.lower()
    for bad in DESTRUCTIVE_SUBSTRINGS:
        if bad in lower:
            raise ValueError('安全红线：高危系统破坏或外传命令已被拦截')
    if re.search(r'(?:^|\s)/(?:etc|proc|sys|dev|root|var)\b', lower):
        raise ValueError('安全红线：禁止直接访问操作系统目录')
    return trimmed


def validate_device_policy(policy: dict[str, Any] | None) -> None:
    pol = policy or {}
    if pol.get('workspace_mode') != 'single_dir_whitelist':
        raise ValueError('安全红线：桌面设备仅允许单目录白名单模式，禁止全盘访问')
    if not pol.get('require_confirm_write', False) or not pol.get('require_confirm_exec', False):
        raise ValueError('安全红线：桌面写文件与命令执行必须强制原生弹窗确认')


def validate_bridge_tool_request(
    *,
    tool_name: str,
    arguments: dict[str, Any],
    policy: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate tool call against 10-layer path guardrails & mandatory confirmation redlines."""
    validate_device_policy(policy)
    if tool_name not in ALLOWED_BRIDGE_TOOLS:
        raise ValueError(f'不支持的桌面桥接工具: {tool_name}')
    args = dict(arguments or {})
    if args.get('auto_approve') is True:
        raise ValueError('安全红线：禁止绕过桌面端原生确认弹窗自动放行')

    sanitized: dict[str, Any] = {}
    if tool_name == 'list_files':
        sub = str(args.get('subpath') or '').strip()
        if sub:
            sanitized['subpath'] = validate_bridge_relative_path(sub)
    elif tool_name == 'read_file':
        sanitized['relative_path'] = validate_bridge_relative_path(str(args.get('relative_path') or ''))
    elif tool_name == 'write_file':
        sanitized['relative_path'] = validate_bridge_relative_path(str(args.get('relative_path') or ''))
        content = str(args.get('content') or '')
        if len(content.encode('utf-8')) > MAX_WRITE_BYTES:
            raise ValueError('写入内容超过 2 MiB 安全上限')
        sanitized['content'] = content
        sanitized['require_native_confirm'] = True
    elif tool_name == 'run_command':
        sanitized['command'] = validate_bridge_command(str(args.get('command') or ''))
        sanitized['require_native_confirm'] = True
    elif tool_name == 'save_screenshot':
        rel = validate_bridge_relative_path(str(args.get('relative_path') or ''))
        if not rel.lower().endswith('.png'):
            raise ValueError('截图标注目标文件名必须以 .png 结尾')
        sanitized['relative_path'] = rel
        sanitized['annotation_note'] = str(args.get('annotation_note') or '')[:200]
        sanitized['require_native_confirm'] = True
    return sanitized


@dataclass
class ConnectedDesktopDevice:
    device_id: str
    tenant_id: str
    user_id: str
    device_name: str
    platform: str
    allowed_root_label: str
    policy: dict[str, Any]
    connected_at: str = field(default_factory=utcnow_iso)
    last_heartbeat_at: str = field(default_factory=utcnow_iso)
    reconnect_count: int = 0
    ws: Any | None = None
    outbound_queue: asyncio.Queue[dict[str, Any]] = field(default_factory=asyncio.Queue)


class DesktopBridgeHub:
    """In-process registry for active outbound desktop worker connections (supports multi-device & reconnect)."""

    def __init__(self) -> None:
        self._devices: dict[str, ConnectedDesktopDevice] = {}
        self._pending: dict[str, tuple[str, asyncio.Future[dict[str, Any]]]] = {}

    def register_device(
        self,
        *,
        device_id: str,
        tenant_id: str,
        user_id: str,
        device_name: str,
        platform: str,
        allowed_root_label: str,
        policy: dict[str, Any],
        ws: Any | None = None,
    ) -> ConnectedDesktopDevice:
        validate_device_policy(policy)
        existing = self._devices.get(device_id)
        reconnects = (existing.reconnect_count + 1) if existing is not None else 0
        session = ConnectedDesktopDevice(
            device_id=device_id,
            tenant_id=tenant_id,
            user_id=user_id,
            device_name=device_name,
            platform=platform,
            allowed_root_label=allowed_root_label,
            policy=dict(policy),
            reconnect_count=reconnects,
            ws=ws,
        )
        self._devices[device_id] = session
        return session

    def heartbeat(self, device_id: str) -> ConnectedDesktopDevice | None:
        dev = self._devices.get(device_id)
        if dev is not None:
            dev.last_heartbeat_at = utcnow_iso()
        return dev

    def disconnect(self, device_id: str, *, ws: Any | None = None) -> None:
        dev = self._devices.get(device_id)
        if dev is None:
            return
        if ws is not None and dev.ws is not ws:
            return
        self._devices.pop(device_id, None)
        for req_id, (owner_dev_id, fut) in list(self._pending.items()):
            if owner_dev_id == device_id and not fut.done():
                fut.set_exception(ConnectionError('桌面设备已离线断开'))
                self._pending.pop(req_id, None)

    def get_device(self, device_id: str) -> ConnectedDesktopDevice | None:
        return self._devices.get(device_id)

    def list_user_devices(self, *, tenant_id: str, user_id: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for dev in self._devices.values():
            if dev.tenant_id == tenant_id and dev.user_id == user_id:
                out.append({
                    'device_id': dev.device_id,
                    'device_name': dev.device_name,
                    'platform': dev.platform,
                    'allowed_root_label': dev.allowed_root_label,
                    'policy': dev.policy,
                    'online': True,
                    'transport': 'websocket' if dev.ws is not None else 'http_poll',
                    'reconnect_count': dev.reconnect_count,
                    'connected_at': dev.connected_at,
                    'last_heartbeat_at': dev.last_heartbeat_at,
                })
        return out

    async def enqueue_dispatch(
        self,
        *,
        device: ConnectedDesktopDevice,
        tool_name: str,
        arguments: dict[str, Any],
        timeout_seconds: float = 30.0,
    ) -> dict[str, Any]:
        sanitized_args = validate_bridge_tool_request(
            tool_name=tool_name,
            arguments=arguments,
            policy=device.policy,
        )
        request_id = str(uuid.uuid4())
        envelope = {
            'type': 'tool_dispatch',
            'request_id': request_id,
            'device_id': device.device_id,
            'tool_name': tool_name,
            'arguments': sanitized_args,
            'require_native_confirm': tool_name in CONFIRM_REQUIRED_TOOLS,
            'working_dir_label': device.allowed_root_label,
            'issued_at': utcnow_iso(),
        }
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[request_id] = (device.device_id, fut)
        try:
            if device.ws is not None:
                await device.ws.send_json(envelope)
            else:
                await device.outbound_queue.put(envelope)
            result = await asyncio.wait_for(fut, timeout=timeout_seconds)
            if tool_name in CONFIRM_REQUIRED_TOOLS:
                decision = str(result.get('decision') or 'deny').lower()
                if decision != 'allow' or not bool(result.get('approval_confirmed')):
                    return {
                        'request_id': request_id,
                        'ok': False,
                        'decision': 'deny',
                        'approval_confirmed': False,
                        'error': str(result.get('error') or '用户未在桌面原生弹窗确认，操作已拒绝'),
                    }
            return {
                'request_id': request_id,
                'ok': bool(result.get('ok', True)),
                'decision': str(result.get('decision') or 'allow'),
                'approval_confirmed': bool(result.get('approval_confirmed', tool_name not in CONFIRM_REQUIRED_TOOLS)),
                'output': result.get('output'),
                'error': result.get('error'),
            }
        finally:
            self._pending.pop(request_id, None)

    async def poll_next(self, device_id: str, *, wait_seconds: float = 0.2) -> dict[str, Any] | None:
        dev = self._devices.get(device_id)
        if dev is None:
            return None
        dev.last_heartbeat_at = utcnow_iso()
        try:
            return await asyncio.wait_for(dev.outbound_queue.get(), timeout=max(0.01, min(wait_seconds, 15.0)))
        except asyncio.TimeoutError:
            return None

    def submit_result(self, *, device_id: str, request_id: str, payload: dict[str, Any]) -> bool:
        entry = self._pending.get(request_id)
        if entry is None:
            return False
        owner_dev_id, fut = entry
        if owner_dev_id != device_id:
            return False
        if not fut.done():
            fut.set_result(dict(payload))
        return True
