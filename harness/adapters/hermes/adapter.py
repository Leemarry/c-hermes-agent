"""HTTP-only Hermes / Feishu adapter owned by Harness.

Translates incoming Hermes turn payloads into privacy-gated Harness / Kernel calls and formats
safe interactive reply cards (never leaking blocked or personal-drawer content).
"""
from __future__ import annotations

from typing import Any

from app.llm import answer_question


def build_feishu_reply_card(
    *,
    title: str,
    content: str,
    citations: list[dict[str, Any]] | None = None,
    privacy_blocked: bool = False,
) -> dict[str, Any]:
    elements: list[dict[str, Any]] = [
        {'tag': 'markdown', 'content': content.strip() or '已完成处理。'},
    ]
    if citations and not privacy_blocked:
        refs = '\n'.join(
            f"[{idx}] {c.get('title') or '未命名资料'}"
            for idx, c in enumerate(citations[:5], start=1)
        )
        elements.append({'tag': 'hr'})
        elements.append({'tag': 'markdown', 'content': f'**参考出处**\n{refs}'})
    return {
        'config': {'wide_screen_mode': True},
        'header': {
            'template': 'orange' if privacy_blocked else 'blue',
            'title': {'tag': 'plain_text', 'content': title[:80]},
        },
        'elements': elements,
    }


class HermesAdapter:
    """Adapter that bridges Hermes runtime turns to Harness's KernelClient over HTTP only."""

    def __init__(self, *, kernel: Any, harness_key: str | None = None) -> None:
        self.kernel = kernel
        self.harness_key = harness_key

    async def handle_turn(
        self,
        *,
        user_token: str,
        prompt: str,
        drawer_id: str | None = None,
        title: str = '智能助手回复',
    ) -> dict[str, Any]:
        cleaned = (prompt or '').strip()
        if not cleaned:
            card = build_feishu_reply_card(title=title, content='请输入要咨询的问题。')
            return {'content': '请输入要咨询的问题。', 'citations': [], 'privacy_blocked': False, 'card': card}

        search_kwargs: dict[str, Any] = {'drawer_id': drawer_id}
        if self.harness_key:
            search_kwargs['harness_key'] = self.harness_key
        search_res = await self.kernel.search(user_token, cleaned, **search_kwargs)
        if search_res.get('privacy_blocked'):
            reason = str(search_res.get('blocked_reason') or '当前空间受隐私策略保护，无法通过外部通道读取正文。')
            card = build_feishu_reply_card(title=title, content=reason, privacy_blocked=True)
            return {'content': reason, 'citations': [], 'privacy_blocked': True, 'card': card}

        result = await answer_question(
            kernel=self.kernel,
            token=user_token,
            prompt=cleaned,
            drawer_id=drawer_id,
        )
        content = str(result.get('content') or '')
        citations = list(result.get('citations') or [])
        card = build_feishu_reply_card(title=title, content=content, citations=citations)
        return {
            'content': content,
            'citations': citations,
            'privacy_blocked': False,
            'card': card,
        }
