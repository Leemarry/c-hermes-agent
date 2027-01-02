"""Collaborative space reusable flow template CRUD and apply routes."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.api.routes.collab_shared import collab_audit as _audit
from app.api.routes.collab_shared import collab_auth as _auth
from app.core.platform_limits import default_limit, get_tenant_limit
from app.db.session import get_db
from app.models.collab import CollabFlowTemplate, CollabGoal, CollabTask, CollabTaskEdge, utcnow
from app.models.tenant import Tenant
from app.schemas.collab import (
    CollabGoalGraphOut,
    CollabGoalOut,
    CollabTaskEdgeOut,
    FlowTemplateApplyIn,
    FlowTemplateCreateIn,
    FlowTemplateOut,
    FlowTemplateUpdateIn,
)
from app.services.collab_service import (
    build_task_out,
    create_edge_validated,
    get_collab_goal_or_404,
)
from app.services.permission_service import AuthPrincipal

router = APIRouter(tags=['Collaborative Flow Templates'])

MAX_TEMPLATES_PER_DRAWER = default_limit('max_templates_per_drawer')

_BUILTIN_FLOW_TEMPLATES: tuple[dict, ...] = (
    {
        'name': '经营分析报告',
        'note': '通用周期经营数据汇集、指标分析与复盘报告标准起手式',
        'deliverable_shape': '交互式 HTML 复盘报告 + 关键指标简图',
        'kickoff_prompt': '请汇总本周期核心业务指标与异常项，生成结构化经营分析报告并给出下阶段行动建议。',
        'acceptance_checklist': [
            '核心指标与环比/同比口径清晰一致',
            '列出前 3 项异常波动原因及对应改进动作',
            '报告已存回当前协作空间并可供团队在线预览',
        ],
        'task_steps': [
            {
                'step_code': '1a',
                'title': '汇集本周期业务数据与原始材料',
                'description': '收集空间内原始数据表、台账与核心问题清单',
                'executor_kind': 'cloud_ai',
                'output_format': 'txt',
                'depends_on_steps': [],
            },
            {
                'step_code': '1b',
                'title': '梳理异常波动与重点风险项',
                'description': '识别关键指标偏差并给出初步归因',
                'executor_kind': 'cloud_ai',
                'output_format': 'md',
                'depends_on_steps': [],
            },
            {
                'step_code': '2',
                'title': '生成周期经营分析报告与行动方案',
                'description': '整合上游数据与风险分析，输出可汇报的单页 HTML 报告',
                'executor_kind': 'cloud_ai',
                'output_format': 'html',
                'depends_on_steps': ['1a', '1b'],
            },
        ],
    },
    {
        'name': '活动执行方案',
        'note': '通用企划方案起草、排期拆解与执行复盘标准模板',
        'deliverable_shape': '可执行活动方案文档 + 流程图 SVG',
        'kickoff_prompt': '请围绕活动目标、受众、节奏排期与预算边界起草可执行方案，并拆清各阶段交付物。',
        'acceptance_checklist': [
            '明确活动目标、核心排期节点与负责人分工',
            '包含物料准备清单与上线前自检项',
            '形成可视化流程简图或单页方案供负责人确认',
        ],
        'task_steps': [
            {
                'step_code': '1',
                'title': '起草活动目标、受众与核心玩法',
                'description': '形成首版企划说明与边界约束',
                'executor_kind': 'cloud_ai',
                'output_format': 'md',
                'depends_on_steps': [],
            },
            {
                'step_code': '2a',
                'title': '输出执行排期与流程简图',
                'description': '以矢量简图呈现关键里程碑和协作关系',
                'executor_kind': 'cloud_ai',
                'output_format': 'svg',
                'depends_on_steps': ['1'],
            },
            {
                'step_code': '2b',
                'title': '准备宣传素材提纲（AI 打底，人收尾）',
                'description': '由 AI 输出文案与素材清单半成品，由人工完成视觉定稿',
                'executor_kind': 'ai_assist',
                'output_format': 'txt',
                'depends_on_steps': ['1'],
            },
        ],
    },
)


async def _ensure_builtin_templates(
    db: AsyncSession, *, tenant_id: uuid.UUID, drawer_id: uuid.UUID, actor_user_id: uuid.UUID
) -> None:
    existing = await db.scalar(
        select(CollabFlowTemplate.id)
        .where(
            CollabFlowTemplate.tenant_id == tenant_id,
            CollabFlowTemplate.drawer_id == drawer_id,
        )
        .limit(1)
    )
    if existing is not None:
        return
    for spec in _BUILTIN_FLOW_TEMPLATES:
        db.add(
            CollabFlowTemplate(
                tenant_id=tenant_id,
                drawer_id=drawer_id,
                name=spec['name'],
                note=spec['note'],
                deliverable_shape=spec['deliverable_shape'],
                task_steps=list(spec['task_steps']),
                kickoff_prompt=spec['kickoff_prompt'],
                acceptance_checklist=list(spec['acceptance_checklist']),
                origin='builtin',
                usage_count=0,
                created_by_user_id=actor_user_id,
            )
        )
    await db.flush()


@router.get('/templates', response_model=list[FlowTemplateOut])
async def list_collab_flow_templates(
    drawer_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'view_meta',
        'collab:read',
        'collab.template.list',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    await _ensure_builtin_templates(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, actor_user_id=principal.user.id
    )
    await db.commit()
    rows = (
        (
            await db.execute(
                select(CollabFlowTemplate)
                .where(
                    CollabFlowTemplate.tenant_id == principal.tenant_id,
                    CollabFlowTemplate.drawer_id == ctx.drawer.id,
                )
                .order_by(CollabFlowTemplate.usage_count.desc(), CollabFlowTemplate.created_at.asc())
            )
        )
        .scalars()
        .all()
    )
    return [FlowTemplateOut.model_validate(r) for r in rows]


@router.post('/templates', response_model=FlowTemplateOut, status_code=status.HTTP_201_CREATED)
async def create_collab_flow_template(
    drawer_id: uuid.UUID,
    body: FlowTemplateCreateIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.template.create',
        'drawer',
        drawer_id,
        x_service_token,
        x_model_source,
    )
    await _ensure_builtin_templates(
        db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, actor_user_id=principal.user.id
    )
    existing_rows = (
        (
            await db.execute(
                select(CollabFlowTemplate.id).where(
                    CollabFlowTemplate.tenant_id == principal.tenant_id,
                    CollabFlowTemplate.drawer_id == ctx.drawer.id,
                )
            )
        )
        .scalars()
        .all()
    )
    tenant_row = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    max_templates = get_tenant_limit(tenant_row.settings_json if tenant_row is not None else None, 'max_templates_per_drawer')
    if len(existing_rows) >= max_templates:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f'每个协作空间最多保存 {max_templates} 个流程模板，请先删除不用的模板',
        )
    task_steps = [s.model_dump() for s in body.task_steps]
    checklist = [c.strip()[:400] for c in body.acceptance_checklist if c and c.strip()]
    note = body.note.strip()
    kickoff_prompt = body.kickoff_prompt.strip()
    origin = 'manual'
    if body.source_goal_id is not None:
        origin = 'saved'
        src_goal = await get_collab_goal_or_404(
            db, tenant_id=principal.tenant_id, drawer_id=ctx.drawer.id, goal_id=body.source_goal_id
        )
        if not note:
            note = (src_goal.description or '')[:2000]
        if not checklist and isinstance(src_goal.acceptance_criteria, list):
            checklist = [
                str(item.get('text') or '').strip()[:400]
                for item in src_goal.acceptance_criteria
                if isinstance(item, dict) and str(item.get('text') or '').strip()
            ]
        if not task_steps:
            src_tasks = (
                (
                    await db.execute(
                        select(CollabTask)
                        .where(
                            CollabTask.tenant_id == principal.tenant_id,
                            CollabTask.drawer_id == ctx.drawer.id,
                            CollabTask.goal_id == src_goal.id,
                        )
                        .order_by(CollabTask.kanban_order.asc(), CollabTask.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            src_edges = (
                (
                    await db.execute(
                        select(CollabTaskEdge).where(
                            CollabTaskEdge.tenant_id == principal.tenant_id,
                            CollabTaskEdge.drawer_id == ctx.drawer.id,
                            CollabTaskEdge.goal_id == src_goal.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            code_by_id = {
                t.id: (t.step_code or str(idx + 1)) for idx, t in enumerate(src_tasks)
            }
            deps_by_task: dict[uuid.UUID, list[str]] = {}
            for e in src_edges:
                if e.from_task_id in code_by_id:
                    deps_by_task.setdefault(e.to_task_id, []).append(code_by_id[e.from_task_id])
            task_steps = [
                {
                    'step_code': code_by_id[t.id],
                    'title': t.title,
                    'description': t.description,
                    'executor_kind': getattr(t, 'executor_kind', 'human') or 'human',
                    'output_format': getattr(t, 'output_format', 'html') or 'html',
                    'depends_on_steps': deps_by_task.get(t.id, []),
                }
                for t in src_tasks[:30]
            ]
    tpl = CollabFlowTemplate(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        name=body.name.strip(),
        note=note,
        deliverable_shape=body.deliverable_shape.strip(),
        task_steps=task_steps,
        kickoff_prompt=kickoff_prompt,
        acceptance_checklist=checklist,
        origin=origin,
        usage_count=0,
        created_by_user_id=principal.user.id,
    )
    db.add(tpl)
    await db.flush()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.create',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'name': tpl.name, 'origin': tpl.origin, 'step_count': len(task_steps)},
    )
    await db.commit()
    await db.refresh(tpl)
    return FlowTemplateOut.model_validate(tpl)


@router.patch('/templates/{template_id}', response_model=FlowTemplateOut)
async def update_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
    body: FlowTemplateUpdateIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.template.update',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate).where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    fields = body.model_fields_set
    if 'name' in fields and body.name is not None:
        tpl.name = body.name.strip()
    if 'note' in fields and body.note is not None:
        tpl.note = body.note.strip()
    if 'deliverable_shape' in fields and body.deliverable_shape is not None:
        tpl.deliverable_shape = body.deliverable_shape.strip()
    if 'task_steps' in fields and body.task_steps is not None:
        tpl.task_steps = [s.model_dump() for s in body.task_steps]
    if 'kickoff_prompt' in fields and body.kickoff_prompt is not None:
        tpl.kickoff_prompt = body.kickoff_prompt.strip()
    if 'acceptance_checklist' in fields and body.acceptance_checklist is not None:
        tpl.acceptance_checklist = [
            c.strip()[:400] for c in body.acceptance_checklist if c and c.strip()
        ]
    tpl.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.update',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'updated_fields': sorted(fields)},
    )
    await db.commit()
    await db.refresh(tpl)
    return FlowTemplateOut.model_validate(tpl)


@router.delete('/templates/{template_id}', status_code=status.HTTP_204_NO_CONTENT)
async def delete_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.template.delete',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate).where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.delete',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'name': tpl.name},
    )
    await db.delete(tpl)
    await db.commit()


@router.post('/templates/{template_id}/apply', response_model=CollabGoalGraphOut, status_code=status.HTTP_201_CREATED)
async def apply_collab_flow_template(
    drawer_id: uuid.UUID,
    template_id: uuid.UUID,
    body: FlowTemplateApplyIn,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
    x_service_token: str | None = Header(default=None, alias='X-Service-Token'),
    x_model_source: str | None = Header(default=None, alias='X-Model-Source'),
):
    ctx = await _auth(
        db,
        principal,
        drawer_id,
        'edit_own',
        'collab:write',
        'collab.template.apply',
        'collab_flow_template',
        template_id,
        x_service_token,
        x_model_source,
    )
    tpl = await db.scalar(
        select(CollabFlowTemplate)
        .where(
            CollabFlowTemplate.tenant_id == principal.tenant_id,
            CollabFlowTemplate.drawer_id == ctx.drawer.id,
            CollabFlowTemplate.id == template_id,
        )
        .with_for_update()
    )
    if tpl is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='流程模板不存在')
    raw_checklist = (
        body.acceptance_checklist
        if body.acceptance_checklist is not None
        else list(tpl.acceptance_checklist or [])
    )
    criteria = [
        {'id': f'tpl_{idx + 1}', 'text': str(text).strip()[:400], 'done': False}
        for idx, text in enumerate(raw_checklist)
        if str(text).strip()
    ]
    goal = CollabGoal(
        tenant_id=principal.tenant_id,
        drawer_id=ctx.drawer.id,
        title=(body.title or tpl.name).strip()[:200],
        description=(body.description if body.description is not None else tpl.note or ''),
        goal_type='completion',
        acceptance_criteria=criteria,
        auto_relay_enabled=body.auto_relay_enabled,
        owner_user_id=principal.user.id,
        status='active',
    )
    db.add(goal)
    await db.flush()
    raw_steps = (
        [s.model_dump() for s in body.task_steps]
        if body.task_steps is not None
        else list(tpl.task_steps or [])
    )
    created_tasks: list[CollabTask] = []
    task_by_code: dict[str, CollabTask] = {}
    for idx, step in enumerate(raw_steps[:30]):
        if not isinstance(step, dict):
            continue
        title = str(step.get('title') or '').strip()[:240]
        if not title:
            continue
        code = (str(step.get('step_code') or '').strip()[:24] or str(idx + 1))
        exec_kind = str(step.get('executor_kind') or 'cloud_ai')
        if exec_kind not in ('cloud_ai', 'ai_assist', 'human'):
            exec_kind = 'human'
        out_fmt = str(step.get('output_format') or 'html')
        if out_fmt not in ('txt', 'md', 'html', 'svg', 'png', 'docx', 'xlsx', 'pdf', 'xmind', 'pptx'):
            out_fmt = 'html'
        task = CollabTask(
            tenant_id=principal.tenant_id,
            drawer_id=ctx.drawer.id,
            goal_id=goal.id,
            title=title,
            description=str(step.get('description') or ''),
            status='todo',
            priority='medium',
            kanban_order=idx,
            step_code=code,
            executor_kind=exec_kind,
            output_format=out_fmt,
            source_kind='manual',
            version=1,
            created_by_user_id=principal.user.id,
            created_by_agent_token_id=principal.agent_token.id if principal.agent_token else None,
        )
        db.add(task)
        created_tasks.append(task)
        task_by_code[code] = task
    await db.flush()
    created_edges: list[CollabTaskEdge] = []
    for idx, step in enumerate(raw_steps[:30]):
        if not isinstance(step, dict):
            continue
        code = (str(step.get('step_code') or '').strip()[:24] or str(idx + 1))
        to_task = task_by_code.get(code)
        if to_task is None:
            continue
        for dep_code in step.get('depends_on_steps') or []:
            from_task = task_by_code.get(str(dep_code).strip())
            if from_task is None or from_task.id == to_task.id:
                continue
            edge = await create_edge_validated(
                db,
                tenant_id=principal.tenant_id,
                drawer_id=ctx.drawer.id,
                goal_id=goal.id,
                from_task_id=from_task.id,
                to_task_id=to_task.id,
            )
            created_edges.append(edge)
    tpl.usage_count = int(tpl.usage_count or 0) + 1
    tpl.updated_at = utcnow()
    await _audit(
        db,
        principal,
        ctx,
        action='collab.template.apply',
        target_type='collab_flow_template',
        target_id=tpl.id,
        detail={'goal_id': str(goal.id), 'task_count': len(created_tasks), 'edge_count': len(created_edges)},
    )
    await db.commit()
    await db.refresh(goal)
    return CollabGoalGraphOut(
        goal=CollabGoalOut.model_validate(goal),
        tasks=[build_task_out(t, []) for t in created_tasks],
        edges=[CollabTaskEdgeOut.model_validate(e) for e in created_edges],
        proposals_pending=[],
    )


