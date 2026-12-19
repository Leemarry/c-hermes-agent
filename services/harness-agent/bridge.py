"""Mount one harness engine as a steward of the drawer hub.

The bridge never trusts caller-supplied identity: it replays the four trusted
channel context fields into ``steward_resolve_context`` on every turn, refuses to
run when the hub denies the context, and hands the engine only the tools the hub
returned for that context.

Usage::

    python bridge.py probe
    python bridge.py ask --text "总结一下本群最近的上新"

Environment: ``DRAWER_HUB_URL``, ``DRAWER_AGENT_TOKEN``, ``STEWARD_CONTEXT_JSON``,
``ENGINE_KIND=native|self`` plus the engine-specific keys documented in README.md.
``self`` routes model calls through the hub runtime proxy by default.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from engine import Engine, EngineError, MCPClient, MCPError, build_engine

CONTEXT_FIELDS = ("platform", "external_chat_id", "sender_external_id", "target_mount_id")
MODES = ("group_mode", "dm_mode", "personal_hosted_mode")
RESOLVE_TOOL = "steward_resolve_context"
DEFAULT_HUB_URL = "http://localhost:8100"


def load_context(raw: str | None) -> dict[str, str]:
    """Validate exactly the four fields a trusted channel adapter may supply."""
    if not raw:
        raise EngineError("必须提供 STEWARD_CONTEXT_JSON")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EngineError("STEWARD_CONTEXT_JSON 不是合法 JSON") from exc
    if not isinstance(parsed, dict):
        raise EngineError("STEWARD_CONTEXT_JSON 必须是对象")
    context: dict[str, str] = {}
    for field in CONTEXT_FIELDS:
        value = parsed.get(field)
        if (
            not isinstance(value, str)
            or not value
            or len(value) > 255
            or any(ch.isspace() for ch in value)
        ):
            raise EngineError(f"上下文缺少合法字段 {field}")
        context[field] = value
    try:
        uuid.UUID(context["target_mount_id"])
    except ValueError as exc:
        raise EngineError("target_mount_id 必须是合法 UUID") from exc
    return context


class HarnessBridge:
    """Resolve a steward context with the hub, then delegate to one engine."""

    def __init__(
        self,
        client: MCPClient,
        context: Mapping[str, str],
        *,
        kind: str,
        env: Mapping[str, str],
    ) -> None:
        self.client = client
        self.context = dict(context)
        self.kind = kind
        self.env = env

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> HarnessBridge:
        source = os.environ if env is None else env
        token = (source.get("DRAWER_AGENT_TOKEN") or "").strip()
        hub_url = (source.get("DRAWER_HUB_URL") or DEFAULT_HUB_URL).strip() or DEFAULT_HUB_URL
        return cls(
            MCPClient(hub_url, token),
            load_context(source.get("STEWARD_CONTEXT_JSON")),
            kind=(source.get("ENGINE_KIND") or "self").strip().lower(),
            env=source,
        )

    def __repr__(self) -> str:
        return f"HarnessBridge(kind={self.kind!r}, {self.client!r})"

    @property
    def hub_url(self) -> str:
        return self.client.hub_url

    def resolve(self) -> dict[str, Any]:
        """Fail closed: no mode, no drawers or no tools means no work."""
        resolved = self.client.call_tool(RESOLVE_TOOL, self.context, self.context)
        if not isinstance(resolved, dict):
            raise EngineError("steward_resolve_context 返回无效结果")
        mode = resolved.get("mode")
        if mode not in MODES:
            raise EngineError("中枢未返回有效会话模式")
        drawers = resolved.get("drawer_ids")
        if not isinstance(drawers, list) or not drawers:
            raise EngineError("当前上下文没有任何可访问抽屉")
        tools = resolved.get("allowed_tools")
        if not isinstance(tools, list):
            raise EngineError("中枢未返回允许使用的工具")
        return resolved

    def engine(self, resolved: Mapping[str, Any]) -> Engine:
        tools = [str(tool) for tool in resolved.get("allowed_tools") or []]
        return build_engine(
            self.kind, client=self.client, context=self.context, allowed_tools=tools, env=self.env
        )

    def probe(self) -> dict[str, Any]:
        info = self.client.initialize()
        resolved = self.resolve()
        engine = self.engine(resolved)
        return {
            "hub": self.hub_url,
            "mode": resolved["mode"],
            "drawers": len(resolved["drawer_ids"]),
            "allowed_tools": resolved["allowed_tools"],
            "engine": engine.name,
            "engine_ready": engine.available(),
            "protocol": info.get("protocolVersion"),
        }

    def ask(self, prompt: str) -> str:
        resolved = self.resolve()
        engine = self.engine(resolved)
        return engine.ask(prompt)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把原生 Harness 或自研引擎挂成中枢管家")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("probe", help="校验中枢握手、上下文解析与引擎可用性")
    ask = sub.add_parser("ask", help="在本次上下文内让引擎回答一个问题")
    ask.add_argument("--text", required=True)
    args = parser.parse_args(argv)

    try:
        bridge = HarnessBridge.from_env()
        if args.command == "probe":
            print(json.dumps(bridge.probe(), ensure_ascii=False, indent=2))
        else:
            print(bridge.ask(args.text))
    except (EngineError, MCPError) as exc:
        print(f"[harness-bridge] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI shim
    raise SystemExit(main())
