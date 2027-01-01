from enum import Enum


class AuthMode(str, Enum):
    """Canonical audit/auth modes for request principals and background workers."""

    WEB_SESSION = 'web_session'
    AGENT_API = 'agent_api'
    AGENT_MCP = 'agent_mcp'
    SIGNED_LINK = 'signed_link'
    SYSTEM_WORKER = 'system_worker'
