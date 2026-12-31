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
    """Standalone principal mirror validated by Kernel /auth/me and /internal/biz/authorize."""

    user: LocalUser
    tenant_id: uuid.UUID
    auth_mode: str = 'web_session'
    token: str = ''
    agent_token: object | None = None
    mount_id: str | None = None
    ip_address: str | None = None
    permissions: set[str] = field(default_factory=set)

    @property
    def agent_token_id(self) -> uuid.UUID | None:
        token_id = getattr(self.agent_token, 'id', None)
        return token_id if isinstance(token_id, uuid.UUID) else None
