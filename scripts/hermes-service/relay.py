"""Fixed Docker ↔ host endpoints. No request parsing, secrets or destination input."""
import asyncio
import os
from pathlib import Path

SOCKETS = Path('/var/lib/drawer-hermes/link')


async def pipe(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def relay(reader, writer, connect):
    other = None
    try:
        remote, other = await asyncio.wait_for(connect, 5)
        async with asyncio.timeout(200):
            await asyncio.gather(pipe(reader, other), pipe(remote, writer))
    except (OSError, TimeoutError):
        pass
    finally:
        writer.close()
        if other:
            other.close()


async def main():
    os.umask(0o077)
    api = await asyncio.start_unix_server(
        lambda r, w: relay(r, w, asyncio.open_connection('api', 8000)), SOCKETS / 'api.sock')
    runtime = await asyncio.start_server(
        lambda r, w: relay(r, w, asyncio.open_unix_connection(SOCKETS / 'service.sock')), '0.0.0.0', 8080)
    async with api, runtime:
        await asyncio.gather(api.serve_forever(), runtime.serve_forever())


if __name__ == '__main__':
    asyncio.run(main())
