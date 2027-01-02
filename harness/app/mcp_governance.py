"""Harness-side defense-in-depth external MCP tool pruning strictly bound to AgentDelegationGrant."""
from __future__ import annotations

from typing import Any


def prune_external_tools_by_delegation(
    tools: list[dict[str, Any]],
    *,
    granted_scopes: set[str] | list[str] | None,
    allowed_server_ids: set[str] | list[str] | None = None,
    privacy_mode: str = 'cloud_allowed',
) -> dict[str, Any]:
    """Filter external MCP tools so only explicitly delegated, privacy-permitted tools remain."""
    raw = [t for t in (tools or []) if isinstance(t, dict)]
    if str(privacy_mode or '').strip().lower() == 'disabled':
        return {
            'tools': [],
            'pruned_count': len(raw),
            'privacy_blocked': True,
        }
    scopes = {str(s).strip() for s in (granted_scopes or []) if str(s).strip()}
    srv_filter = (
        {str(s).strip() for s in allowed_server_ids if str(s).strip()}
        if allowed_server_ids is not None
        else None
    )
    kept: list[dict[str, Any]] = []
    pruned = 0
    for item in raw:
        req_scope = str(item.get('required_scope') or 'mcp:external:call').strip()
        srv_id = str(item.get('server_id') or '').strip()
        if req_scope not in scopes:
            pruned += 1
            continue
        if srv_filter is not None and srv_id not in srv_filter:
            pruned += 1
            continue
        kept.append(item)
    return {
        'tools': kept,
        'pruned_count': pruned,
        'privacy_blocked': False,
    }
