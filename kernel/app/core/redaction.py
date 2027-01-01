import re
from typing import Any

SENSITIVE_KEY_PARTS = (
    'password',
    'passwd',
    'secret',
    'api_key',
    'apikey',
    'private_key',
    'authorization',
    'credential',
    'cookie',
    'encryption_key',
    'encrypt_key',
    'access_token',
    'refresh_token',
    'bot_token',
    'tenant_token',
    'app_token',
    'verification_token',
    'device_code',
    'qr_code',
    'user_code',
    'oauth_code',
    'code_verifier',
    'state_hash',
)
SENSITIVE_EXACT_KEYS = {
    'token',
    'state',
    'code',
    'password',
    'secret',
    'api_key',
    'authorization',
    'sig',
    'x-amz-signature',
    'x-amz-security-token',
}
SAFE_TOKEN_ID_KEYS = {
    'agent_token_id',
    'delegation_grant_id',
    'mount_id',
    'token_id',
    'service_agent_token_id',
}
_TOKEN_RE = re.compile('\\bdh_ag_[A-Za-z0-9_\\-]+')
_BEARER_RE = re.compile('(?i)\\bBearer\\s+[A-Za-z0-9._~+/=-]+')
_QUERY_SECRET_RE = re.compile(
    '(?i)((?:access_token|refresh_token|id_token|x-amz-security-token|token|api_key|apikey|key|secret|app_secret|client_secret|password|passwd|code|state|device_code|user_code|(?<![\\w-])(?:sig|x-amz-signature))=)[^&\\s\\"\']+'
)
_KEYLIKE_RE = re.compile('\\b(?:sk|pk|rk)-[A-Za-z0-9_\\-]{8,}')
_REDACTED = '[REDACTED]'


def is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    if lowered in SAFE_TOKEN_ID_KEYS:
        return False
    if lowered in SENSITIVE_EXACT_KEYS:
        return True
    if lowered.endswith('_id') and 'secret' not in lowered and ('token' not in lowered):
        return False
    return any((part in lowered for part in SENSITIVE_KEY_PARTS))


def redact_text(value: str) -> str:
    if not isinstance(value, str) or not value:
        return value
    cleaned = _TOKEN_RE.sub(_REDACTED, value)
    cleaned = _BEARER_RE.sub(f'Bearer {_REDACTED}', cleaned)
    cleaned = _QUERY_SECRET_RE.sub(lambda match: f'{match.group(1)}{_REDACTED}', cleaned)
    cleaned = _KEYLIKE_RE.sub(_REDACTED, cleaned)
    return cleaned


def redact_secrets(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if is_sensitive_key(key_text):
                result[key_text] = _REDACTED
            else:
                result[key_text] = redact_secrets(item)
        return result
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    if isinstance(value, tuple):
        return tuple((redact_secrets(item) for item in value))
    return value


def strip_sensitive_keys(value: Any) -> Any:
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if is_sensitive_key(key_text):
                continue
            result[key_text] = strip_sensitive_keys(item)
        return result
    if isinstance(value, list):
        return [strip_sensitive_keys(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value
