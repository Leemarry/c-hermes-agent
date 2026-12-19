import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
DEFAULT_TENANT_ID_STR = str(DEFAULT_TENANT_ID)
DEFAULT_TENANT_SLUG = "default"

_current_tenant_id: ContextVar[uuid.UUID | None] = ContextVar(
    "current_tenant_id", default=None
)
_tenant_bypass: ContextVar[bool] = ContextVar("tenant_bypass", default=False)


def normalize_tenant_id(value: uuid.UUID | str | None) -> uuid.UUID:
    if value is None:
        return DEFAULT_TENANT_ID
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


def get_current_tenant_id() -> uuid.UUID:
    return _current_tenant_id.get() or DEFAULT_TENANT_ID


def set_tenant_context(tenant_id: uuid.UUID | str | None):
    return _current_tenant_id.set(normalize_tenant_id(tenant_id))


def reset_tenant_context(token) -> None:
    _current_tenant_id.reset(token)


@contextmanager
def tenant_scope(tenant_id: uuid.UUID | str | None) -> Iterator[uuid.UUID]:
    normalized = normalize_tenant_id(tenant_id)
    token = _current_tenant_id.set(normalized)
    try:
        yield normalized
    finally:
        _current_tenant_id.reset(token)


def is_tenant_bypassed() -> bool:
    return _tenant_bypass.get()


@contextmanager
def tenant_bypass_scope() -> Iterator[None]:
    token = _tenant_bypass.set(True)
    try:
        yield
    finally:
        _tenant_bypass.reset(token)
