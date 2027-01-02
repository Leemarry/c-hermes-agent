"""Harness routes for Clean-Room Safe Outbound Worker MCP Reverse Bridge (Doc 32 Phase 3)."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from pydantic import BaseModel, Field

from app.dependencies import Caller, get_caller
from app.desktop_bridge import CONFIRM_REQUIRED_TOOLS, DesktopBridgeHub, validate_bridge_tool_request
from app.kernel_client import KernelClient, KernelClientError

router = APIRouter(prefix='/api/harness/desktop', tags=['Desktop Reverse Bridge'])


def _get_kernel(request: Request) -> KernelClient:
    return request.app.state.kernel


def _get_hub(request_or_ws: Any) -> DesktopBridgeHub:
    hub = getattr(request_or_ws.app.state, 'desktop_bridge_hub', None)
    if hub is None:
        hub = DesktopBridgeHub()
        request_or_ws.app.state.desktop_bridge_hub = hub
    return hub


async def _verify_worker_token(kernel: KernelClient, raw_token: str) -> dict[str, Any]:
    if not raw_token or not raw_token.startswith('dh_desk_'):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='无效的桌面设备令牌')
    try:
        return await kernel.verify_desktop_device(device_token=raw_token)
    except KernelClientError as exc:
        raise HTTPException(status_code=exc.status_code or 502, detail=str(exc)) from exc


class WorkerConnectRequest(BaseModel):
    allowed_root_label: str | None = Field(default=None, max_length=255)


class WorkerPollRequest(BaseModel):
    wait_seconds: float = Field(default=0.2, ge=0.01, le=15.0)


class WorkerResultRequest(BaseModel):
    request_id: str = Field(min_length=4, max_length=128)
    ok: bool = True
    decision: str = Field(default='allow', max_length=32)
    approval_confirmed: bool = False
    output: Any = None
    error: str | None = None


class DispatchDesktopToolRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    timeout_seconds: float = Field(default=30.0, ge=0.5, le=120.0)


@router.websocket('/ws')
async def desktop_worker_ws(
    websocket: WebSocket,
    x_device_token: str | None = Header(default=None, alias='X-Device-Token'),
):
    """Outbound encrypted WebSocket tunnel initiated by Tauri desktop worker (zero inbound ports)."""
    kernel: KernelClient = websocket.app.state.kernel
    hub = _get_hub(websocket)
    await websocket.accept()
    token = (x_device_token or '').strip()
    if not token:
        try:
            hello = await websocket.receive_json()
            token = str(hello.get('device_token') or '').strip()
        except Exception:
            await websocket.close(code=4403)
            return
    try:
        verified = await _verify_worker_token(kernel, token)
    except HTTPException:
        await websocket.close(code=4403)
        return

    dev_info = verified['device']
    device_id = str(dev_info['id'])
    try:
        session = hub.register_device(
            device_id=device_id,
            tenant_id=str(verified['tenant_id']),
            user_id=str(verified['user_id']),
            device_name=str(dev_info.get('device_name') or '桌面设备'),
            platform=str(dev_info.get('platform') or 'windows'),
            allowed_root_label=str(dev_info.get('allowed_root_label') or ''),
            policy=dict(dev_info.get('policy') or {}),
            ws=websocket,
        )
    except ValueError:
        await websocket.close(code=4400)
        return

    await websocket.send_json({
        'type': 'connected',
        'device_id': device_id,
        'reconnect_count': session.reconnect_count,
        'policy': session.policy,
    })
    try:
        while True:
            msg = await websocket.receive_json()
            msg_type = str(msg.get('type') or '')
            if msg_type == 'heartbeat':
                hub.heartbeat(device_id)
                await websocket.send_json({'type': 'heartbeat_ack', 'device_id': device_id})
            elif msg_type == 'tool_result':
                req_id = str(msg.get('request_id') or '')
                if req_id:
                    hub.submit_result(device_id=device_id, request_id=req_id, payload=msg)
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(device_id, ws=websocket)


@router.post('/worker/connect')
async def worker_connect(
    request: Request,
    body: WorkerConnectRequest,
    x_device_token: str = Header(..., alias='X-Device-Token'),
    kernel: KernelClient = Depends(_get_kernel),
):
    verified = await _verify_worker_token(kernel, x_device_token.strip())
    dev_info = verified['device']
    hub = _get_hub(request)
    try:
        session = hub.register_device(
            device_id=str(dev_info['id']),
            tenant_id=str(verified['tenant_id']),
            user_id=str(verified['user_id']),
            device_name=str(dev_info.get('device_name') or '桌面设备'),
            platform=str(dev_info.get('platform') or 'windows'),
            allowed_root_label=(body.allowed_root_label or dev_info.get('allowed_root_label') or '').strip(),
            policy=dict(dev_info.get('policy') or {}),
            ws=None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return {
        'connected': True,
        'device_id': session.device_id,
        'reconnect_count': session.reconnect_count,
        'policy': session.policy,
    }


@router.post('/worker/poll')
async def worker_poll(
    request: Request,
    body: WorkerPollRequest,
    x_device_token: str = Header(..., alias='X-Device-Token'),
    kernel: KernelClient = Depends(_get_kernel),
):
    verified = await _verify_worker_token(kernel, x_device_token.strip())
    device_id = str(verified['device']['id'])
    hub = _get_hub(request)
    if hub.get_device(device_id) is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail='请先建立桌面设备连接')
    item = await hub.poll_next(device_id, wait_seconds=body.wait_seconds)
    return {'task': item}


@router.post('/worker/result')
async def worker_submit_result(
    request: Request,
    body: WorkerResultRequest,
    x_device_token: str = Header(..., alias='X-Device-Token'),
    kernel: KernelClient = Depends(_get_kernel),
):
    verified = await _verify_worker_token(kernel, x_device_token.strip())
    device_id = str(verified['device']['id'])
    hub = _get_hub(request)
    accepted = hub.submit_result(
        device_id=device_id,
        request_id=body.request_id,
        payload={
            'ok': body.ok,
            'decision': body.decision,
            'approval_confirmed': body.approval_confirmed,
            'output': body.output,
            'error': body.error,
        },
    )
    if not accepted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='未找到待回传的桌面桥接请求')
    return {'accepted': True, 'request_id': body.request_id}


@router.get('/devices')
async def list_connected_desktop_devices(
    request: Request,
    caller: Caller = Depends(get_caller),
):
    hub = _get_hub(request)
    return {
        'devices': hub.list_user_devices(
            tenant_id=str(caller.tenant_id),
            user_id=str(caller.user_id),
        )
    }


@router.post('/devices/{device_id}/dispatch')
async def dispatch_desktop_tool(
    device_id: str,
    body: DispatchDesktopToolRequest,
    request: Request,
    caller: Caller = Depends(get_caller),
    kernel: KernelClient = Depends(_get_kernel),
):
    hub = _get_hub(request)
    device = hub.get_device(device_id)
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='桌面设备当前未在线')
    if device.tenant_id != str(caller.tenant_id) or device.user_id != str(caller.user_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='禁止向他人绑定的桌面设备下发指令')

    try:
        sanitized = validate_bridge_tool_request(
            tool_name=body.tool_name,
            arguments=body.arguments,
            policy=device.policy,
        )
    except ValueError as exc:
        try:
            await kernel.record_desktop_bridge_audit(
                device_id=device.device_id,
                user_id=device.user_id,
                tool_name=body.tool_name,
                decision='blocked',
                result='denied',
                target_path=str(body.arguments.get('relative_path') or ''),
                command_summary=str(body.arguments.get('command') or ''),
                working_dir_label=device.allowed_root_label,
                approval_confirmed=False,
                triggered_by_user_id=str(caller.user_id),
            )
        except Exception:
            pass
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    try:
        res = await hub.enqueue_dispatch(
            device=device,
            tool_name=body.tool_name,
            arguments=sanitized,
            timeout_seconds=body.timeout_seconds,
        )
    except TimeoutError as exc:
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail='等待桌面端确认或执行超时') from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc

    try:
        await kernel.record_desktop_bridge_audit(
            device_id=device.device_id,
            user_id=device.user_id,
            tool_name=body.tool_name,
            decision=str(res.get('decision') or 'deny'),
            result='success' if res.get('ok') else 'denied',
            target_path=str(sanitized.get('relative_path') or ''),
            command_summary=str(sanitized.get('command') or ''),
            working_dir_label=device.allowed_root_label,
            approval_confirmed=bool(res.get('approval_confirmed')),
            triggered_by_user_id=str(caller.user_id),
        )
    except Exception:
        pass

    if body.tool_name in CONFIRM_REQUIRED_TOOLS and not res.get('ok'):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(res.get('error') or '桌面端未通过原生确认弹窗'),
        )
    return res
