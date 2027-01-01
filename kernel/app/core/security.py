import base64
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
import bcrypt
import jwt
from cryptography.fernet import Fernet
from app.core.config import get_settings


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode('utf-8'), salt).decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))


def create_access_token(subject: str, extra_claims: dict[str, Any] | None = None) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.jwt_expire_minutes)
    payload: dict[str, Any] = {
        'sub': subject,
        'iat': int(now.timestamp()),
        'exp': int(expire.timestamp()),
        'jti': secrets.token_hex(12),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


def generate_agent_token() -> tuple[str, str]:
    """Return (raw_token, sha256_hash). Raw token is only shown once upon creation."""
    raw = f'dh_ag_{secrets.token_urlsafe(32)}'
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()
    return (raw, digest)


def hash_agent_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode('utf-8')).hexdigest()


def _get_fernet() -> Fernet:
    settings = get_settings()
    if settings.model_encryption_key:
        raw_key = settings.model_encryption_key.encode('utf-8')
        try:
            return Fernet(raw_key)
        except Exception:
            derived = hashlib.sha256(raw_key).digest()
            return Fernet(base64.urlsafe_b64encode(derived))
    derived = hashlib.sha256(settings.jwt_secret_key.encode('utf-8')).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_secret(plaintext: str) -> str:
    if not plaintext:
        return ''
    return _get_fernet().encrypt(plaintext.encode('utf-8')).decode('utf-8')


def decrypt_secret(ciphertext: str) -> str:
    if not ciphertext:
        return ''
    return _get_fernet().decrypt(ciphertext.encode('utf-8')).decode('utf-8')


def mask_secret(plaintext: str) -> str:
    if not plaintext:
        return ''
    if len(plaintext) <= 8:
        return '*' * len(plaintext)
    return f'{plaintext[:4]}****{plaintext[-4:]}'


def service_token_matches(provided: str | None) -> bool:
    """Constant-time check for the single internal service credential."""
    expected = get_settings().internal_service_token or ''
    if not expected or not provided:
        return False
    return secrets.compare_digest(provided.encode('utf-8'), expected.encode('utf-8'))
