"""Shared bounded tool-calling agent brain for Web chat and mounted channel runtimes."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.models.drawer import Drawer
from app.models.org import User
from app.models.steward import AgentPersona, StewardMount
from app.models.wiki_and_ai import AgentDelegationGrant, WikiPage
from app.services.permission_service import delegation_drawers
from app.services.search_service import (
    collection_acl_clause,
    compute_user_acl_filters,
    federated_hybrid_search,
)
from app.services.steward_runtime_service import (
    RuntimeModelConfig,
    RuntimeModelUnavailable,
    RuntimeUpstreamError,
    RuntimeUpstreamTimeout,
    _extract_content,
    _post_upstream,
    resolve_runtime_model,
)
from app.services.steward_service import StewardAccess

MAX_AGENT_ROUNDS = 4

CHAT_TOOLS_OPENAI: dict[str, dict[str, Any]] = {
    "drawer_list_accessible": {
        "type": "function",
        "function": {
            "name": "drawer_list_accessible",
            "description": "列出当前授权范围下可访问的知识抽屉",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    "kb_federated_search": {
        "type": "function",
        "function": {
            "name": "kb_federated_search",
            "description": "在当前授权的抽屉与知识库内搜索文件、图库 OCR 与 LLM Wiki 页",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或问题"},
                    "drawer_id": {"type": "string", "description": "可选：限定抽屉 UUID"},
                },
                "required": ["query"],
            },
        },
    },
    "wiki_read_and_cite": {
        "type": "function",
        "function": {
            "name": "wiki_read_and_cite",
            "description": "读取指定 Wiki 知识页全文用于回答",
            "parameters": {
                "type": "object",
                "properties": {"page_id": {"type": "string", "description": "Wiki 页 UUID"}},
                "required": ["page_id"],
            },
        },
    },
}


async def _collect_allowed_drawers(
    db: AsyncSession,
    *,
    user: User,
    mount: StewardMount,
    persona: AgentPersona | None,
    mode: str,
    explicit_allowed_drawer_ids: set[uuid.UUID] | None = None,
) -> tuple[set[uuid.UUID], set[str], list[uuid.UUID]]:
    """Compute fail-closed intersection of User ACL, confirmed grants, and entry mode."""
    now = datetime.now(timezone.utc)
    grants = (
        await db.execute(
            select(AgentDelegationGrant).where(
                AgentDelegationGrant.tenant_id == user.tenant_id,
                AgentDelegationGrant.agent_token_id == mount.service_agent_token_id,
                AgentDelegationGrant.user_id == user.id,
                AgentDelegationGrant.is_enabled.is_(True),
                AgentDelegationGrant.confirmed_in_web_at <= now,
                AgentDelegationGrant.revoked_at.is_(None),
                AgentDelegationGrant.require_passphrase.is_(False),
            )
        )
    ).scalars().all()
    if not grants:
        return set(), set(), []

    allowed_scopes = set(mount.allowed_scopes_json or [])
    active_scopes: set[str] = set()
    grant_ids: list[uuid.UUID] = []
    scope_drawer_union: set[uuid.UUID] = set()
    has_unrestricted_grant = False
    persona_drawers = {
        uuid.UUID(str(d)) for d in (persona.default_drawer_ids_json if persona else []) if d
    }

    for g in grants:
        if g.scope_key not in allowed_scopes:
            continue
        active_scopes.add(g.scope_key)
        grant_ids.append(g.id)
        d_ids = delegation_drawers(g)
        if d_ids is None:
            has_unrestricted_grant = True
        else:
            scope_drawer_union.update(d_ids)

    if not active_scopes:
        return set(), set(), []

    acl_map = await compute_user_acl_filters(
        db, user, allowed_drawer_ids=explicit_allowed_drawer_ids
    )
    final_drawers: set[uuid.UUID] = set()
    for did, flt in acl_map.items():
        if mode == "group_mode" and flt.drawer.drawer_type == "personal":
            continue
        if not has_unrestricted_grant and did not in scope_drawer_union:
            continue
        if persona_drawers and did not in persona_drawers:
            continue
        final_drawers.add(did)

    return final_drawers, active_scopes, grant_ids


def _collect_from_steward_access(
    access: StewardAccess,
    *,
    mode: str,
) -> tuple[set[uuid.UUID], set[str], list[uuid.UUID], dict[str, set[uuid.UUID]]]:
    active_scopes = set(access.scopes.keys())
    scope_drawers: dict[str, set[uuid.UUID]] = {
        scope: set(ids) for scope, ids in access.scopes.items()
    }
    union_drawers: set[uuid.UUID] = set()
    for ids in scope_drawers.values():
        union_drawers.update(ids)
    grant_ids = list(access.grant_ids.values())
    if mode == "group_mode" and access.context.mode != "group_mode":
        return set(), set(), [], {}
    return union_drawers, active_scopes, grant_ids, scope_drawers


def _format_citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for h in hits[:8]:
        key = f"{h.get('hit_type')}:{h.get('wiki_page_id') or h.get('asset_id')}"
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {
                "title": str(h.get("title") or "未命名资料")[:120],
                "drawer_id": str(h.get("drawer_id") or ""),
                "drawer_name": str(h.get("drawer_name") or ""),
                "hit_type": str(h.get("hit_type") or "asset"),
                "asset_id": h.get("asset_id"),
                "wiki_page_id": h.get("wiki_page_id"),
                "excerpt": redact_text(str(h.get("excerpt") or "")[:200]),
            }
        )
    return out


async def _exec_tool(
    db: AsyncSession,
    *,
    name: str,
    args: dict[str, Any],
    user: User,
    allowed_drawers: set[uuid.UUID],
    active_scopes: set[str],
    scope_drawers: dict[str, set[uuid.UUID]] | None,
    mode: str,
    published_only: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    def _effective_drawers(scope: str) -> set[uuid.UUID]:
        if scope not in active_scopes:
            return set()
        if scope_drawers is None:
            return allowed_drawers
        return allowed_drawers & scope_drawers.get(scope, set())

    if name == "drawer_list_accessible" and "kb:search" in active_scopes:
        eff = _effective_drawers("kb:search")
        if not eff:
            return {"drawers": []}, []
        stmt = select(Drawer).where(
            Drawer.tenant_id == user.tenant_id,
            Drawer.id.in_(eff),
            Drawer.status == "active",
        )
        if mode == "group_mode":
            stmt = stmt.where(Drawer.drawer_type != "personal")
        rows = (await db.execute(stmt)).scalars().all()
        return {
            "drawers": [
                {"id": str(d.id), "name": d.name, "drawer_type": d.drawer_type} for d in rows
            ]
        }, []

    if name == "kb_federated_search" and "kb:search" in active_scopes:
        eff = _effective_drawers("kb:search")
        query = str(args.get("query") or "").strip()
        if not query or not eff:
            return {"hits": []}, []
        target_drawer: uuid.UUID | None = None
        if args.get("drawer_id"):
            try:
                cand = uuid.UUID(str(args["drawer_id"]))
            except ValueError:
                return {"error": "抽屉 ID 格式不正确", "hits": []}, []
            if cand not in eff:
                return {"error": "目标抽屉不在本助手授权范围内", "hits": []}, []
            target_drawer = cand
        hits, terms = await federated_hybrid_search(
            db,
            user=user,
            query=query,
            drawer_id=target_drawer,
            limit=10,
            allowed_drawer_ids=eff,
            published_only=published_only,
        )
        return {"expanded_terms": terms, "hits": hits}, _format_citations(hits)

    if name == "wiki_read_and_cite" and "file:read" in active_scopes:
        eff = _effective_drawers("file:read")
        try:
            page_id = uuid.UUID(str(args.get("page_id") or ""))
        except ValueError:
            return {"error": "知识页 ID 格式不正确"}, []
        if not eff:
            return {"error": "无权读取该知识页"}, []
        acl_map = await compute_user_acl_filters(db, user, allowed_drawer_ids=eff)
        if not acl_map:
            return {"error": "无权读取该知识页"}, []
        clause = collection_acl_clause(WikiPage, acl_map)
        page = await db.scalar(
            select(WikiPage).where(
                WikiPage.tenant_id == user.tenant_id,
                WikiPage.id == page_id,
                clause,
            )
        )
        if page is None or page.drawer_id not in eff:
            return {"error": "知识页不存在或无权读取"}, []
        if mode == "group_mode":
            drawer = acl_map[page.drawer_id].drawer
            if drawer.drawer_type == "personal":
                return {"error": "群聊入口禁止读取个人私有抽屉"}, []
        excerpt = (page.content_md or "")[:200]
        cite = {
            "title": page.title[:120],
            "drawer_id": str(page.drawer_id),
            "drawer_name": acl_map[page.drawer_id].drawer.name,
            "hit_type": "wiki",
            "asset_id": None,
            "wiki_page_id": str(page.id),
            "excerpt": redact_text(excerpt),
        }
        return {
            "id": str(page.id),
            "title": page.title,
            "content_md": (page.content_md or "")[:6000],
        }, [cite]

    return {"error": "工具未授权或不存在"}, []


def _responses_tools(tool_defs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for t in tool_defs:
        fn = t.get("function") or {}
        out.append(
            {
                "type": "function",
                "name": fn.get("name"),
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            }
        )
    return out


def _parse_chat_round(
    data: dict[str, Any], allowed_tool_names: set[str]
) -> tuple[str, list[dict[str, Any]]]:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise RuntimeUpstreamError()
    message = choices[0].get("message")
    if not isinstance(message, dict):
        raise RuntimeUpstreamError()
    text = _extract_content(message.get("content")).strip()
    raw_calls = message.get("tool_calls") or []
    calls: list[dict[str, Any]] = []
    if isinstance(raw_calls, list):
        for item in raw_calls[:4]:
            if not isinstance(item, dict):
                continue
            fn = item.get("function") or {}
            if not isinstance(fn, dict):
                continue
            name = str(fn.get("name") or "")
            if name not in allowed_tool_names:
                continue
            raw_args = fn.get("arguments")
            raw_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {})
            calls.append(
                {
                    "id": str(item.get("id") or "call"),
                    "name": name,
                    "raw_arguments": raw_str,
                }
            )
    return text, calls


async def _call_model_round(
    model: RuntimeModelConfig,
    messages: list[dict[str, Any]],
    tool_defs: list[dict[str, Any]],
    allowed_tool_names: set[str],
) -> tuple[str, list[dict[str, Any]]]:
    if model.api_protocol == "openai_responses":
        instructions = ""
        input_items: list[dict[str, Any]] = []
        for m in messages:
            role = m.get("role")
            if role == "system":
                instructions = str(m.get("content") or "")
            elif role == "assistant" and m.get("tool_calls"):
                if m.get("content"):
                    input_items.append({"role": "assistant", "content": str(m["content"])})
                for call in m["tool_calls"]:
                    input_items.append(
                        {
                            "type": "function_call",
                            "call_id": call["id"],
                            "name": call["name"],
                            "arguments": call["raw_arguments"],
                        }
                    )
            elif role == "tool":
                input_items.append(
                    {
                        "type": "function_call_output",
                        "call_id": m.get("tool_call_id") or "call",
                        "output": str(m.get("content") or "{}"),
                    }
                )
            elif role in ("user", "assistant"):
                input_items.append({"role": role, "content": str(m.get("content") or "")})
        payload: dict[str, Any] = {"model": model.model_id, "input": input_items}
        if instructions:
            payload["instructions"] = instructions
        if tool_defs:
            payload["tools"] = _responses_tools(tool_defs)
        if model.temperature is not None:
            payload["temperature"] = model.temperature
        if model.max_tokens is not None:
            payload["max_output_tokens"] = model.max_tokens
        if model.top_p is not None:
            payload["top_p"] = model.top_p

        data = await _post_upstream(model, payload)
        output = data.get("output")
        if output is None and isinstance(data.get("choices"), list):
            return _parse_chat_round(data, allowed_tool_names)
        if not isinstance(output, list):
            raise RuntimeUpstreamError()
        pieces: list[str] = []
        calls: list[dict[str, Any]] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind in (None, "message"):
                pieces.append(_extract_content(item.get("content")))
            elif kind in ("function_call", "tool_call"):
                name = str(item.get("name") or "")
                if name in allowed_tool_names:
                    raw_args = item.get("arguments")
                    raw_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args or {})
                    calls.append(
                        {
                            "id": str(item.get("call_id") or item.get("id") or "call"),
                            "name": name,
                            "raw_arguments": raw_str,
                        }
                    )
        top_text = data.get("output_text")
        if isinstance(top_text, str) and top_text and not any(pieces):
            pieces.append(top_text)
        return "".join(pieces).strip(), calls

    payload = {"model": model.model_id, "messages": messages}
    if tool_defs:
        payload["tools"] = tool_defs
        payload["tool_choice"] = "auto"
    if model.temperature is not None:
        payload["temperature"] = model.temperature
    if model.max_tokens is not None:
        payload["max_tokens"] = model.max_tokens
    if model.top_p is not None:
        payload["top_p"] = model.top_p
    data = await _post_upstream(model, payload)
    return _parse_chat_round(data, allowed_tool_names)


async def run_agent_turn(
    db: AsyncSession,
    *,
    user: User,
    mount: StewardMount,
    persona: AgentPersona | None,
    prompt: str,
    history: list[dict[str, str]] | None = None,
    mode: str = "dm_mode",
    steward_access: StewardAccess | None = None,
    explicit_allowed_drawer_ids: set[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """Execute one ACL-bounded, audited assistant turn without leaking keys or unauthorized files."""
    if steward_access is not None:
        allowed_drawers, active_scopes, grant_ids, scope_drawers = _collect_from_steward_access(
            steward_access, mode=mode
        )
        # Re-enforce group_mode personal drawer exclusion even if a binding was misconfigured.
        if mode == "group_mode" and allowed_drawers:
            non_personal = (
                await db.execute(
                    select(Drawer.id).where(
                        Drawer.tenant_id == user.tenant_id,
                        Drawer.id.in_(allowed_drawers),
                        Drawer.drawer_type != "personal",
                    )
                )
            ).scalars().all()
            allowed_drawers = set(non_personal)
    else:
        allowed_drawers, active_scopes, grant_ids = await _collect_allowed_drawers(
            db,
            user=user,
            mount=mount,
            persona=persona,
            mode=mode,
            explicit_allowed_drawer_ids=explicit_allowed_drawer_ids,
        )
        scope_drawers = None

    published_only = mode == "group_mode"
    if not active_scopes:
        return {
            "content": "当前助手尚未获得您在本页面确认的可用授权，请先前往「我的助手」勾选授权后再试。",
            "citations": [],
            "tool_calls": [],
            "grant_ids": [],
            "model_label": "未调用模型",
            "status": "denied_consent",
        }

    privacy_mode = "cloud_allowed"
    if allowed_drawers:
        modes = {
            m
            for m in (
                await db.execute(
                    select(Drawer.ai_privacy_mode).where(
                        Drawer.tenant_id == user.tenant_id,
                        Drawer.id.in_(allowed_drawers),
                    )
                )
            ).scalars().all()
        }
        if "disabled" in modes:
            privacy_mode = "disabled"
        elif "local_only" in modes:
            privacy_mode = "local_only"

    model: RuntimeModelConfig | None = None
    model_blocked_reason = "该助手暂未绑定可用文本模型，管理员可在「管理后台 → 模型池」配置，或为该助手单独绑定模型。"
    if privacy_mode == "disabled":
        model_blocked_reason = "所选抽屉已关闭 AI 调用（ai_privacy_mode=disabled），仅返回权限内检索结果。"
    else:
        try:
            candidate = await resolve_runtime_model(db, mount)
            if privacy_mode == "local_only" and not candidate.is_local_private:
                model_blocked_reason = "所选抽屉仅允许本地私有模型（ai_privacy_mode=local_only），已拦截云端模型调用。"
            else:
                model = candidate
        except RuntimeModelUnavailable:
            model = None

    citations: list[dict[str, Any]] = []
    tool_trace: list[dict[str, Any]] = []

    if model is None:
        if "kb:search" in active_scopes and allowed_drawers:
            eff_search = (
                allowed_drawers
                if scope_drawers is None
                else allowed_drawers & scope_drawers.get("kb:search", set())
            )
            if eff_search:
                hits, _ = await federated_hybrid_search(
                    db,
                    user=user,
                    query=prompt,
                    limit=6,
                    allowed_drawer_ids=eff_search,
                    published_only=published_only,
                )
                citations = _format_citations(hits)
                tool_trace.append({"tool": "kb_federated_search", "hits": len(hits)})
                if hits:
                    lines = [f"• [{h['drawer_name']}] {h['title']}" for h in hits[:5]]
                    return {
                        "content": f"{model_blocked_reason}\n\n先为你列出权限内命中的相关资料：\n"
                        + "\n".join(lines),
                        "citations": citations,
                        "tool_calls": tool_trace,
                        "grant_ids": grant_ids,
                        "model_label": "未调用模型（权限内检索）",
                        "status": "fallback_search",
                    }
        return {
            "content": model_blocked_reason,
            "citations": citations,
            "tool_calls": tool_trace,
            "grant_ids": grant_ids,
            "model_label": "未调用模型",
            "status": "no_model",
        }

    tool_defs: list[dict[str, Any]] = []
    if "kb:search" in active_scopes:
        tool_defs.append(CHAT_TOOLS_OPENAI["drawer_list_accessible"])
        tool_defs.append(CHAT_TOOLS_OPENAI["kb_federated_search"])
    if "file:read" in active_scopes:
        tool_defs.append(CHAT_TOOLS_OPENAI["wiki_read_and_cite"])
    allowed_tool_names = {t["function"]["name"] for t in tool_defs}

    scope_desc = (
        "当前为群聊入口，严格仅可使用群白名单抽屉的已发布内容，禁止访问或猜测任何员工个人私有抽屉。"
        if mode == "group_mode"
        else "当前为员工本人私聊入口，严格仅可使用本次授权范围的资料回答。"
    )
    persona_prompt = (persona.system_prompt or "").strip() if persona else ""
    system_prompt = (
        f"你是企业知识中枢里的独立助手「{mount.name}」。"
        f"{('人设：' + persona_prompt[:800]) if persona_prompt else ''}"
        f"\n安全边界：{scope_desc}\n回答须依据工具检索到的真实资料，不要编造不存在的文件名或数字。"
    )

    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    for h in (history or [])[-8:]:
        if h.get("role") in ("user", "assistant") and h.get("content"):
            messages.append({"role": h["role"], "content": str(h["content"])[:2000]})
    messages.append({"role": "user", "content": prompt})

    try:
        for _ in range(MAX_AGENT_ROUNDS):
            text, calls = await _call_model_round(model, messages, tool_defs, allowed_tool_names)
            if calls:
                if model.api_protocol == "openai_responses":
                    messages.append({"role": "assistant", "content": text, "tool_calls": calls})
                else:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": text,
                            "tool_calls": [
                                {
                                    "id": c["id"],
                                    "type": "function",
                                    "function": {
                                        "name": c["name"],
                                        "arguments": c["raw_arguments"],
                                    },
                                }
                                for c in calls
                            ],
                        }
                    )
                for call in calls[:4]:
                    try:
                        fn_args = json.loads(call["raw_arguments"] or "{}")
                        if not isinstance(fn_args, dict):
                            fn_args = {}
                    except ValueError:
                        fn_args = {}
                    res, cites = await _exec_tool(
                        db,
                        name=call["name"],
                        args=fn_args,
                        user=user,
                        allowed_drawers=allowed_drawers,
                        active_scopes=active_scopes,
                        scope_drawers=scope_drawers,
                        mode=mode,
                        published_only=published_only,
                    )
                    citations.extend(cites)
                    tool_trace.append({"tool": call["name"], "result_keys": sorted(res.keys())})
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": json.dumps(res, ensure_ascii=False)[:12000],
                        }
                    )
                continue
            if text:
                return {
                    "content": redact_text(text),
                    "citations": citations[:8],
                    "tool_calls": tool_trace,
                    "grant_ids": grant_ids,
                    "model_label": model.display_name or model.model_id,
                    "status": "ok",
                }
            break
    except RuntimeUpstreamTimeout:
        return {
            "content": "该助手绑定的模型响应超时，请稍后重试或检查模型服务状态。",
            "citations": citations[:8],
            "tool_calls": tool_trace,
            "grant_ids": grant_ids,
            "model_label": model.display_name or model.model_id,
            "status": "timeout",
        }
    except Exception:
        return {
            "content": "调用该助手绑定的模型失败，请检查模型地址、密钥或网络连通性。",
            "citations": citations[:8],
            "tool_calls": tool_trace,
            "grant_ids": grant_ids,
            "model_label": model.display_name or model.model_id,
            "status": "model_error",
        }

    return {
        "content": "助手未能生成有效回复，请尝试换一种问法。",
        "citations": citations[:8],
        "tool_calls": tool_trace,
        "grant_ids": grant_ids,
        "model_label": model.display_name or model.model_id,
        "status": "empty",
    }
