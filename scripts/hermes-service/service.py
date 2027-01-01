"""Host-side worker for the existing authenticated assistant contract. No chat channels."""
import asyncio
import hashlib
import os
from pathlib import Path
import secrets
import sys
from uuid import UUID

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from hermes_runtime import HermesRuntime
from relay import relay, SOCKETS


def make_app(runtime, features, key, hub):
    if len(key) < 32 or not features.get('mcp'):
        raise RuntimeError('Assistant not ready')
    slots = asyncio.Semaphore(3)

    async def handle(request):
        if not secrets.compare_digest(request.headers.get('authorization', '').encode(), b'Bearer ' + key.encode()):
            return JSONResponse({}, 401)
        if request.method == 'GET' and request.url.path == '/internal/capabilities':
            return JSONResponse({'features': features})
        if request.method == 'GET' and request.url.path == '/internal/artifact':
            try:
                tenant = str(UUID(request.query_params['tenant_id']))
                mount = str(UUID(request.query_params['mount_id']))
                rel_path = request.query_params['path']
                digest = request.headers.get('x-token-hash', '')
                if len(digest) != 64:
                    return JSONResponse({}, 403)
                async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                    response = await client.get(f'{hub}/api/v1/agents/hub/internal/runtime-token/{mount}',
                                                headers={'X-FEISHU-SERVICE-KEY': key})
                if response.status_code != 200:
                    return JSONResponse({}, 403)
                data = response.json()
                token = data['runtime_token']
                if (data['tenant_id'] != tenant or data['mount_id'] != mount or data['token_hash'] != digest
                        or not secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest)):
                    return JSONResponse({}, 403)
                raw_bytes, mime, _name = await asyncio.to_thread(runtime.read_artifact, tenant, mount, rel_path)
                return Response(content=raw_bytes, media_type=mime)
            except FileNotFoundError:
                return JSONResponse({}, 404)
            except (ValueError, KeyError, TypeError):
                return JSONResponse({}, 422)
            except (OSError, httpx.HTTPError):
                return JSONResponse({}, 502)
        try:
            size = int(request.headers.get('content-length', '0'))
            if not 0 < size <= 65536 or 'transfer-encoding' in request.headers:
                return JSONResponse({}, 413)
            job = await request.json()
            tenant = str(UUID(job['tenant_id']))
            if slots.locked():
                return JSONResponse({}, 503)
            async with slots:
                if request.url.path == '/internal/workspace':
                    result = await runtime.manage(tenant, job['mount_id'], job['action'], job['value'])
                    return JSONResponse(result)
                ctx = job['context']
                mount = str(UUID(ctx['target_mount_id']))
                digest = request.headers.get('x-token-hash', '')
                if len(digest) != 64:
                    return JSONResponse({}, 403)
                async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
                    response = await client.get(f'{hub}/api/v1/agents/hub/internal/runtime-token/{mount}',
                                                headers={'X-FEISHU-SERVICE-KEY': key})
                if response.status_code != 200:
                    return JSONResponse({}, 403)
                data = response.json()
                token = data['runtime_token']
                if (data['tenant_id'] != tenant or data['mount_id'] != mount or data['token_hash'] != digest
                        or not secrets.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest)):
                    return JSONResponse({}, 403)
                if type(job['reminder']) is not bool:
                    return JSONResponse({}, 422)
                res = await runtime.run_detailed(tenant_id=tenant, context=ctx, prompt=job['prompt'],
                                                 hub_url=hub, token=token, reminder=job['reminder'])
                return JSONResponse({'content': res['content'], 'artifacts': res.get('artifacts') or []})
        except PermissionError:
            return JSONResponse({}, 403)
        except (ValueError, KeyError, TypeError, AttributeError):
            return JSONResponse({}, 422)
        except (OSError, RuntimeError, httpx.HTTPError):
            return JSONResponse({}, 502)

    return Starlette(routes=[Route('/internal/capabilities', handle),
                             Route('/internal/artifact', handle),
                             Route('/internal/workspace', handle, methods=['POST']),
                             Route('/internal/turn', handle, methods=['POST'])])


async def main():
    if os.geteuid() == 0:
        raise PermissionError('Dedicated unprivileged user required')
    os.umask(0o077)
    root = Path('/opt/drawer-hermes')
    runtime = HermesRuntime(SOCKETS.parent / 'state', timeout=150,
                            hermes=root / 'hermes', python_home=root / 'py')
    key = Path('/etc/drawer-hermes/key').read_text().strip()
    proxy = await asyncio.start_server(
        lambda r, w: relay(r, w, asyncio.open_unix_connection(SOCKETS / 'api.sock')), '127.0.0.1', 0)
    async with proxy:
        hub = 'http://127.0.0.1:' + str(proxy.sockets[0].getsockname()[1])
        app = make_app(runtime, await runtime.capabilities(), key, hub)
        config = uvicorn.Config(app, uds=str(SOCKETS / 'service.sock'), access_log=False, log_level='warning',
                                proxy_headers=False, limit_concurrency=12, timeout_graceful_shutdown=155)
        await uvicorn.Server(config).serve()


async def wait_ready():
    key = Path('/etc/drawer-hermes/key').read_text().strip()
    transport = httpx.AsyncHTTPTransport(uds=str(SOCKETS / 'service.sock'))
    async with httpx.AsyncClient(transport=transport, timeout=2, trust_env=False) as client:
        async with asyncio.timeout(40):
            while True:
                try:
                    res = await client.get('http://localhost/internal/capabilities',
                                           headers={'Authorization': 'Bearer ' + key})
                    if res.status_code == 200 and res.json()['features']['mcp'] is True:
                        return
                except httpx.TransportError:
                    pass
                await asyncio.sleep(.3)


if __name__ == '__main__':
    asyncio.run(wait_ready() if sys.argv[1:] == ['--ready'] else main())
