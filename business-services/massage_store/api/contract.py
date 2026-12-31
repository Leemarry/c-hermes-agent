"""Declarative MCP tool metadata owned by this business service (no Kernel import)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class BizMcpToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any] = field(default_factory=dict)
    required_scopes: tuple[str, ...] = ()
    required_permission: str | None = None
    allow_in_group: bool = False
    handler: Any = None
