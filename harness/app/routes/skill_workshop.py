"""Harness Skill Workshop endpoints (scaffolding + static preflight check)."""
from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.skill_spec import scaffold_skill_draft, static_preflight_check

router = APIRouter(prefix='/skill-workshop', tags=['Skill Workshop'])


class ScaffoldIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    sop_text: str = Field(..., min_length=1, max_length=20000)
    category: str = 'general'
    required_scopes: list[str] = Field(default_factory=lambda: ['kb:search'], max_length=16)
    positive_cases: list[str] = Field(default_factory=list, max_length=10)
    negative_cases: list[str] = Field(default_factory=list, max_length=10)


class PreflightIn(BaseModel):
    slug: str = Field(default='draft-skill', min_length=1, max_length=120)
    version_num: int = Field(default=1, ge=1, le=999)
    entrypoint_md: str = Field(default='', max_length=12000)
    role_md_template: str = Field(default='', max_length=20000)
    files_map: dict[str, str] = Field(default_factory=dict)
    required_scopes: list[str] = Field(default_factory=list, max_length=20)
    evals: dict[str, list[str]] = Field(default_factory=dict)


@router.post('/scaffold')
async def harness_scaffold_skill(body: ScaffoldIn):
    draft = scaffold_skill_draft(
        name=body.name,
        sop_text=body.sop_text,
        category=body.category,
        required_scopes=body.required_scopes,
        positive_cases=body.positive_cases,
        negative_cases=body.negative_cases,
    )
    files_map = {
        f'skills/{item["id"]}.md': str(item.get('content_md') or '')
        for item in draft.get('skills_json') or []
    }
    preflight = static_preflight_check(
        slug=draft['slug'],
        version_num=1,
        entrypoint_md=draft['entrypoint_md'],
        files_map=files_map,
        evals=draft['evals'],
        required_scopes=draft['required_scopes'],
    )
    return {'draft': draft, 'preflight': preflight}


@router.post('/preflight')
async def harness_preflight_skill(body: PreflightIn):
    return static_preflight_check(
        slug=body.slug,
        version_num=body.version_num,
        entrypoint_md=body.entrypoint_md,
        files_map=body.files_map,
        evals=body.evals,
        required_scopes=body.required_scopes,
        role_md_template=body.role_md_template,
    )
