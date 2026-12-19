"""Unified single-entry registry for all tenant-configurable AI prompt templates."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenant import get_current_tenant_id
from app.models.tenant import Tenant

MAX_PROMPT_LEN = 1500


@dataclass(frozen=True)
class PromptSpec:
    key: str
    title: str
    where_used: str
    description: str
    default_text: str
    output_constraint: str
    supports_drawer_override: bool = False


PROMPT_SPECS: tuple[PromptSpec, ...] = (
    PromptSpec(
        key='review_assessment',
        title='入库审核价值评估',
        where_used='待审文件推送 / 飞书卡片 / AI 要点 / 审批台',
        description='决定投稿值不值得进公共知识库或资产库；单个抽屉还可在审批台单独覆盖。',
        default_text=(
            '判断这份资料是否值得进入本抽屉公共知识库或资产库：\n'
            '1. 是否与本抽屉定位、现有 Wiki 知识页或已入库资产匹配，是填补空白、补充更新，还是重复/无关；\n'
            '2. 若是图片或附件，只评估其业务用途（如制度配图、品牌素材、客户凭证、方案图示），不要描写人物外貌或衣着细节；\n'
            '3. 测试图、随手拍、与主题无关的素材、重复提交或含敏感/外链风险的内容，应给低星并建议驳回。'
        ),
        output_constraint='',
        supports_drawer_override=True,
    ),
    PromptSpec(
        key='asset_classify',
        title='上传自动分类与打标',
        where_used='文件上传后台流水线',
        description='决定新上传但未手动选分类的文件该归入哪个子分类、是否新建分类及生成哪些标签。',
        default_text=(
            '你是企业抽屉资产自动分类与打标助手。请根据文件名、类型、提取摘要和已有子分类列表：\n'
            '1) 若现有子分类贴切，选择最贴切的已有分类名称；\n'
            '2) 若都不太匹配（如报销发票、合同法务、产品方案、资质证照等），给出 2-8 字简洁中文新分类名；\n'
            '3) 生成 3 到 6 个贴合业务检索的中文关键词标签。'
        ),
        output_constraint=(
            '\n严格仅返回 JSON：{"matched_collection_name": "...", "new_collection_name": null, '
            '"new_collection_kind": "general|gallery|customer|worklog", "tags": ["标签1", "标签2"], "reason": "一句话理由"}'
        ),
    ),
    PromptSpec(
        key='image_vision',
        title='图片识图与 OCR',
        where_used='图片上传多模态解析与检索',
        description='控制看图模型提取哪些业务信息，避免无意义的衣着/外貌长段描写。',
        default_text=(
            '你是企业知识库图片分析助手。请简明提取图片的核心业务信息与用途（例如：截图界面、合同/票据、架构图、产品/品牌素材、海报或无关生活/人物图），'
            '不要冗长描写人物外貌、头发或衣着细节；逐字提取图中所有可读文字、数字和标题；并给出便于检索的中文标签。'
        ),
        output_constraint=(
            '\n严格仅返回 JSON（不要额外解释）：{"description": "一句话业务画面概括与用途", '
            '"ocr_text": "逐字提取图中所有可见文字、数字或表格，无文字则为空字符串", "tags": ["3到8个中文关键词标签"]}'
        ),
    ),
    PromptSpec(
        key='wiki_compile',
        title='LLM Wiki 增量编译',
        where_used='已发布资料入编知识页',
        description='控制资料合入抽屉 Wiki 知识页时的整理风格与重点结构。',
        default_text=(
            '你是企业级 LLM Wiki 知识编译官。请将新摄入的原始资料增量融合进已有 Markdown 知识页：\n'
            '1) 保留既有有效结构并合并更新过时或冲突条目；\n'
            '2) 用清晰条目和表格沉淀核心事实、流程结论、客户/产品或素材线索；\n'
            '3) 删去寒暄、装饰性 HTML 和无价值套话。'
        ),
        output_constraint='',
    ),
    PromptSpec(
        key='search_expand',
        title='检索同义词扩展',
        where_used='联邦混合搜索',
        description='在搜索关键词时自动联想同义表达与行业简称，提升召回率。',
        default_text=(
            '你是企业知识检索查询扩展助手。根据用户搜索词，输出 5 到 8 个最相关的中文/英文同义词、'
            '近义表达、行业别名或核心词根（用于文档、客户档案、图库画面与 OCR 检索）。'
        ),
        output_constraint='\n严格仅输出 JSON 数组，例如：["词1", "词2"]。',
    ),
)

PROMPT_SPEC_MAP: dict[str, PromptSpec] = {spec.key: spec for spec in PROMPT_SPECS}


def get_prompt_spec(key: str) -> PromptSpec:
    spec = PROMPT_SPEC_MAP.get(key)
    if spec is None:
        raise KeyError(f'Unknown prompt template key: {key}')
    return spec


def _hash_text(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]


def _extract_tenant_custom(tenant: Tenant | None, key: str) -> str:
    if tenant is None:
        return ''
    settings = getattr(tenant, 'settings_json', None) or {}
    if not isinstance(settings, dict):
        return ''
    bucket = settings.get('prompt_templates')
    if not isinstance(bucket, dict):
        return ''
    return str(bucket.get(key) or '').strip()


def _extract_drawer_override(drawer: Any, key: str) -> str:
    if drawer is None:
        return ''
    spec = get_prompt_spec(key)
    if not spec.supports_drawer_override:
        return ''
    schema = getattr(drawer, 'wiki_schema_json', None) or {}
    if not isinstance(schema, dict):
        return ''
    return str(schema.get('review_prompt') or '').strip()


async def resolve_prompt(
    db: AsyncSession,
    key: str,
    *,
    drawer: Any | None = None,
    include_constraint: bool = False,
) -> tuple[str, str, str]:
    """Resolve prompt via drawer override -> tenant template -> code default.

    Returns (prompt_text, source, short_hash), where source is 'drawer' | 'tenant' | 'default'.
    """
    spec = get_prompt_spec(key)
    drawer_text = _extract_drawer_override(drawer, key)
    if drawer_text:
        base, source = drawer_text, 'drawer'
    else:
        tid = getattr(drawer, 'tenant_id', None) or get_current_tenant_id()
        tenant = (await db.execute(select(Tenant).where(Tenant.id == tid))).scalar_one_or_none()
        tenant_text = _extract_tenant_custom(tenant, key)
        if tenant_text:
            base, source = tenant_text, 'tenant'
        else:
            base, source = spec.default_text, 'default'
    full_text = f'{base}{spec.output_constraint}' if include_constraint and spec.output_constraint else base
    return (full_text, source, _hash_text(base))


def serialize_prompt_item(spec: PromptSpec, tenant: Tenant | None) -> dict[str, Any]:
    custom = _extract_tenant_custom(tenant, spec.key)
    effective = custom or spec.default_text
    return {
        'key': spec.key,
        'title': spec.title,
        'where_used': spec.where_used,
        'description': spec.description,
        'supports_drawer_override': spec.supports_drawer_override,
        'default_text': spec.default_text,
        'custom_text': custom,
        'effective_text': effective,
        'source': 'tenant' if custom else 'default',
    }


async def list_tenant_prompts(db: AsyncSession, tenant_id: Any) -> list[dict[str, Any]]:
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    return [serialize_prompt_item(spec, tenant) for spec in PROMPT_SPECS]


async def update_tenant_prompt(db: AsyncSession, tenant_id: Any, key: str, raw_text: str) -> dict[str, Any]:
    spec = get_prompt_spec(key)
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if tenant is None:
        raise ValueError('租户不存在')
    settings = dict(tenant.settings_json or {})
    bucket = dict(settings.get('prompt_templates') or {}) if isinstance(settings.get('prompt_templates'), dict) else {}
    cleaned = str(raw_text or '').strip()[:MAX_PROMPT_LEN]
    if cleaned:
        bucket[key] = cleaned
    else:
        bucket.pop(key, None)
    if bucket:
        settings['prompt_templates'] = bucket
    else:
        settings.pop('prompt_templates', None)
    tenant.settings_json = settings
    await db.flush()
    return serialize_prompt_item(spec, tenant)
