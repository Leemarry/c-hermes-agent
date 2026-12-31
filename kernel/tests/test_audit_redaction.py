from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.deps import get_current_principal
from app.api.routes.audit import router
from app.core.redaction import redact_secrets
from app.db.session import get_db


def test_audit_log_redaction_keeps_double_signature_metadata():
    detail = {
        'agent_token_id': 'credential-id',
        'delegation_grant_id': 'grant-id',
        'headers': {'authorization': 'unrecognized-token'},
        'sig': 'structured-signature',
        'values': [
            'https://invalid.test/get?uid=a&exp=123&sig=download-signature',
            'https://invalid.test/get?X-Amz-Signature=storage-signature&X-Amz-Security-Token=storage-token',
            'Bearer sample-opaque-bearer',
            'sk-sample-model-key',
            'dh_ag_sample_drawer_key',
            'client_token=provider-specific-token',
            'design=button',
        ],
    }
    expected = {
        'agent_token_id': 'credential-id',
        'delegation_grant_id': 'grant-id',
        'headers': {'authorization': '[REDACTED]'},
        'sig': '[REDACTED]',
        'values': [
            'https://invalid.test/get?uid=a&exp=123&sig=[REDACTED]',
            'https://invalid.test/get?X-Amz-Signature=[REDACTED]&X-Amz-Security-Token=[REDACTED]',
            'Bearer [REDACTED]',
            '[REDACTED]',
            '[REDACTED]',
            'client_token=[REDACTED]',
            'design=button',
        ],
    }
    assert redact_secrets(detail) == expected
    assert redact_secrets(expected) == expected


@pytest.mark.asyncio
async def test_audit_query_rejects_agent_before_reading_logs():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_current_principal] = lambda: SimpleNamespace(auth_mode='agent_api')

    def unexpected_db():
        raise AssertionError('Agent request reached audit database dependency')

    app.dependency_overrides[get_db] = unexpected_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        assert (await client.get('/audit/logs')).status_code == 403
