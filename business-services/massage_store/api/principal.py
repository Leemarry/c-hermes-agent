"""Local principal mirror populated from Kernel /internal/biz/context (no Kernel DB access)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class LocalUser:
    id: uuid.UUID
    tenant_id: uuid.UUID
    username: str = ''
    display_name: str = ''
    global_role: str = 'employee'
    status: str = 'active'


@dataclass
class AuthPrincipal:
    """Per-request business-service principal; lazy-loaded exactly once from Kernel /context."""

    token: str = ''
    user: LocalUser | None = None
    tenant_id: uuid.UUID | None = None
    permissions: set[str] = field(default_factory=set)
    accessible_drawer_ids: set[uuid.UUID] = field(default_factory=set)
    grant_id: uuid.UUID | None = None
    context_loaded: bool = False
    checked_scopes: dict[str, uuid.UUID | None] = field(default_factory=dict)
