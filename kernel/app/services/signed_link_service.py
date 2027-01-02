"""Short-lived HMAC-signed asset preview/thumbnail links (never expose internal MinIO)."""
from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from urllib.parse import urlencode

from app.core.config import get_settings
from app.core.platform_limits import default_limit

DEFAULT_SIGNED_LINK_TTL = default_limit('signed_link_ttl_seconds')
VALID_LINK_KINDS = frozenset({'preview', 'thumbnail', 'download'})


def _signing_key() -> bytes:
    secret = get_settings().jwt_secret_key or ''
    return hashlib.sha256(f'drawer-hub-asset-link:{secret}'.encode('utf-8')).digest()


def _sign(asset_id: uuid.UUID, user_id: uuid.UUID, kind: str, exp: int) -> str:
    msg = f'{asset_id}|{user_id}|{kind}|{exp}'.encode('utf-8')
    return hmac.new(_signing_key(), msg, hashlib.sha256).hexdigest()[:40]


def make_signed_asset_path(
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    kind: str = 'preview',
    ttl_seconds: int = DEFAULT_SIGNED_LINK_TTL,
    now_ts: int | None = None,
) -> str:
    """Return a relative API path with short-lived HMAC signature."""
    if kind not in VALID_LINK_KINDS:
        raise ValueError(f'Unsupported link kind: {kind}')
    ttl = max(30, min(int(ttl_seconds), 3600))
    exp = int(now_ts if now_ts is not None else time.time()) + ttl
    sig = _sign(asset_id, user_id, kind, exp)
    route = 'signed-thumbnail' if kind == 'thumbnail' else ('signed-download' if kind == 'download' else 'signed-preview')
    qs = urlencode({'uid': str(user_id), 'exp': str(exp), 'sig': sig})
    return f'/api/v1/assets/{asset_id}/{route}?{qs}'


def make_signed_asset_url(
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    kind: str = 'preview',
    ttl_seconds: int = DEFAULT_SIGNED_LINK_TTL,
    base_url: str | None = None,
) -> str:
    """Return full public URL when PUBLIC_BASE_URL is configured, else relative path."""
    path = make_signed_asset_path(asset_id, user_id, kind=kind, ttl_seconds=ttl_seconds)
    root = (get_settings().public_base_url if base_url is None else base_url).strip().rstrip('/')
    return f'{root}{path}' if root else path


def verify_signed_asset_token(
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    exp: int,
    sig: str,
    *,
    now_ts: int | None = None,
) -> bool:
    """Verify HMAC signature and expiry in constant time."""
    if kind not in VALID_LINK_KINDS or not sig:
        return False
    cur = int(now_ts if now_ts is not None else time.time())
    if exp <= cur:
        return False
    expected = _sign(asset_id, user_id, kind, exp)
    return hmac.compare_digest(expected, sig)


def _sign_artifact(artifact_id: uuid.UUID, tenant_id: uuid.UUID, user_id: uuid.UUID, exp: int) -> str:
    msg = f'runtime_artifact|{artifact_id}|{tenant_id}|{user_id}|{exp}'.encode('utf-8')
    return hmac.new(_signing_key(), msg, hashlib.sha256).hexdigest()[:40]


def make_signed_artifact_path(
    artifact_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    filename: str = 'artifact.bin',
    mime_type: str = 'application/octet-stream',
    ttl_seconds: int = DEFAULT_SIGNED_LINK_TTL,
    now_ts: int | None = None,
) -> str:
    ttl = max(30, min(int(ttl_seconds), 3600))
    exp = int(now_ts if now_ts is not None else time.time()) + ttl
    sig = _sign_artifact(artifact_id, tenant_id, user_id, exp)
    qs = urlencode({
        'tid': str(tenant_id), 'uid': str(user_id), 'exp': str(exp), 'sig': sig,
        'name': (filename or 'artifact.bin')[:120], 'mime': (mime_type or 'application/octet-stream')[:120],
    })
    return f'/api/v1/stewards/runtime/artifacts/{artifact_id}?{qs}'


def verify_signed_artifact_token(
    artifact_id: uuid.UUID,
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    exp: int,
    sig: str,
    *,
    now_ts: int | None = None,
) -> bool:
    if not sig:
        return False
    cur = int(now_ts if now_ts is not None else time.time())
    if exp <= cur:
        return False
    expected = _sign_artifact(artifact_id, tenant_id, user_id, exp)
    return hmac.compare_digest(expected, sig)
