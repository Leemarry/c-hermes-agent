"""Execute with python3 tests/sandbox_probe.py on a Linux bwrap host."""
import asyncio
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/services'))
from runtime_layers import BwrapSandboxRunner, LocalDirStateStore


async def main():
    with TemporaryDirectory() as tmp:
        os.environ['CP_TEST_HOST_SECRET'] = 'must-never-be-readable'
        store = LocalDirStateStore(Path(tmp))
        other = store.ensure('org', 'two') / 'secret'
        other.write_text('other')
        probe = '''
import os, socket, pathlib, sys
assert os.getuid() > 10000
assert not any('CP_TEST_HOST_SECRET' in e for e in os.environ)
assert not pathlib.Path('/etc/shadow').exists()
assert not pathlib.Path(sys.argv[1]).exists()
assert not pathlib.Path('/workspace/../two/secret').exists()
for host, port in [('169.254.169.254', 80), ('10.0.0.1', 5432), ('172.17.0.1', 6379), ('192.168.1.1', 9000)]:
    try:
        socket.create_connection((host, port), .3)
    except OSError:
        continue
    raise AssertionError('private network reachable')
pathlib.Path('ok').write_text('private')
print('isolated uid', os.getuid())
'''
        runner = BwrapSandboxRunner(store, timeout_seconds=10)
        code, out, err = await runner.run('org', 'one', ['/usr/bin/python3', '-c', probe, str(other)])
        assert code == 0, err
        assert (store.root('org', 'one') / 'ok').read_text() == 'private'
        assert other.read_text() == 'other'
        print(out.strip(), 'environment, filesystem, network checks passed')


if __name__ == '__main__':
    asyncio.run(main())
