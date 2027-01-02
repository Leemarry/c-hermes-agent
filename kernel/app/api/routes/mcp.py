import base64
import json
import mimetypes
import uuid
from typing import Any
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import get_mcp_principal
from app.api.routes.assets import append_version, move_asset, readable_asset, trace_asset_lineage, version_target
from app.api.routes.audit import list_audit_logs
from app.api.routes.drawers import create_access_request, create_collection, create_drawer, decide_access_request, kick_drawer_member, list_drawers, upsert_drawer_grant
from app.api.routes.governance import ContentDecisionRequest, decide_asset_publication
from app.api.routes.search import SearchRequest
from app.api.routes.steward_tools import drawer_recent_digest, pending_approvals_list
from app.api.routes.wiki import get_wiki_page_detail
from app.biz_registry.loader import all_biz_mcp_tools, get_biz_mcp_tool, is_module_enabled_for_tenant
from app.db.session import get_db
from app.models.asset import AssetNode, AssetVersion, Collection, OriginRecord
from app.models.collab import CollabGoal, CollabTask, CollabTaskEdge, utcnow as collab_utcnow
from app.models.drawer import AccessRequest, Drawer
from app.models.tenant import Tenant
from app.schemas import AccessRequestCreate, AccessRequestDecision, AssetMoveRequest, CollectionCreate, DrawerCreate, DrawerGrantUpsert
from app.schemas.steward import DrawerRecentDigestIn, PendingApprovalsIn, StewardResolveContextIn
from app.services.admin_rbac_service import resolve_user_permissions
from app.services.channel_schedule_bridge import schedule_tool
from app.services.audit_service import record_audit
from app.services.collab_service import (
    enforce_collab_privacy_gate,
    get_task_assignee_map,
    normalize_deliverable_link,
    resolve_task_assignee_ids,
)
from app.services.event_service import publish_event
from app.services.org_lookup_service import list_org_dept_members, lookup_org_members
from app.services.permission_service import AuthPrincipal, delegation_drawers, require_agent_delegation, resolve_collection_access, resolve_drawer_access
from app.services.pipeline_service import process_asset_ingest
from app.services.quota_service import consume_quota
from app.services.retrieval_tools_service import (
    tool_get_asset_outline,
    tool_list_catalog,
    tool_read_asset_slice,
    tool_search_exact,
    tool_search_hybrid,
)
from app.services.search_service import federated_hybrid_search
from app.services.steward_service import StewardAccess, denied, resolve_steward_context, touch_mount
from app.services.storage_service import read_object_bytes, store_asset_blob

router = APIRouter(tags=['MCP Server'])
MOUNT_ONLY = {'schedule_create', 'schedule_list', 'schedule_delete', 'steward_resolve_context', 'drawer_recent_digest', 'pending_approvals_list'}
MCP_TOOLS: list[dict[str, Any]] = [
    {'name': 'steward_resolve_context', 'description': '按当前挂载、通道和 Web 委托返回会话模式及每个工具可访问的抽屉。', 'inputSchema': StewardResolveContextIn.model_json_schema()},
    {'name': 'drawer_recent_digest', 'description': '查询当前通道获准读取的近期文件版本和已提交 Wiki 修订，可附变更摘要。', 'inputSchema': DrawerRecentDigestIn.model_json_schema()},
    {'name': 'pending_approvals_list', 'description': '在已验证的个人通道汇总当前可处理的加入申请、内容审批和 Wiki 候选。', 'inputSchema': PendingApprovalsIn.model_json_schema()},
    {'name': 'drawer_list_accessible', 'description': '列出当前员工有权访问的个人、协同与公共大抽屉（含空间配额）及可发现申请的抽屉。', 'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'drawer_create_collab', 'description': '从当前员工个人主配额划拨空间创建一个多人协同抽屉（需 Web 确认授权 drawer:create_collab）。', 'inputSchema': {'type': 'object', 'properties': {'name': {'type': 'string'}, 'description': {'type': 'string'}, 'carve_quota_mb': {'type': 'integer', 'default': 1024}, 'visibility_mode': {'type': 'string', 'enum': ['hidden', 'discoverable'], 'default': 'hidden'}, 'join_policy': {'type': 'string', 'enum': ['invite_only', 'approval_required'], 'default': 'invite_only'}, 'initial_member_ids': {'type': 'array', 'items': {'type': 'string'}}, 'initial_member_role': {'type': 'string', 'default': 'editor'}}, 'required': ['name']}},
    {'name': 'drawer_manage_member', 'description': '邀请成员/部门/群组加入抽屉或踢除已有授权（需 Web 授权 member:manage_owned）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string'}, 'operation': {'type': 'string', 'enum': ['invite', 'kick']}, 'subject_type': {'type': 'string', 'enum': ['user', 'department', 'group'], 'default': 'user'}, 'subject_id': {'type': 'string'}, 'grant_id': {'type': 'string'}, 'role': {'type': 'string', 'default': 'editor'}, 'expires_days': {'type': 'integer'}}, 'required': ['drawer_id', 'operation']}},
    {'name': 'collection_manage', 'description': '在抽屉内创建自定义子分类（图库、客户资源、工作记录、通用文档）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string'}, 'name': {'type': 'string'}, 'collection_kind': {'type': 'string', 'enum': ['general', 'gallery', 'customer', 'worklog'], 'default': 'general'}}, 'required': ['drawer_id', 'name']}},
    {'name': 'file_upload_text_or_base64', 'description': '上传文本笔记、工作记录或 Base64 文件/图片到指定抽屉，未指定分类时自动 AI 归类与打标并构建索引。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string'}, 'collection_id': {'type': 'string'}, 'filename': {'type': 'string'}, 'text_content': {'type': 'string'}, 'base64_content': {'type': 'string'}, 'mime_type': {'type': 'string'}, 'tags': {'type': 'array', 'items': {'type': 'string'}}, 'compile_wiki': {'type': 'boolean'}, 'commit_message': {'type': 'string', 'default': 'Agent 自动归档上传'}}, 'required': ['drawer_id', 'filename']}},
    {'name': 'file_get_download_link', 'description': '校验下载权限后返回文件访问入口与元数据（viewer_preview 禁下载角色将被拦截）。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string'}}, 'required': ['asset_id']}},
    {'name': 'kb_federated_search', 'description': '在当前员工权限边界内联邦检索个人+协同+公共大抽屉的 LLM Wiki、正文切片与图库文件。', 'inputSchema': {'type': 'object', 'properties': {'query': {'type': 'string'}, 'drawer_id': {'type': 'string'}, 'limit': {'type': 'integer', 'default': 15}}, 'required': ['query']}},
    {'name': 'list_catalog', 'description': '列出当前有权限的空间、子分类与已发布文档目录（含版本号、标签与一句话摘要）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string', 'format': 'uuid'}, 'query': {'type': 'string'}, 'limit': {'type': 'integer', 'default': 30}}}},
    {'name': 'search_hybrid', 'description': '执行 BM25 + 向量 HNSW + RRF + 精排混合检索（严格前置 SQL ACL 与隐私出口闸门）。', 'inputSchema': {'type': 'object', 'properties': {'query': {'type': 'string'}, 'drawer_id': {'type': 'string', 'format': 'uuid'}, 'limit': {'type': 'integer', 'default': 12}}, 'required': ['query']}},
    {'name': 'search_exact', 'description': '在权限内文档切片中执行精确子串或有界正则定位（适合合同号、报错码、金额、代码符号）。', 'inputSchema': {'type': 'object', 'properties': {'pattern': {'type': 'string'}, 'is_regex': {'type': 'boolean', 'default': False}, 'drawer_id': {'type': 'string', 'format': 'uuid'}, 'limit': {'type': 'integer', 'default': 20}}, 'required': ['pattern']}},
    {'name': 'get_asset_outline', 'description': '获取单份已发布文档的章节大纲树、总块数、总行数与当前版本号。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string', 'format': 'uuid'}}, 'required': ['asset_id']}},
    {'name': 'read_asset_slice', 'description': '按 chunk_start..chunk_end 或 line_start..line_end 读取已发布文档原文切片，彻底避免长文截断。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string', 'format': 'uuid'}, 'chunk_start': {'type': 'integer', 'default': 0}, 'chunk_end': {'type': 'integer', 'default': 2}, 'line_start': {'type': 'integer'}, 'line_end': {'type': 'integer'}}, 'required': ['asset_id']}},
    {'name': 'wiki_read_and_cite', 'description': '读取指定 LLM Wiki 知识页全文及其关联的最源头引用锚点。', 'inputSchema': {'type': 'object', 'properties': {'page_id': {'type': 'string'}}, 'required': ['page_id']}},
    {'name': 'asset_trace_origin', 'description': '根据任意文件 ID 追寻其最源头上传人、原始抽屉、流转路径与版本 Diff。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string'}}, 'required': ['asset_id']}},
    {'name': 'asset_move', 'description': '在有权限的抽屉之间移动文件并同步 ACL 索引。', 'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': {'asset_id': {'type': 'string', 'format': 'uuid'}, 'expected_source_drawer_id': {'type': 'string', 'format': 'uuid'}, 'target_drawer_id': {'type': 'string', 'format': 'uuid'}, 'target_collection_id': {'type': 'string', 'format': 'uuid'}}, 'required': ['asset_id', 'expected_source_drawer_id', 'target_drawer_id']}},
    {'name': 'doc_read', 'description': '读取已发布的文本、Word 或 Excel 文件当前版本。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string'}}, 'required': ['asset_id']}},
    {'name': 'doc_write_version', 'description': '按读取时的版本号创建新版本。文本用 text_content，Office 用 content_base64。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string'}, 'base_version_num': {'type': 'integer', 'minimum': 1}, 'text_content': {'type': 'string'}, 'content_base64': {'type': 'string'}, 'commit_message': {'type': 'string'}}, 'required': ['asset_id', 'base_version_num']}},
    {'name': 'access_request_submit', 'description': '代表员工向白名单内可发现抽屉提交加入申请（需 Web 确认授权 access:request_join）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string'}, 'requested_role': {'type': 'string', 'default': 'viewer_download'}, 'requested_expires_days': {'type': 'integer'}, 'reason': {'type': 'string'}}, 'required': ['drawer_id', 'reason']}},
    {'name': 'access_request_decide', 'description': '代抽屉主（如 1G 协同空间）或监管（如公共大抽屉）审批他人的抽屉加入申请（需 Web 确认授权）。', 'inputSchema': {'type': 'object', 'properties': {'request_id': {'type': 'string'}, 'decision': {'type': 'string', 'enum': ['approve', 'reject', 'retract']}, 'granted_role': {'type': 'string'}, 'expires_days': {'type': 'integer'}, 'note': {'type': 'string', 'default': '通过 AI Agent 对话审批'}}, 'required': ['request_id', 'decision']}},
    {'name': 'governance_decide_content', 'description': '代分监管或总监管审批公共大抽屉的待审核文件发布（需 Web 授权 governance:approve_content）。', 'inputSchema': {'type': 'object', 'properties': {'asset_id': {'type': 'string'}, 'decision': {'type': 'string', 'enum': ['approve', 'reject', 'retract']}, 'note': {'type': 'string', 'default': '通过 AI Agent 对话审批'}}, 'required': ['asset_id', 'decision']}},
    {'name': 'feed_and_audit_summary', 'description': '获取近期审计动态与变更摘要（按当前员工权限范围过滤）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string'}, 'limit': {'type': 'integer', 'default': 20}}}},
    {'name': 'schedule_create', 'description': '在本会话创建提醒。默认只提醒一次，重复提醒时指定 once=false。', 'inputSchema': {'type': 'object', 'properties': {'prompt': {'type': 'string', 'maxLength': 2000}, 'cron_expr': {'type': 'string', 'description': '五段 cron 表达式，例如每天早上十点为 0 10 * * *'}, 'timezone_name': {'type': 'string', 'default': 'Asia/Shanghai'}, 'once': {'type': 'boolean', 'default': True}}, 'required': ['cron_expr', 'prompt']}},
    {'name': 'schedule_list', 'description': '列出本会话提醒。', 'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'schedule_delete', 'description': '取消本会话提醒。', 'inputSchema': {'type': 'object', 'properties': {'schedule_id': {'type': 'string'}}, 'required': ['schedule_id']}},
    {'name': 'harness_task_run', 'description': '在指定抽屉中进行一次只读问答，返回答案与出处。', 'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['drawer_id', 'prompt'], 'properties': {'drawer_id': {'type': 'string', 'format': 'uuid'}, 'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 2000}}}},
    {'name': 'collab_list_my_tasks', 'description': '列出当前授权协作空间中我负责或待我确认的协作任务（需 collab:task:read，个人私密盘永不返回）。', 'inputSchema': {'type': 'object', 'properties': {'drawer_id': {'type': 'string', 'format': 'uuid'}, 'filter': {'type': 'string', 'enum': ['assigned', 'waiting_approval', 'all'], 'default': 'all'}, 'limit': {'type': 'integer', 'default': 30}}}},
    {'name': 'collab_get_task', 'description': '读取单条协作任务详情、所属目标、验收标准、依赖与交付物（需 collab:task:read，严守隐私闸门）。', 'inputSchema': {'type': 'object', 'required': ['task_id'], 'properties': {'task_id': {'type': 'string', 'format': 'uuid'}}}},
    {'name': 'collab_submit_deliverable', 'description': '向协作任务提交成品交付物（说明 + 文本/Base64 文件或链接），存回空间保 origin_id 并转待确认（需 collab:task:deliver）。', 'inputSchema': {'type': 'object', 'required': ['task_id', 'note'], 'properties': {'task_id': {'type': 'string', 'format': 'uuid'}, 'note': {'type': 'string', 'minLength': 1, 'maxLength': 4000}, 'filename': {'type': 'string'}, 'text_content': {'type': 'string'}, 'base64_content': {'type': 'string'}, 'mime_type': {'type': 'string'}, 'link': {'type': 'string'}}}},
    {'name': 'collab_report_task_progress', 'description': '向协作任务写入一句当前进展摘要（需 collab:task:deliver）。', 'inputSchema': {'type': 'object', 'required': ['task_id', 'progress_note'], 'properties': {'task_id': {'type': 'string', 'format': 'uuid'}, 'progress_note': {'type': 'string', 'minLength': 1, 'maxLength': 500}}}},
    {'name': 'org_member_lookup', 'description': '纯只读按姓名/用户名查询同租户在职同事（默认隐藏邮箱手机，重名时返回候选列表并要求向用户澄清，严禁猜测 UUID）。', 'inputSchema': {'type': 'object', 'required': ['query'], 'properties': {'query': {'type': 'string', 'minLength': 1, 'maxLength': 80}, 'department_id': {'type': 'string', 'format': 'uuid'}, 'group_id': {'type': 'string', 'format': 'uuid'}, 'limit': {'type': 'integer', 'default': 10}}}},
    {'name': 'org_dept_members', 'description': '纯只读列出同租户指定部门或小组的在职成员清单（默认隐藏邮箱手机）。', 'inputSchema': {'type': 'object', 'properties': {'department_id': {'type': 'string', 'format': 'uuid'}, 'department_name': {'type': 'string'}, 'group_id': {'type': 'string', 'format': 'uuid'}, 'group_name': {'type': 'string'}, 'limit': {'type': 'integer', 'default': 50}}}},
]


def get_mcp_tools() -> list[dict[str, Any]]:
    return [*MCP_TOOLS, *({'name': s.name, 'description': s.description, 'inputSchema': s.input_schema} for _, s in all_biz_mcp_tools())]


async def _dispatch_biz_mcp_tool(name: str, args: dict[str, Any], principal: AuthPrincipal, db: AsyncSession):
    entry = get_biz_mcp_tool(name)
    if entry is None:
        return None
    mod, spec = entry
    tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
    if not is_module_enabled_for_tenant(tenant, mod.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='业务模块未开通')
    if spec.required_permission and principal.user.global_role != 'super_admin' and spec.required_permission not in set(await resolve_user_permissions(db, principal.user)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail='缺少业务模块功能权限')
    action, target_type = f'mcp.biz.{mod.id}.{spec.name}', f'biz:{mod.id}'
    grants = [await require_agent_delegation(db, principal, scope_key=sc, action=action, target_type=target_type) for sc in spec.required_scopes]
    first_grant = next((g for g in grants if g is not None), None)
    await record_audit(db, action=action, target_type=target_type, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id if principal.agent_token else None, delegation_grant_id=first_grant.id if first_grant else None, detail_json={'module_id': mod.id, 'tool': spec.name, 'forwarded_to': mod.api_base_url or 'unconfigured'}, ip_address=principal.ip_address)
    await db.commit()
    raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=f'业务工具 {spec.name} 由独立业务服务 {mod.id} 提供，请经 {mod.api_base_url or "业务服务地址"} 调用')


async def external_question(db, principal, args):
    from app.services.web_chat_gateway import answer_once
    from app.services.search_service import compute_user_acl_filters
    if not principal.agent_token or principal.mount_id:
        raise HTTPException(403, '仅限个人外部助手授权')
    prompt = args.get('prompt')
    if set(args) != {'drawer_id', 'prompt'} or not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 2000 or not isinstance(args['drawer_id'], str):
        raise HTTPException(422, '请指定一个抽屉及一个问题')
    drawer_id = uuid.UUID(args['drawer_id'])

    async def authorize():
        grants = [await require_agent_delegation(db, principal, scope_key=sc, drawer_id=drawer_id, action='harness.authorize', target_type='drawer') for sc in ('harness:run', 'kb:search')]
        acl = await compute_user_acl_filters(db, principal.user, target_drawer_id=drawer_id, agent=bool(principal.agent_token))
        if drawer_id not in acl or acl[drawer_id].drawer.ai_privacy_mode == 'disabled':
            raise HTTPException(403, '该抽屉未开放知识任务')
        return acl, [g.id for g in grants]

    acl, grants = await authorize()
    result = await answer_once(db, user=principal.user, acl=acl, prompt=prompt.strip())
    current, confirmed = await authorize()
    if confirmed != grants or current != acl:
        raise HTTPException(403, '授权已变更，请重试')
    await record_audit(db, action='harness.task_run', target_type='drawer', target_id=drawer_id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, drawer_id=drawer_id, agent_token_id=principal.agent_token.id, delegation_grant_id=grants[0], detail_json={'search_grant_id': str(grants[1]), 'status': result['status']}, ip_address=principal.ip_address)
    await db.commit()
    return {k: result[k] for k in ('content', 'citations', 'status')}


async def _collab_mcp_load_task(db: AsyncSession, principal: AuthPrincipal, task_id: uuid.UUID, *, scope_key: str, required_cap: str, action: str):
    if not principal.agent_token:
        raise HTTPException(403, '协作任务连接器工具需要已授权的 Agent Token')
    task = await db.scalar(select(CollabTask).where(CollabTask.tenant_id == principal.tenant_id, CollabTask.id == task_id))
    if task is None:
        raise HTTPException(404, '协作任务不存在')
    drawer = await db.scalar(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == task.drawer_id, Drawer.status == 'active'))
    if drawer is None or drawer.drawer_type != 'collab':
        raise HTTPException(403, '仅允许访问活跃的协作空间任务（个人空间禁止访问）')
    access = await resolve_drawer_access(db, principal.user, drawer)
    if not access.allows(required_cap):
        raise HTTPException(403, '当前账号无权操作此协作空间任务')
    grant = await require_agent_delegation(db, principal, scope_key=scope_key, action=action, target_type='collab_task', drawer_id=drawer.id, target_id=task.id)
    await enforce_collab_privacy_gate(db, principal=principal, drawer=drawer, action=action, target_type='collab_task', target_id=task.id, delegation_grant_id=grant.id if grant else None)
    goal = await db.scalar(select(CollabGoal).where(CollabGoal.tenant_id == principal.tenant_id, CollabGoal.id == task.goal_id))
    return task, goal, drawer, grant


async def _dispatch_mcp_tool(name: str, args: dict[str, Any], principal: AuthPrincipal, db: AsyncSession) -> Any:
    if name == 'harness_task_run':
        return await external_question(db, principal, args)
    if name == 'collab_list_my_tasks':
        if not principal.agent_token:
            raise HTTPException(403, '协作任务连接器工具需要已授权的 Agent Token')
        drawer_filter = uuid.UUID(args['drawer_id']) if args.get('drawer_id') else None
        grant = await require_agent_delegation(db, principal, scope_key='collab:task:read', action='mcp.collab.list_my_tasks', target_type='drawer', drawer_id=drawer_filter)
        whitelisted = delegation_drawers(grant)
        drawer_stmt = select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.drawer_type == 'collab', Drawer.status == 'active')
        if drawer_filter is not None:
            drawer_stmt = drawer_stmt.where(Drawer.id == drawer_filter)
        if whitelisted is not None:
            drawer_stmt = drawer_stmt.where(Drawer.id.in_(whitelisted or {uuid.UUID(int=0)}))
        drawers = (await db.execute(drawer_stmt)).scalars().all()
        allowed_drawers: dict[uuid.UUID, Drawer] = {}
        for d in drawers:
            if d.ai_privacy_mode == 'disabled':
                continue
            acc = await resolve_drawer_access(db, principal.user, d)
            if acc.allows('view_meta'):
                allowed_drawers[d.id] = d
        if not allowed_drawers:
            return {'tasks': [], 'total': 0}
        goals = (await db.execute(select(CollabGoal).where(CollabGoal.tenant_id == principal.tenant_id, CollabGoal.drawer_id.in_(allowed_drawers.keys()), CollabGoal.status != 'archived'))).scalars().all()
        goal_map = {g.id: g for g in goals}
        if not goal_map:
            return {'tasks': [], 'total': 0}
        tasks = (await db.execute(select(CollabTask).where(CollabTask.tenant_id == principal.tenant_id, CollabTask.goal_id.in_(goal_map.keys())).order_by(CollabTask.updated_at.desc()).limit(max(1, min(100, int(args.get('limit') or 30)))))).scalars().all()
        assignee_map = await get_task_assignee_map(db, tenant_id=principal.tenant_id, task_ids=[t.id for t in tasks])
        flt = str(args.get('filter') or 'all')
        items = []
        for t in tasks:
            assignees = assignee_map.get(t.id) or ([t.assignee_user_id] if t.assignee_user_id else [])
            is_mine = principal.user.id in assignees or (goal_map[t.goal_id].owner_user_id == principal.user.id)
            if flt == 'assigned' and not is_mine:
                continue
            if flt == 'waiting_approval' and t.status != 'waiting_approval':
                continue
            if flt == 'all' and not (is_mine or t.status == 'waiting_approval'):
                continue
            items.append({'task_id': str(t.id), 'drawer_id': str(t.drawer_id), 'drawer_name': allowed_drawers[t.drawer_id].name, 'goal_id': str(t.goal_id), 'goal_title': goal_map[t.goal_id].title, 'step_code': t.step_code, 'title': t.title, 'status': t.status, 'priority': t.priority, 'executor_kind': getattr(t, 'executor_kind', 'human'), 'output_format': getattr(t, 'output_format', 'html'), 'due_at': t.due_at.isoformat() if t.due_at else None, 'progress_note': getattr(t, 'progress_note', '')})
        await record_audit(db, action='mcp.collab.list_my_tasks', target_type='drawer', target_id=drawer_filter, drawer_id=drawer_filter, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=grant.id if grant else None, detail_json={'count': len(items), 'filter': flt}, ip_address=principal.ip_address)
        await db.commit()
        return {'tasks': items, 'total': len(items)}
    if name == 'collab_get_task':
        task, goal, drawer, grant = await _collab_mcp_load_task(db, principal, uuid.UUID(args['task_id']), scope_key='collab:task:read', required_cap='view_meta', action='mcp.collab.get_task')
        edges = (await db.execute(select(CollabTaskEdge).where(CollabTaskEdge.tenant_id == principal.tenant_id, CollabTaskEdge.goal_id == task.goal_id))).scalars().all()
        up_ids = [str(e.from_task_id) for e in edges if e.to_task_id == task.id]
        down_ids = [str(e.to_task_id) for e in edges if e.from_task_id == task.id]
        await record_audit(db, action='mcp.collab.get_task', target_type='collab_task', target_id=task.id, drawer_id=drawer.id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=grant.id if grant else None, detail_json={'goal_id': str(task.goal_id)}, ip_address=principal.ip_address)
        await db.commit()
        return {'task_id': str(task.id), 'drawer_id': str(drawer.id), 'drawer_name': drawer.name, 'goal_id': str(task.goal_id), 'goal_title': goal.title if goal else '', 'acceptance_criteria': list(goal.acceptance_criteria or []) if goal else [], 'step_code': task.step_code, 'title': task.title, 'description': task.description, 'status': task.status, 'priority': task.priority, 'executor_kind': getattr(task, 'executor_kind', 'human'), 'output_format': getattr(task, 'output_format', 'html'), 'deliverable_note': getattr(task, 'deliverable_note', ''), 'deliverable_asset_id': str(task.deliverable_asset_id) if getattr(task, 'deliverable_asset_id', None) else None, 'deliverable_link': getattr(task, 'deliverable_link', None), 'review_note': getattr(task, 'review_note', ''), 'progress_note': getattr(task, 'progress_note', ''), 'upstream_task_ids': up_ids, 'downstream_task_ids': down_ids}
    if name == 'collab_report_task_progress':
        task, goal, drawer, grant = await _collab_mcp_load_task(db, principal, uuid.UUID(args['task_id']), scope_key='collab:task:deliver', required_cap='edit_own', action='mcp.collab.report_progress')
        note = str(args.get('progress_note') or '').strip()[:500]
        if not note:
            raise HTTPException(422, 'progress_note 不能为空')
        task.progress_note = note
        task.version += 1
        task.updated_at = collab_utcnow()
        await record_audit(db, action='mcp.collab.report_progress', target_type='collab_task', target_id=task.id, drawer_id=drawer.id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=grant.id if grant else None, detail_json={'progress_note': note}, ip_address=principal.ip_address)
        await db.commit()
        return {'task_id': str(task.id), 'progress_note': note, 'version': task.version}
    if name == 'collab_submit_deliverable':
        task, goal, drawer, grant = await _collab_mcp_load_task(db, principal, uuid.UUID(args['task_id']), scope_key='collab:task:deliver', required_cap='edit_own', action='mcp.collab.submit_deliverable')
        if goal is not None and goal.status == 'archived':
            raise HTTPException(409, '目标已归档，无法提交交付物')
        note = str(args.get('note') or '').strip()[:4000]
        link = normalize_deliverable_link(args.get('link'))
        if not note and not link and not args.get('text_content') and not args.get('base64_content'):
            raise HTTPException(422, '请提供交付说明、成品文件内容或交付链接')
        asset_id: uuid.UUID | None = None
        origin_id: uuid.UUID | None = task.origin_id
        if args.get('text_content') or args.get('base64_content'):
            filename = str(args.get('filename') or f'task-{str(task.id)[:8]}.md').strip()[:180]
            raw_bytes = base64.b64decode(args['base64_content'], validate=True) if args.get('base64_content') else str(args.get('text_content') or '').encode('utf-8')
            mime_type = args.get('mime_type') or mimetypes.guess_type(filename)[0] or 'text/plain'
            await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=len(raw_bytes))
            sha256, obj_key, thumb_key = await store_asset_blob(raw_bytes, mime_type)
            origin = OriginRecord(origin_uploader_id=principal.user.id, origin_drawer_id=drawer.id, origin_filename=filename, origin_sha256=sha256, origin_channel=principal.auth_mode, origin_agent_id=principal.agent_token.id)
            db.add(origin)
            await db.flush()
            pub_status = 'pending_stage1' if drawer.publish_policy == 'pre_audit' else 'published'
            node = AssetNode(drawer_id=drawer.id, collection_id=None, origin_id=origin.id, derivation_type='original', title=filename, mime_type=mime_type, current_version_num=1, tags_json=['collab-deliverable', 'mcp-connector'], publish_status=pub_status, created_by=principal.user.id)
            db.add(node)
            await db.flush()
            ver = AssetVersion(asset_id=node.id, version_num=1, blob_sha256=sha256, minio_object_key=obj_key, thumbnail_object_key=thumb_key, size_bytes=len(raw_bytes), editor_user_id=principal.user.id, via_agent_id=principal.agent_token.id, commit_message=f'外部连接器交付：{task.title}'[:200], diff_summary='MCP 协作任务交付上传')
            db.add(ver)
            await db.flush()
            node.current_version_id = ver.id
            asset_id, origin_id = node.id, origin.id
            task.deliverable_asset_id = node.id
        if note:
            task.deliverable_note = note
        if link is not None:
            task.deliverable_link = link
        task.status = 'waiting_approval'
        task.version += 1
        task.updated_at = collab_utcnow()
        recipients = list(dict.fromkeys(([goal.owner_user_id] if goal else []) + await resolve_task_assignee_ids(db, tenant_id=principal.tenant_id, task=task)))
        if recipients:
            await publish_event(db, event_type='collab.task.deliverable_submitted', summary=f'外部连接器已提交任务「{task.title}」交付物，待负责人验收', recipient_user_ids=recipients, drawer_id=drawer.id, context={'task_id': str(task.id), 'goal_id': str(task.goal_id), 'drawer_id': str(drawer.id), 'deliverable_asset_id': str(asset_id) if asset_id else None}, urgency='normal', notify_mode='members')
        await record_audit(db, action='mcp.collab.submit_deliverable', target_type='collab_task', target_id=task.id, drawer_id=drawer.id, origin_id=origin_id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=grant.id if grant else None, detail_json={'deliverable_asset_id': str(asset_id) if asset_id else None, 'has_link': bool(link), 'status': task.status}, ip_address=principal.ip_address)
        await db.commit()
        return {'task_id': str(task.id), 'status': task.status, 'deliverable_asset_id': str(asset_id) if asset_id else None, 'origin_id': str(origin_id) if origin_id else None, 'version': task.version}
    if name == 'drawer_list_accessible':
        if principal.mount_id:
            rows = await db.execute(select(Drawer.id, Drawer.name, Drawer.drawer_type).where(Drawer.tenant_id == principal.tenant_id, Drawer.id.in_(principal.tool_drawer_ids or set()), Drawer.status == 'active').order_by(Drawer.created_at))
            return {'accessible': [dict(r) for r in rows.mappings()], 'discoverable': []}
        return await list_drawers(principal=principal, db=db)
    if name == 'drawer_create_collab':
        return await create_drawer(body=DrawerCreate(name=args['name'], description=args.get('description', ''), drawer_type='collab', carve_quota_mb=int(args.get('carve_quota_mb', 1024)), visibility_mode=args.get('visibility_mode', 'hidden'), join_policy=args.get('join_policy', 'invite_only'), initial_member_ids=[uuid.UUID(i) for i in args.get('initial_member_ids', [])], initial_member_role=args.get('initial_member_role', 'editor')), principal=principal, db=db)
    if name == 'drawer_manage_member':
        d_id = uuid.UUID(args['drawer_id'])
        if args['operation'] == 'invite':
            return await upsert_drawer_grant(drawer_id=d_id, body=DrawerGrantUpsert(subject_type=args.get('subject_type', 'user'), subject_id=uuid.UUID(args['subject_id']), role=args.get('role', 'editor'), expires_days=args.get('expires_days')), principal=principal, db=db)
        g_id = uuid.UUID(args['grant_id'])
        await kick_drawer_member(drawer_id=d_id, grant_id=g_id, principal=principal, db=db)
        return {'status': 'kicked', 'grant_id': str(g_id)}
    if name == 'collection_manage':
        return await create_collection(drawer_id=uuid.UUID(args['drawer_id']), body=CollectionCreate(name=args['name'], collection_kind=args.get('collection_kind', 'general')), principal=principal, db=db)
    if name == 'file_upload_text_or_base64':
        drawer_id, col_id = uuid.UUID(args['drawer_id']), (uuid.UUID(args['collection_id']) if args.get('collection_id') else None)
        drawer = (await db.execute(select(Drawer).where(Drawer.tenant_id == principal.tenant_id, Drawer.id == drawer_id, Drawer.status == 'active'))).scalar_one_or_none()
        if drawer is None:
            raise HTTPException(status_code=404, detail='抽屉不存在')
        if col_id and not await db.scalar(select(Collection.id).where(Collection.tenant_id == principal.tenant_id, Collection.id == col_id, Collection.drawer_id == drawer.id)):
            raise denied()
        if not (await resolve_collection_access(db, principal.user, drawer, col_id)).allows('upload'):
            raise HTTPException(status_code=403, detail='无权向目标抽屉或分类上传')
        scope_key = 'file:submit_public' if drawer.drawer_type in ('company_public', 'department') else 'file:upload_personal'
        ag_grant = await require_agent_delegation(db, principal, scope_key=scope_key, action='mcp.file_upload', target_type='drawer', drawer_id=drawer_id)
        filename = args['filename']
        raw_bytes = base64.b64decode(args['base64_content'], validate=True) if args.get('base64_content') else (args.get('text_content') or '').encode('utf-8')
        mime_type = args.get('mime_type') or mimetypes.guess_type(filename)[0] or 'text/plain'
        await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=len(raw_bytes))
        sha256, obj_key, thumb_key = await store_asset_blob(raw_bytes, mime_type)
        origin = OriginRecord(origin_uploader_id=principal.user.id, origin_drawer_id=drawer.id, origin_filename=filename, origin_sha256=sha256, origin_channel=principal.auth_mode, origin_agent_id=principal.agent_token.id if principal.agent_token else None)
        db.add(origin)
        await db.flush()
        pub_status = 'pending_stage1' if drawer.publish_policy == 'pre_audit' else 'published'
        node = AssetNode(drawer_id=drawer.id, collection_id=col_id, origin_id=origin.id, derivation_type='original', title=filename, mime_type=mime_type, current_version_num=1, tags_json=[str(t) for t in args.get('tags', [])], publish_status=pub_status, created_by=principal.user.id)
        db.add(node)
        await db.flush()
        ver = AssetVersion(asset_id=node.id, version_num=1, blob_sha256=sha256, minio_object_key=obj_key, thumbnail_object_key=thumb_key, size_bytes=len(raw_bytes), editor_user_id=principal.user.id, via_agent_id=principal.agent_token.id if principal.agent_token else None, commit_message=args.get('commit_message', 'Agent 自动归档上传'), diff_summary='MCP Agent 初始上传')
        db.add(ver)
        await db.flush()
        node.current_version_id = ver.id
        await record_audit(db, action='asset.upload', target_type='asset', actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id if principal.agent_token else None, delegation_grant_id=ag_grant.id if ag_grant else None, target_id=node.id, drawer_id=drawer.id, origin_id=origin.id, detail_json={'filename': filename, 'size_bytes': len(raw_bytes)}, ip_address=principal.ip_address)
        await db.commit()
        return {'asset_id': str(node.id), 'origin_id': str(origin.id), 'publish_status': pub_status, 'ingest': await process_asset_ingest(db, asset_id=node.id, version_id=ver.id, compile_wiki=None if principal.mount_id else args.get('compile_wiki'))}
    if name == 'file_get_download_link':
        node, drawer, acc = await readable_asset(db, principal.user, uuid.UUID(args['asset_id']), principal)
        if not acc.allows('download'):
            raise HTTPException(status_code=403, detail='无权下载该原文件（可能受仅预览权限限制）')
        grant = await require_agent_delegation(db, principal, scope_key='file:download_url', action='mcp.download_link', target_type='asset', drawer_id=drawer.id, target_id=node.id)
        await record_audit(db, action='mcp.download_link', target_type='asset', actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id if principal.agent_token else None, delegation_grant_id=grant.id if grant else None, target_id=node.id, drawer_id=drawer.id, origin_id=node.origin_id, ip_address=principal.ip_address)
        await db.commit()
        return {'asset_id': str(node.id), 'title': node.title, 'api_download_path': f'/api/v1/assets/{node.id}/content?download=true', 'api_preview_path': f'/api/v1/assets/{node.id}/content?download=false'}
    if name == 'kb_federated_search':
        body = SearchRequest.model_validate({'limit': 15, **args})
        grant = await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.kb_search', target_type='search', drawer_id=body.drawer_id)
        hits, terms = await federated_hybrid_search(db, user=principal.user, query=body.query, drawer_id=body.drawer_id, limit=body.limit, allowed_drawer_ids=principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant), published_only=bool(principal.agent_token), agent=bool(principal.agent_token))
        return {'total': len(hits), 'expanded_terms': terms, 'hits': hits}
    if name == 'list_catalog':
        d_id = uuid.UUID(args['drawer_id']) if args.get('drawer_id') else None
        grant = await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.list_catalog', target_type='search', drawer_id=d_id)
        allowed = principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant)
        return await tool_list_catalog(db, user=principal.user, drawer_id=d_id, allowed_drawer_ids=allowed, query=args.get('query'), limit=int(args.get('limit') or 30), agent=bool(principal.agent_token))
    if name == 'org_member_lookup':
        await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.org_member_lookup', target_type='org')
        dept_id = uuid.UUID(args['department_id']) if args.get('department_id') else None
        grp_id = uuid.UUID(args['group_id']) if args.get('group_id') else None
        return await lookup_org_members(
            db, tenant_id=principal.tenant_id, query=str(args.get('query') or ''),
            department_id=dept_id, group_id=grp_id, limit=int(args.get('limit') or 10),
        )
    if name == 'org_dept_members':
        await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.org_dept_members', target_type='org')
        dept_id = uuid.UUID(args['department_id']) if args.get('department_id') else None
        grp_id = uuid.UUID(args['group_id']) if args.get('group_id') else None
        return await list_org_dept_members(
            db, tenant_id=principal.tenant_id,
            department_id=dept_id, department_name=args.get('department_name'),
            group_id=grp_id, group_name=args.get('group_name'),
            limit=int(args.get('limit') or 50),
        )
    if name == 'search_hybrid':
        d_id = uuid.UUID(args['drawer_id']) if args.get('drawer_id') else None
        grant = await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.search_hybrid', target_type='search', drawer_id=d_id)
        allowed = principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant)
        return await tool_search_hybrid(db, user=principal.user, query=str(args['query']), drawer_id=d_id, allowed_drawer_ids=allowed, limit=int(args.get('limit') or 12), agent=bool(principal.agent_token))
    if name == 'search_exact':
        d_id = uuid.UUID(args['drawer_id']) if args.get('drawer_id') else None
        grant = await require_agent_delegation(db, principal, scope_key='kb:search', action='mcp.search_exact', target_type='search', drawer_id=d_id)
        allowed = principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant)
        return await tool_search_exact(db, user=principal.user, pattern=str(args['pattern']), is_regex=bool(args.get('is_regex', False)), drawer_id=d_id, allowed_drawer_ids=allowed, limit=int(args.get('limit') or 20), agent=bool(principal.agent_token))
    if name == 'get_asset_outline':
        a_id = uuid.UUID(args['asset_id'])
        grant = await require_agent_delegation(db, principal, scope_key='file:read', action='mcp.get_asset_outline', target_type='asset', target_id=a_id)
        allowed = principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant)
        return await tool_get_asset_outline(db, user=principal.user, asset_id=a_id, allowed_drawer_ids=allowed, agent=bool(principal.agent_token))
    if name == 'read_asset_slice':
        a_id = uuid.UUID(args['asset_id'])
        grant = await require_agent_delegation(db, principal, scope_key='file:read', action='mcp.read_asset_slice', target_type='asset', target_id=a_id)
        allowed = principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant)
        return await tool_read_asset_slice(
            db, user=principal.user, asset_id=a_id,
            chunk_start=int(args.get('chunk_start', 0)),
            chunk_end=int(args.get('chunk_end', 2)),
            line_start=int(args['line_start']) if args.get('line_start') is not None else None,
            line_end=int(args['line_end']) if args.get('line_end') is not None else None,
            allowed_drawer_ids=allowed, agent=bool(principal.agent_token),
        )
    if name == 'wiki_read_and_cite':
        return await get_wiki_page_detail(page_id=uuid.UUID(args['page_id']), principal=principal, db=db)
    if name == 'asset_move':
        return await move_asset(asset_id=uuid.UUID(args['asset_id']), body=AssetMoveRequest(expected_source_drawer_id=uuid.UUID(args['expected_source_drawer_id']), target_drawer_id=uuid.UUID(args['target_drawer_id']), target_collection_id=uuid.UUID(args['target_collection_id']) if args.get('target_collection_id') else None), principal=principal, db=db)
    if name in {'doc_read', 'doc_write_version'}:
        if not principal.agent_token:
            raise HTTPException(403, '文档工具需要已授权的 Agent Token')
        writing = name == 'doc_write_version'
        node, drawer, acc = await version_target(db, principal, uuid.UUID(args['asset_id']), published_only=True, lock=writing)
        read_grant = await require_agent_delegation(db, principal, scope_key='file:read', action='mcp.doc_read', target_type='asset', drawer_id=drawer.id, target_id=node.id)
        office = node.mime_type in ('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        if not office and not node.mime_type.startswith('text/') and node.mime_type not in ('application/json', 'application/xml', 'application/markdown'):
            raise HTTPException(415, '只支持文本、DOCX 和 XLSX')
        if not writing:
            ver = await db.scalar(select(AssetVersion).where(AssetVersion.tenant_id == principal.tenant_id, AssetVersion.asset_id == node.id, AssetVersion.id == node.current_version_id))
            if not ver or ver.size_bytes > 8 * 1024 ** 2:
                raise HTTPException(413, '文档不存在或超过 8 MB')
            raw = await read_object_bytes(ver.minio_object_key)
            await record_audit(db, action='mcp.doc_read', target_type='asset', target_id=node.id, drawer_id=drawer.id, origin_id=node.origin_id, actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id, delegation_grant_id=read_grant.id, detail_json={'version_num': ver.version_num})
            await db.commit()
            return dict(asset_id=str(node.id), drawer_id=str(drawer.id), version_num=ver.version_num, title=node.title, mime_type=node.mime_type, **({'content_base64': base64.b64encode(raw).decode()} if office else {'text_content': raw.decode('utf-8')}))
        if type(args.get('base_version_num')) is not int or args['base_version_num'] != node.current_version_num:
            raise HTTPException(409, '文档版本已改变，请重新读取')
        field = 'content_base64' if office else 'text_content'
        if not isinstance(args.get(field), str) or len({'text_content', 'content_base64'} & args.keys()) != 1:
            raise HTTPException(422, '文档内容与文件类型不匹配')
        new_raw = base64.b64decode(args[field], validate=True) if office else args[field].encode('utf-8')
        if len(new_raw) > 8 * 1024 ** 2:
            raise HTTPException(413, '文档超过 8 MB')
        if office:
            from io import BytesIO
            from zipfile import BadZipFile, ZipFile
            try:
                with ZipFile(BytesIO(new_raw)) as archive:
                    key = 'word/document.xml' if 'wordprocessingml' in node.mime_type else 'xl/workbook.xml'
                    if key not in archive.namelist() or sum(i.file_size for i in archive.infolist()) > 64 * 1024 ** 2:
                        raise HTTPException(422, 'Office 文档格式或解压大小不合规')
            except BadZipFile as exc:
                raise HTTPException(422, '无法打开 Office 文档') from exc
        ver = await append_version(db, principal, node, drawer, acc, new_raw, node.mime_type, str(args.get('commit_message') or '助手更新文档')[:500], action='mcp.doc_write_version')
        return dict(asset_id=str(node.id), version_num=ver.version_num, publish_status=node.publish_status, diff_summary=ver.diff_summary, diff_patch=ver.diff_patch)
    if name == 'asset_trace_origin':
        return await trace_asset_lineage(asset_id=uuid.UUID(args['asset_id']), principal=principal, db=db)
    if name == 'access_request_submit':
        return await create_access_request(drawer_id=uuid.UUID(args['drawer_id']), body=AccessRequestCreate(requested_role=args.get('requested_role', 'viewer_download'), requested_expires_days=args.get('requested_expires_days'), reason=args.get('reason', 'AI Agent 代发起申请')), principal=principal, db=db)
    if name == 'access_request_decide':
        return await decide_access_request(request_id=uuid.UUID(args['request_id']), body=AccessRequestDecision(decision=args['decision'], granted_role=args.get('granted_role'), expires_days=args.get('expires_days'), note=args.get('note', '通过 AI Agent 对话审批')), principal=principal, db=db)
    if name == 'governance_decide_content':
        return await decide_asset_publication(asset_id=uuid.UUID(args['asset_id']), body=ContentDecisionRequest(decision=args['decision'], note=args.get('note', '通过 AI Agent 对话审批')), principal=principal, db=db)
    if name == 'feed_and_audit_summary':
        d_id = uuid.UUID(args['drawer_id']) if args.get('drawer_id') else None
        await require_agent_delegation(db, principal, scope_key='file:read', action='mcp.audit_summary', target_type='audit', drawer_id=d_id)
        return await list_audit_logs(drawer_id=d_id, origin_id=None, action=None, limit=int(args.get('limit', 20)), principal=principal, db=db)
    if get_biz_mcp_tool(name) is not None:
        return await _dispatch_biz_mcp_tool(name, args, principal, db)
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f'未知 MCP 工具: {name}')


async def _approval_drawer(db: AsyncSession, principal: AuthPrincipal, access: StewardAccess, name: str, args: dict) -> uuid.UUID:
    """Lock the actual target before entering a handler that may commit."""
    if args['decision'] not in ('approve', 'reject'):
        raise denied()
    if name == 'access_request_decide':
        target, cond, state, stages = AccessRequest, AccessRequest.id == uuid.UUID(args['request_id']), AccessRequest.status, ('pending', 'stage1_approved')
    else:
        target = AssetNode
        cond = (AssetNode.id == uuid.UUID(args['asset_id'])) & AssetNode.is_deleted.is_(False) & await access.collection_filter(db, AssetNode, 'governance:approve_content')
        state, stages = AssetNode.publish_status, ('pending_stage1', 'pending_stage2')
    row = (await db.execute(select(Drawer, state).join(target, target.drawer_id == Drawer.id).where(cond, target.drawer_id.in_(principal.tool_drawer_ids or ()), Drawer.status == 'active').with_for_update(of=target))).one_or_none()
    if not row:
        raise denied()
    principal.require_approval_stage(row[0], row[1], *stages)
    return row[0].id


async def _mounted_call(db: AsyncSession, principal: AuthPrincipal, name: str, args: dict, metadata: dict):
    resolving, all_tools, is_biz = name == 'steward_resolve_context', get_mcp_tools(), get_biz_mcp_tool(name) is not None
    audit = dict(actor_user_id=principal.user.id, auth_mode=principal.auth_mode, agent_token_id=principal.agent_token.id if principal.agent_token else None, action='steward.resolve_context' if resolving else 'mcp.tool_invoked', target_type='steward_mount', target_id=principal.mount_id, ip_address=principal.ip_address)
    detail = {'tool': name if any(t['name'] == name for t in all_tools) else 'unknown'}
    try:
        if not principal.mount_id:
            raise denied()
        raw = args if resolving else metadata.get('steward')
        if not raw or (resolving and 'steward' in metadata and metadata['steward'] != raw):
            raise denied()
        req = StewardResolveContextIn.model_validate(raw)
        access = await resolve_steward_context(db, principal, req)
        detail.update(binding_id=str(access.binding.id), mode=access.context.mode)
        drawer_id = None
        if not resolving:
            if name not in access.context.allowed_tools:
                raise denied()
            schema = next(t['inputSchema'] for t in all_tools if t['name'] == name)
            props = schema.get('properties') or {}
            extra, missing = sorted(set(args) - props.keys()), sorted(set(schema.get('required', ())) - args.keys())
            if extra or missing:
                parts = ([f'缺少必填参数 {missing}'] if missing else []) + ([f'存在不支持的参数 {extra}'] if extra else [])
                raise HTTPException(422, f"工具 {name} 参数有误（{'；'.join(parts)}）；允许参数: {sorted(props.keys())}，请按 schema 修正后重试")
            principal.tool_drawer_ids = set(access.context.tool_drawer_ids[name])
            if name in ('access_request_decide', 'governance_decide_content'):
                drawer_id = await _approval_drawer(db, principal, access, name, args)
            elif not is_biz and (args.get('drawer_id') is not None or name == 'file_upload_text_or_base64'):
                drawer_id = uuid.UUID(args['drawer_id'])
                if drawer_id not in principal.tool_drawer_ids:
                    raise denied()
        grant_ids = access.grants_for(name, drawer_id)
        if not grant_ids:
            raise denied()
        if resolving:
            result = access.context
        elif name.startswith('schedule_'):
            result = await schedule_tool(db, principal, access, req, name, args)
        elif name == 'drawer_recent_digest':
            result = await drawer_recent_digest(db, access, DrawerRecentDigestIn.model_validate(args))
        elif name == 'pending_approvals_list':
            result = await pending_approvals_list(db, access, PendingApprovalsIn.model_validate(args))
        else:
            result = await _dispatch_mcp_tool(name, args, principal, db)
        if name == 'wiki_read_and_cite':
            drawer_id = uuid.UUID(result['drawer_id'])
            if drawer_id not in principal.tool_drawer_ids:
                raise denied()
        await touch_mount(db, req.target_mount_id)
        detail['grant_ids'] = list(map(str, grant_ids))
        await record_audit(db, **audit, drawer_id=drawer_id, delegation_grant_id=grant_ids[0], detail_json=detail)
        await db.commit()
        return result
    except (HTTPException, ValueError, TypeError, AttributeError) as exc:
        await db.rollback()
        await record_audit(db, **audit, result='denied_delegation', detail_json=detail)
        await db.commit()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(422, f'工具 {name} 参数格式不合法（请检查 UUID、字段类型与必填项后重试）') from exc


@router.post('/mcp')
async def mcp_streamable_http_endpoint(request: Request, principal: AuthPrincipal = Depends(get_mcp_principal), db: AsyncSession = Depends(get_db)):
    """MCP JSON-RPC 2.0 Streamable HTTP endpoint authenticated via Employee Agent Token."""
    try:
        payload = await request.json()
    except ValueError:
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}
    if not isinstance(payload, dict) or not isinstance(payload.get('params', {}), dict):
        return {'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid request'}}
    method, rpc_id, params = payload.get('method'), payload.get('id'), payload.get('params') or {}
    if method == 'notifications/initialized' or rpc_id is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)
    if method == 'initialize':
        return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'protocolVersion': '2025-03-26', 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': {'name': 'enterprise-drawer-wiki-hub', 'version': '0.2.0'}}}
    if method == 'ping':
        return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {}}
    if method == 'tools/list':
        all_tools = get_mcp_tools()
        if principal.mount_id:
            allowed, meta = {'steward_resolve_context'}, params.get('_meta')
            if isinstance(meta, dict) and 'steward' in meta:
                try:
                    allowed.update((await _mounted_call(db, principal, 'steward_resolve_context', meta['steward'], {})).allowed_tools)
                except HTTPException:
                    pass
            tools = [t for t in all_tools if t['name'] in allowed]
        else:
            tools = [t for t in MCP_TOOLS if t['name'] not in MOUNT_ONLY]
            if (biz_tools := all_biz_mcp_tools()):
                tenant = await db.scalar(select(Tenant).where(Tenant.id == principal.tenant_id))
                user_perms = set(await resolve_user_permissions(db, principal.user))
                tools.extend({'name': s.name, 'description': s.description, 'inputSchema': s.input_schema} for m, s in biz_tools if is_module_enabled_for_tenant(tenant, m.id) and (not s.required_permission or principal.user.global_role == 'super_admin' or s.required_permission in user_perms))
        return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'tools': tools}}
    if method == 'tools/call':
        tool_name, arguments, metadata = params.get('name', ''), params.get('arguments', {}), params.get('_meta', {})
        try:
            if not isinstance(tool_name, str) or not isinstance(arguments, dict) or not isinstance(metadata, dict):
                raise HTTPException(422, '无效的工具参数')
            res = await (_mounted_call(db, principal, tool_name, arguments, metadata) if (principal.mount_id or tool_name in MOUNT_ONLY or 'steward' in metadata) else _dispatch_mcp_tool(tool_name, arguments, principal, db))
            return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'content': [{'type': 'text', 'text': json.dumps(jsonable_encoder(res), ensure_ascii=False, indent=2)}], 'isError': False}}
        except HTTPException as exc:
            return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'content': [{'type': 'text', 'text': f'[拒绝/错误 {exc.status_code}] {exc.detail}'}], 'isError': True}}
        except Exception:
            return {'jsonrpc': '2.0', 'id': rpc_id, 'result': {'content': [{'type': 'text', 'text': '工具执行失败，请核对参数或联系管理员'}], 'isError': True}}
    return {'jsonrpc': '2.0', 'id': rpc_id, 'error': {'code': -32601, 'message': f'Method not found: {method}'}}
