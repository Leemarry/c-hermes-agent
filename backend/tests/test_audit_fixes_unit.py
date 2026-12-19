"""Pure unit tests for the architecture/security audit fixes (no database required)."""
import uuid
import pytest

from app.core.net_guard import ip_is_forbidden, validate_host_resolution
from app.services.permission_service import AGENT_CAPABILITY_SCOPES
from app.services.push_throttle_service import compute_fingerprint
from app.services.signed_link_service import make_signed_asset_path, verify_signed_asset_token
from app.services.skill_library_service import _safe_int
import ipaddress


def test_share_scope_registered():
    keys = {item['scope_key'] for item in AGENT_CAPABILITY_SCOPES}
    assert 'file:share' in keys


def test_push_fingerprint_varies_by_asset_id():
    a = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-a')
    b = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-b')
    c = compute_fingerprint('asset.updated', 'd1', 'same summary', 'asset-a')
    assert a != b
    assert a == c


def test_net_guard_blocks_private_and_metadata_addresses():
    assert ip_is_forbidden(ipaddress.ip_address('127.0.0.1'))
    assert ip_is_forbidden(ipaddress.ip_address('10.0.0.8'))
    assert ip_is_forbidden(ipaddress.ip_address('169.254.169.254'))
    assert ip_is_forbidden(ipaddress.ip_address('::1'))
    assert ip_is_forbidden(ipaddress.ip_address('::ffff:127.0.0.1'))
    assert not ip_is_forbidden(ipaddress.ip_address('8.8.8.8'))
    assert not ip_is_forbidden(ipaddress.ip_address('10.0.0.8'), allow_private=True)
    assert ip_is_forbidden(ipaddress.ip_address('169.254.169.254'), allow_private=True)


@pytest.mark.asyncio
async def test_validate_host_resolution_rejects_literal_private_host():
    with pytest.raises(ValueError):
        await validate_host_resolution('169.254.169.254', 443, allow_private=False)
    with pytest.raises(ValueError):
        await validate_host_resolution('127.0.0.1', 587, allow_private=True)
    assert await validate_host_resolution('8.8.8.8', 443, allow_private=False) == ['8.8.8.8']


def test_signed_link_kind_enforced_and_verifies():
    aid = uuid.uuid4(); uid = uuid.uuid4()
    with pytest.raises(ValueError):
        make_signed_asset_path(aid, uid, kind='raw')
    path = make_signed_asset_path(aid, uid, kind='download', ttl_seconds=120, now_ts=1000)
    assert '/signed-download?' in path
    query = dict(pair.split('=', 1) for pair in path.split('?', 1)[1].split('&'))
    assert verify_signed_asset_token(aid, uid, 'download', int(query['exp']), query['sig'], now_ts=1001)
    assert not verify_signed_asset_token(aid, uid, 'preview', int(query['exp']), query['sig'], now_ts=1001)
    assert not verify_signed_asset_token(aid, uid, 'download', int(query['exp']), query['sig'], now_ts=int(query['exp']) + 1)


def test_safe_int_rejects_malformed_template_values():
    assert _safe_int('abc', 30, 0) == 30
    assert _safe_int(None, 20, 1) == 20
    assert _safe_int(True, 20, 1) == 20
    assert _safe_int('15', 30, 0) == 15
    assert _safe_int(-5, 20, 1) == 1
