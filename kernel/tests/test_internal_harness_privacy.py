"""Unit tests for Kernel's authoritative Harness privacy exit gate."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes import internal_harness as ih


def _make_principal():
    tenant_id = uuid.uuid4()
    user = SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id, global_role='employee')
    return SimpleNamespace(
        user=user,
        tenant_id=tenant_id,
        auth_mode='web',
        agent_token=None,
        ip_address='127.0.0.1',
    )


def test_require_service_token_rejects_missing_or_wrong(monkeypatch):
    monkeypatch.setattr(ih, 'get_settings', lambda: SimpleNamespace(internal_service_token='secret-token-32-chars-minimum-000'))
    ih._require_service_token('secret-token-32-chars-minimum-000')
    with pytest.raises(HTTPException) as exc1:
        ih._require_service_token('')
    assert exc1.value.status_code == 401
    with pytest.raises(HTTPException) as exc2:
        ih._require_service_token('wrong-token')
    assert exc2.value.status_code == 401


def test_effective_max_privacy_mode_never_trusts_external_for_local_only():
    local_p = SimpleNamespace(is_local_private=True)
    cloud_p = SimpleNamespace(is_local_private=False)
    assert ih._effective_max_privacy_mode(local_p, 'kernel_default') == ('local_only', True)
    assert ih._effective_max_privacy_mode(local_p, 'external') == ('cloud_allowed', False)
    assert ih._effective_max_privacy_mode(cloud_p, 'kernel_default') == ('cloud_allowed', False)
    assert ih._effective_max_privacy_mode(None, 'kernel_default') == ('cloud_allowed', False)


@pytest.mark.asyncio
async def test_harness_search_blocks_disabled_and_local_only_on_cloud_model(monkeypatch):
    monkeypatch.setattr(ih, 'get_settings', lambda: SimpleNamespace(internal_service_token='svc-tok'))
    principal = _make_principal()
    drawer_id = uuid.uuid4()

    db = AsyncMock()
    db.commit = AsyncMock()

    # 1. disabled drawer is always blocked even when tenant default model is local_private
    db.scalar = AsyncMock(return_value=SimpleNamespace(id=drawer_id, ai_privacy_mode='disabled'))
    with (
        patch.object(ih, '_choose_default_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=True))),
        patch.object(ih, 'resolve_drawer_access', new=AsyncMock(return_value=SimpleNamespace(has_access=True, via_audit_ticket=False))),
        patch.object(ih, 'federated_hybrid_search', new=AsyncMock(return_value=([{'title': 'SECRET'}], []))) as search_mock,
        patch.object(ih, 'record_audit', new=AsyncMock()) as audit_mock,
    ):
        out = await ih.harness_privacy_gated_search(
            ih.HarnessSearchRequest(query='机密', drawer_id=drawer_id, model_source='kernel_default'),
            principal=principal, db=db, x_service_token='svc-tok',
        )
        assert out['privacy_blocked'] is True
        assert out['hits'] == []
        assert '禁止 AI 读取' in (out['blocked_reason'] or '')
        search_mock.assert_not_called()
        assert audit_mock.await_args.kwargs['result'] == 'denied_privacy'

    # 2. local_only drawer is blocked when tenant default model is cloud (is_local_private=False)
    db.scalar = AsyncMock(return_value=SimpleNamespace(id=drawer_id, ai_privacy_mode='local_only'))
    with (
        patch.object(ih, '_choose_default_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=False))),
        patch.object(ih, 'resolve_drawer_access', new=AsyncMock(return_value=SimpleNamespace(has_access=True, via_audit_ticket=False))),
        patch.object(ih, 'federated_hybrid_search', new=AsyncMock(return_value=([{'title': 'LOCAL'}], []))) as search_mock,
        patch.object(ih, 'record_audit', new=AsyncMock()),
    ):
        out = await ih.harness_privacy_gated_search(
            ih.HarnessSearchRequest(query='合同', drawer_id=drawer_id, model_source='kernel_default'),
            principal=principal, db=db, x_service_token='svc-tok',
        )
        assert out['privacy_blocked'] is True
        assert out['hits'] == []
        assert out['max_privacy_mode'] == 'cloud_allowed'
        search_mock.assert_not_called()

    # 3. local_only drawer passes max_privacy_mode='local_only' ONLY when DB provider is_local_private=True
    with (
        patch.object(ih, '_choose_default_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=True))),
        patch.object(ih, 'resolve_drawer_access', new=AsyncMock(return_value=SimpleNamespace(has_access=True, via_audit_ticket=False))),
        patch.object(ih, 'federated_hybrid_search', new=AsyncMock(return_value=([{'title': 'LOCAL_OK'}], ['合同']))) as search_mock,
        patch.object(ih, 'record_audit', new=AsyncMock()),
    ):
        out = await ih.harness_privacy_gated_search(
            ih.HarnessSearchRequest(query='合同', drawer_id=drawer_id, model_source='kernel_default'),
            principal=principal, db=db, x_service_token='svc-tok',
        )
        assert out['privacy_blocked'] is False
        assert out['max_privacy_mode'] == 'local_only'
        assert out['is_local_private'] is True
        assert len(out['hits']) == 1
        assert search_mock.await_args.kwargs['agent'] is True
        assert search_mock.await_args.kwargs['published_only'] is True
        assert search_mock.await_args.kwargs['max_privacy_mode'] == 'local_only'

    # 4. Multi-drawer query (drawer_id=None) with external/env model caps SQL search at cloud_allowed
    with (
        patch.object(ih, '_choose_default_text_provider', new=AsyncMock(return_value=SimpleNamespace(is_local_private=True))),
        patch.object(ih, 'federated_hybrid_search', new=AsyncMock(return_value=([], []))) as search_mock,
        patch.object(ih, 'record_audit', new=AsyncMock()),
    ):
        out = await ih.harness_privacy_gated_search(
            ih.HarnessSearchRequest(query='汇总', drawer_id=None, model_source='external'),
            principal=principal, db=db, x_service_token='svc-tok',
        )
        assert out['max_privacy_mode'] == 'cloud_allowed'
        assert out['is_local_private'] is False
        assert search_mock.await_args.kwargs['max_privacy_mode'] == 'cloud_allowed'
