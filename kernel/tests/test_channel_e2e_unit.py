"""Unit tests for Feishu + personal WeChat E2E channel wiring, split runtime key, and 409 conflict."""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.api.routes import agents_hub
from app.core.config import Settings
from app.schemas.steward import StewardResolveContextIn
from app.services import assistant_jobs


def test_settings_effective_hermes_runtime_defaults_and_split():
    s1 = Settings(hermes_agent_url='http://hermes-agent:8080', hermes_agent_key='a' * 40)
    assert s1.effective_hermes_url == 'http://hermes-agent:8080'
    assert s1.effective_hermes_key == 'a' * 40
    assert s1.effective_hermes_runtime_url == 'http://hermes-agent:8080'
    assert s1.effective_hermes_runtime_key == 'a' * 40

    s2 = Settings(
        hermes_agent_url='http://hermes-agent:8080',
        hermes_agent_key='a' * 40,
        hermes_runtime_url='http://hermes-private:8080/',
        hermes_runtime_key='r' * 40,
    )
    assert s2.effective_hermes_url == 'http://hermes-agent:8080'
    assert s2.effective_hermes_runtime_url == 'http://hermes-private:8080'
    assert s2.effective_hermes_runtime_key == 'r' * 40


def test_require_feishu_service_accepts_both_channel_and_runtime_keys(monkeypatch):
    cfg = Settings(hermes_agent_key='c' * 40, hermes_runtime_key='r' * 40)
    monkeypatch.setattr(agents_hub, 'get_settings', lambda: cfg)

    agents_hub._require_feishu_service(SimpleNamespace(headers={'x-feishu-service-key': 'c' * 40}))
    agents_hub._require_feishu_service(SimpleNamespace(headers={'x-feishu-service-key': 'r' * 40}))
    with pytest.raises(HTTPException) as exc:
        agents_hub._require_feishu_service(SimpleNamespace(headers={'x-feishu-service-key': 'x' * 40}))
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_request_turn_accepts_weixin_dm_and_rejects_email():
    mount_id = uuid.uuid4()
    principal = SimpleNamespace(
        tenant_id=uuid.uuid4(),
        agent_token=SimpleNamespace(id=uuid.uuid4()),
    )
    access = SimpleNamespace(binding=SimpleNamespace(id=uuid.uuid4()))

    wx_ctx = StewardResolveContextIn(
        platform='weixin_dm',
        external_chat_id='wx_user_1',
        sender_external_id='wx_user_1',
        target_mount_id=mount_id,
    )
    with (
        patch.object(assistant_jobs, 'resolve_steward_context', new=AsyncMock(return_value=access)),
        patch.object(assistant_jobs, 'plugin_features', new=AsyncMock(return_value={})),
    ):
        # Reaching 503 proves weixin_dm passed the platform guard (instead of 403 denied)
        with pytest.raises(HTTPException) as exc:
            await assistant_jobs.request_turn(AsyncMock(), principal, wx_ctx, '你好', 'evt-1')
        assert exc.value.status_code == 503

    email_ctx = StewardResolveContextIn(
        platform='email',
        external_chat_id='a@b.com',
        sender_external_id='a@b.com',
        target_mount_id=mount_id,
    )
    with patch.object(assistant_jobs, 'resolve_steward_context', new=AsyncMock(return_value=access)):
        with pytest.raises(HTTPException) as exc:
            await assistant_jobs.request_turn(AsyncMock(), principal, email_ctx, '你好', 'evt-2')
        assert exc.value.status_code == 403


def test_hermes_runtime_source_allows_weixin_dm():
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    runtime_src = (root / 'integrations' / 'hermes-drawer-hub' / 'hermes_runtime.py').read_text(encoding='utf-8')
    turn_src = (root / 'integrations' / 'hermes-drawer-hub' / 'turn.py').read_text(encoding='utf-8')
    hub_src = (root / 'kernel' / 'app' / 'api' / 'routes' / 'agents_hub.py').read_text(encoding='utf-8')
    assert '"weixin_dm"' in runtime_src
    assert 'job.get("platform", "feishu")' in turn_src
    assert 'def _upsert_dm_pairing(' in hub_src
    assert "owner_mode = 'self_runtime' if mount.runtime_type == 'self_runtime' else 'external_steward'" in hub_src
    assert "platform='weixin_dm'" in hub_src
