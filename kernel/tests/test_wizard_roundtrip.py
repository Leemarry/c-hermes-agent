import json
import shutil
import subprocess
from pathlib import Path
import pytest
from test_agents_hub import HUB
from test_phase1_invariants import auth_headers, login_user

FRONTEND = Path(__file__).resolve().parents[2] / 'web-console'
NODE = shutil.which('node')


@pytest.fixture(scope='module')
def wizard_requests():
    """Exercise the actual TS serializer on the full-stack server, with no browser or real model."""
    if not NODE or not (FRONTEND / 'src/components/agentHubLogic.ts').is_file():
        pytest.skip('Full-stack wizard check requires the web-console tree and Node 22.6+')
    version = subprocess.check_output([NODE, '--version'], encoding='utf-8').strip()
    if tuple(map(int, version.lstrip('v').split('.')[:2])) < (22, 6):
        pytest.skip('Wizard serializer needs TypeScript stripping in Node 22.6+')
    script = "\n        import {applyRolePreset, buildWizardRequest} from './src/components/agentHubLogic.ts';\n        const scenarios = [[], ['lookup'], ['lookup', 'knowledge', 'collab', 'approve']];\n        console.log(JSON.stringify(scenarios.map((scenario_ids, i) => {\n            const req = buildWizardRequest({\n                ...applyRolePreset('pm'), name: 'Contract ' + i, scenario_ids,\n                confirmed_in_web: scenario_ids.length > 0, drawer_ids: [],\n            });\n            if (!req.ok) throw Error(req.error);\n            return req.payload;\n        })));\n    "
    return json.loads(
        subprocess.check_output(
            [NODE, '--experimental-strip-types', '--input-type=module', '-e', script],
            cwd=FRONTEND,
            encoding='utf-8',
            timeout=15,
        )
    )


async def test_frontend_wizard_roundtrip(client, wizard_requests):
    zhang_web, _ = await login_user(client, 'zhangsan', 'User@123456')
    headers = auth_headers(zhang_web)
    expected = [
        set(),
        {'file:read'},
        {
            'file:read',
            'kb:search',
            'drawer:create_collab',
            'access:approve_owned',
            'governance:approve_access',
            'governance:approve_content',
        },
    ]
    ids = []
    for payload, enabled in zip(wizard_requests, expected, strict=True):
        r = await client.post(f'{HUB}/wizard', headers=headers, json=payload)
        assert r.status_code == 201
        item = r.json()
        ids.append(item['id'])
        assert {g['scope_key'] for g in item['delegation_grants'] if g['is_enabled']} == enabled
    assert len(set(ids)) == 3
    url = '/api/v1/agents/tokens/' + item['service_agent_token_id'] + '/delegations'
    change = {'grants': [{'scope_key': 'file:read', 'is_enabled': False}]}
    for confirm, code in [(False, 400), (True, 200)]:
        resp = await client.put(url, headers=headers, json={**change, 'confirmed_in_web': confirm})
        assert resp.status_code == code
        if confirm:
            expected[-1].remove('file:read')
        r = await client.get(HUB, headers=headers)
        assert r.status_code == 200
        items = {a['id']: a for a in r.json()}
        for mid, enabled in zip(ids, expected, strict=True):
            grants = items[mid]['delegation_grants']
            assert {g['scope_key'] for g in grants if g['is_enabled']} == enabled
