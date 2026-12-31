"""Real Hermes → trusted proxy → isolated FastAPI via a test-only Unix socket."""
import asyncio
import http.client
import json
import os
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch

from hermes_runtime import HermesRuntime


def connect_qa(connection):
    assert connection.host == 'qa.invalid'
    connection.sock = socket.socket(socket.AF_UNIX)
    connection.sock.settimeout(60)
    connection.sock.connect('/tmp/qa-hub/api.sock')


async def main():
    root = Path.cwd()
    if not __debug__ or not os.geteuid() or root != Path('/opt/dh-qa-v3'):
        raise RuntimeError('Run only in the non-root QA unit')
    jobs = json.loads(Path('/tmp/qa-hub/jobs.json').read_text())
    assert len(jobs) == 3
    with tempfile.TemporaryDirectory() as folder, patch.object(http.client.HTTPConnection, 'connect', connect_qa):
        runtime = HermesRuntime(folder, timeout=90, hermes=root / 'hermes', python_home=root / 'py')

        async def run(key, job):
            await runtime.manage(job['tenant_id'], key, 'add', job['marker'])
            result = await runtime.run(tenant_id=job['tenant_id'], context=job['context'], token=job['token'],
                                       prompt='question-' + key, hub_url='http://qa.invalid')
            assert result == 'verified-' + key

        await asyncio.gather(*(run(k, v) for k, v in jobs.items()))
    print('PASS 3 real Hermes, API, MCP, private Wiki searches and isolated model inputs (model simulated)')


if __name__ == '__main__':
    asyncio.run(main())
