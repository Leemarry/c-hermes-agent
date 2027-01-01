"""Prompt catalog and tenant/drawer override composition owned by Harness."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PromptSpec:
    key: str
    title: str
    default_text: str
    constraint_text: str = ''


PROMPT_SPECS: dict[str, PromptSpec] = {
    'quick_ask': PromptSpec(
        key='quick_ask',
        title='快问知识库助手',
        default_text='你是企业知识空间只读助手。仅依据提供的资料摘录回答，用 [1][2] 标注引用出处；资料未覆盖的事实直接说明未知，不得编造。',
        constraint_text='严禁输出未在资料中出现的数字、金额或日期。',
    ),
    'wiki_compile': PromptSpec(
        key='wiki_compile',
        title='知识页增量整理',
        default_text='将新增文档整理为结构清晰、带出处引用的中文 Markdown 知识页。',
    ),
    'review_assist': PromptSpec(
        key='review_assist',
        title='资料审核辅助',
        default_text='客观评估上传文件与空间主题的相关性、完整性与重复风险，输出简洁审校建议。',
    ),
    'digest_summary': PromptSpec(
        key='digest_summary',
        title='定时摘要',
        default_text='汇总近期空间更新、待审批事项与重点变化，突出需要优先处理的条目。',
    ),
}


def get_prompt_spec(key: str) -> PromptSpec:
    if key not in PROMPT_SPECS:
        raise KeyError(f'Unknown prompt key: {key}')
    return PROMPT_SPECS[key]


def compose_prompt(
    key: str,
    *,
    tenant_override: str | None = None,
    drawer_override: str | None = None,
    include_constraint: bool = True,
) -> str:
    spec = get_prompt_spec(key)
    base = (drawer_override or '').strip() or (tenant_override or '').strip() or spec.default_text
    if include_constraint and spec.constraint_text:
        return f'{base}\n\n【硬性约束】{spec.constraint_text}'
    return base
