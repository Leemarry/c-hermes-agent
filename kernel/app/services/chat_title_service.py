"""首轮会话自动命名：用租户默认模型给对话起一个简短中文标题，隐私受限或失败时回退到提问截断。"""
import re
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact_text
from app.models.org import User
from app.models.steward import WebChatSession
from app.services.search_service import compute_user_acl_filters
from app.services.steward_runtime_service import (
    RuntimeModelUnavailable, RuntimeUpstreamError, RuntimeUpstreamTimeout,
    _extract_content, _post_upstream, resolve_tenant_model,
)

PLACEHOLDER_TITLES = ("新问题", "新对话")
TITLE_MAX_CHARS = 16
TITLE_SYSTEM_PROMPT = (
    "你负责给对话起标题。根据用户的提问，起一个简短、具体的中文会话标题："
    "8 到 14 个字，动宾或名词短语，一眼看出在聊什么。"
    "只输出标题本身，不要引号、不要标点、不要解释。"
)


def fallback_session_title(prompt: str) -> str:
    """模型不可用或隐私受限时的兜底标题：折叠空白后截取提问前 28 个字。"""
    text = re.sub(r"\s+", " ", (prompt or "").strip())
    return text[:28] or "新对话"


def clean_generated_title(raw: str) -> str:
    """清洗模型输出：取第一行、去「标题：」前缀与首尾引号标点、限长 16 字。"""
    line = next((ln.strip() for ln in (raw or "").splitlines() if ln.strip()), "")
    line = re.sub(r"^(会话)?标题[:：\s]*", "", line)
    line = line.strip(" \t\"'“”‘’《》【】[]()（）.。!！?？:：;；、,")
    line = re.sub(r"\s+", " ", line)
    return line[:TITLE_MAX_CHARS].strip()


async def session_allows_model_title(db: AsyncSession, *, user: User, session: WebChatSession, model) -> bool:
    """隐私出口闸门：会话绑定范围内有 disabled，或 local_only 但当前模型非本地私有 → 不允许发云端起标题。"""
    raw_ids = [v for v in (session.drawer_ids_json or []) if isinstance(v, str)]
    try:
        wanted = {uuid.UUID(v) for v in raw_ids}
    except ValueError:
        return False
    if not wanted:
        return True
    acl = await compute_user_acl_filters(db, user, allowed_drawer_ids=wanted)
    if len(acl) != len(wanted):
        return False
    modes = {entry.drawer.ai_privacy_mode for entry in acl.values() if getattr(entry, "drawer", None) is not None}
    if "disabled" in modes:
        return False
    if "local_only" in modes and not getattr(model, "is_local_private", False):
        return False
    return True


async def generate_session_title(db: AsyncSession, *, user: User, session: WebChatSession, prompt: str) -> str:
    """首轮提问后自动起会话名；任何异常都回退到截断兜底，不阻断主回复。"""
    fallback = fallback_session_title(prompt)
    try:
        model = await resolve_tenant_model(db, user.tenant_id)
    except RuntimeModelUnavailable:
        return fallback
    if not await session_allows_model_title(db, user=user, session=session, model=model):
        return fallback
    try:
        if model.api_protocol == "openai_responses":
            data = await _post_upstream(model, {
                "model": model.model_id,
                "instructions": TITLE_SYSTEM_PROMPT,
                "input": [{"role": "user", "content": prompt[:600]}],
                "max_output_tokens": 40,
            })
            raw = data.get("output_text") if isinstance(data.get("output_text"), str) else ""
            if not raw:
                output = data.get("output")
                if isinstance(output, list):
                    raw = "".join(_extract_content(item.get("content")) for item in output if isinstance(item, dict))
        else:
            data = await _post_upstream(model, {
                "model": model.model_id,
                "messages": [
                    {"role": "system", "content": TITLE_SYSTEM_PROMPT},
                    {"role": "user", "content": prompt[:600]},
                ],
                "max_tokens": 40,
            })
            choices = data.get("choices")
            raw = ""
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                message = choices[0].get("message")
                if isinstance(message, dict):
                    raw = _extract_content(message.get("content"))
    except (RuntimeUpstreamTimeout, RuntimeUpstreamError):
        return fallback
    except Exception:  # noqa: BLE001 - 自动命名是锦上添花，任何上游异常都退回兜底
        return fallback
    title = redact_text(clean_generated_title(raw or ""))
    if not title or title in PLACEHOLDER_TITLES:
        return fallback
    return title
