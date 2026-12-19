import base64
import json
import mimetypes
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_principal
from app.api.routes.assets import trace_asset_lineage
from app.api.routes.audit import list_audit_logs
from app.api.routes.drawers import (
    create_access_request,
    create_collection,
    create_drawer,
    decide_access_request,
    kick_drawer_member,
    list_drawers,
    upsert_drawer_grant,
)
from app.api.routes.governance import ContentDecisionRequest, decide_asset_publication
from app.api.routes.search import SearchRequest
from app.api.routes.steward_tools import drawer_recent_digest, pending_approvals_list
from app.api.routes.wiki import get_wiki_page_detail
from app.db.session import get_db
from app.models.asset import AssetNode, AssetVersion, Collection, OriginRecord
from app.models.drawer import AccessRequest, Drawer
from app.schemas import (
    AccessRequestCreate,
    AccessRequestDecision,
    CollectionCreate,
    DrawerCreate,
    DrawerGrantUpsert,
)
from app.schemas.steward import DrawerRecentDigestIn, PendingApprovalsIn, StewardResolveContextIn
from app.services.audit_service import record_audit
from app.services.permission_service import (
    AuthPrincipal,
    delegation_drawers,
    require_agent_delegation,
    resolve_asset_access,
    resolve_collection_access,
)
from app.services.pipeline_service import process_asset_ingest
from app.services.quota_service import consume_quota
from app.services.search_service import federated_hybrid_search
from app.services.storage_service import store_asset_blob
from app.services.steward_service import StewardAccess, denied, resolve_steward_context, touch_mount

router = APIRouter(tags=["MCP Server"])

MOUNT_ONLY = {"steward_resolve_context", "drawer_recent_digest", "pending_approvals_list"}

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "steward_resolve_context",
        "description": "按当前挂载、通道和 Web 委托返回会话模式及每个工具可访问的抽屉。",
        "inputSchema": StewardResolveContextIn.model_json_schema(),
    },
    {
        "name": "drawer_recent_digest",
        "description": "查询当前通道获准读取的近期文件版本和已提交 Wiki 修订，可附变更摘要。",
        "inputSchema": DrawerRecentDigestIn.model_json_schema(),
    },
    {
        "name": "pending_approvals_list",
        "description": "在已验证的个人通道汇总当前可处理的加入申请、内容审批和 Wiki 候选。",
        "inputSchema": PendingApprovalsIn.model_json_schema(),
    },
    {
        "name": "drawer_list_accessible",
        "description": "列出当前员工有权访问的个人、协同与公共大抽屉（含空间配额）及可发现申请的抽屉。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "drawer_create_collab",
        "description": "从当前员工个人主配额划拨空间创建一个多人协同抽屉（需 Web 确认授权 drawer:create_collab）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "carve_quota_mb": {"type": "integer", "default": 1024},
                "visibility_mode": {"type": "string", "enum": ["hidden", "discoverable"], "default": "hidden"},
                "join_policy": {"type": "string", "enum": ["invite_only", "approval_required"], "default": "invite_only"},
                "initial_member_ids": {"type": "array", "items": {"type": "string"}},
                "initial_member_role": {"type": "string", "default": "editor"},
            },
            "required": ["name"],
        },
    },
    {
        "name": "drawer_manage_member",
        "description": "邀请成员/部门/群组加入抽屉或踢除已有授权（需 Web 授权 member:manage_owned）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawer_id": {"type": "string"},
                "operation": {"type": "string", "enum": ["invite", "kick"]},
                "subject_type": {"type": "string", "enum": ["user", "department", "group"], "default": "user"},
                "subject_id": {"type": "string"},
                "grant_id": {"type": "string"},
                "role": {"type": "string", "default": "editor"},
                "expires_days": {"type": "integer"},
            },
            "required": ["drawer_id", "operation"],
        },
    },
    {
        "name": "collection_manage",
        "description": "在抽屉内创建自定义子分类（图库、客户资源、工作记录、通用文档）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawer_id": {"type": "string"},
                "name": {"type": "string"},
                "collection_kind": {"type": "string", "enum": ["general", "gallery", "customer", "worklog"], "default": "general"},
            },
            "required": ["drawer_id", "name"],
        },
    },
    {
        "name": "file_upload_text_or_base64",
        "description": "上传文本笔记、工作记录或 Base64 文件/图片到指定抽屉，未指定分类时自动 AI 归类与打标并构建索引。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawer_id": {"type": "string"},
                "collection_id": {"type": "string"},
                "filename": {"type": "string"},
                "text_content": {"type": "string"},
                "base64_content": {"type": "string"},
                "mime_type": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "compile_wiki": {"type": "boolean"},
                "commit_message": {"type": "string", "default": "Agent 自动归档上传"},
            },
            "required": ["drawer_id", "filename"],
        },
    },
    {
        "name": "file_get_download_link",
        "description": "校验下载权限后返回文件访问入口与元数据（viewer_preview 禁下载角色将被拦截）。",
        "inputSchema": {
            "type": "object",
            "properties": {"asset_id": {"type": "string"}},
            "required": ["asset_id"],
        },
    },
    {
        "name": "kb_federated_search",
        "description": "在当前员工权限边界内联邦检索个人+协同+公共大抽屉的 LLM Wiki、正文切片与图库文件。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "drawer_id": {"type": "string"},
                "limit": {"type": "integer", "default": 15},
            },
            "required": ["query"],
        },
    },
    {
        "name": "wiki_read_and_cite",
        "description": "读取指定 LLM Wiki 知识页全文及其关联的最源头引用锚点。",
        "inputSchema": {
            "type": "object",
            "properties": {"page_id": {"type": "string"}},
            "required": ["page_id"],
        },
    },
    {
        "name": "asset_trace_origin",
        "description": "根据任意文件 ID 追寻其最源头上传人、原始抽屉、流转路径与版本 Diff。",
        "inputSchema": {
            "type": "object",
            "properties": {"asset_id": {"type": "string"}},
            "required": ["asset_id"],
        },
    },
    {
        "name": "access_request_submit",
        "description": "代表员工提交加入某个可发现的协同或公共大抽屉的申请。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawer_id": {"type": "string"},
                "requested_role": {"type": "string", "default": "viewer_download"},
                "requested_expires_days": {"type": "integer"},
                "reason": {"type": "string"},
            },
            "required": ["drawer_id", "reason"],
        },
    },
    {
        "name": "access_request_decide",
        "description": "代抽屉主（如 1G 协同空间）或监管（如公共大抽屉）审批他人的抽屉加入申请（需 Web 确认授权）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "request_id": {"type": "string"},
                "decision": {"type": "string", "enum": ["approve", "reject", "retract"]},
                "granted_role": {"type": "string"},
                "expires_days": {"type": "integer"},
                "note": {"type": "string", "default": "通过 AI Agent 对话审批"},
            },
            "required": ["request_id", "decision"],
        },
    },
    {
        "name": "governance_decide_content",
        "description": "代分监管或总监管审批公共大抽屉的待审核文件发布（需 Web 授权 governance:approve_content）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "asset_id": {"type": "string"},
                "decision": {"type": "string", "enum": ["approve", "reject", "retract"]},
                "note": {"type": "string", "default": "通过 AI Agent 对话审批"},
            },
            "required": ["asset_id", "decision"],
        },
    },
    {
        "name": "feed_and_audit_summary",
        "description": "获取近期审计动态与变更摘要（按当前员工权限范围过滤）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "drawer_id": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
        },
    },
]


async def _dispatch_mcp_tool(
    name: str,
    args: dict[str, Any],
    principal: AuthPrincipal,
    db: AsyncSession,
) -> Any:
    if name == "drawer_list_accessible":
        if principal.mount_id:
            # User role, quota and administration capabilities do not describe a bot's rights.
            rows = await db.execute(
                select(Drawer.id, Drawer.name, Drawer.drawer_type).where(
                    Drawer.tenant_id == principal.tenant_id,
                    Drawer.id.in_(principal.tool_drawer_ids or set()),
                    Drawer.status == "active",
                ).order_by(Drawer.created_at)
            )
            return {"accessible": [dict(row) for row in rows.mappings()], "discoverable": []}
        return await list_drawers(principal=principal, db=db)

    if name == "drawer_create_collab":
        body = DrawerCreate(
            name=args["name"],
            description=args.get("description", ""),
            drawer_type="collab",
            carve_quota_mb=int(args.get("carve_quota_mb", 1024)),
            visibility_mode=args.get("visibility_mode", "hidden"),
            join_policy=args.get("join_policy", "invite_only"),
            initial_member_ids=[uuid.UUID(i) for i in args.get("initial_member_ids", [])],
            initial_member_role=args.get("initial_member_role", "editor"),
        )
        return await create_drawer(body=body, principal=principal, db=db)

    if name == "drawer_manage_member":
        d_id = uuid.UUID(args["drawer_id"])
        if args["operation"] == "invite":
            body = DrawerGrantUpsert(
                subject_type=args.get("subject_type", "user"),
                subject_id=uuid.UUID(args["subject_id"]),
                role=args.get("role", "editor"),
                expires_days=args.get("expires_days"),
            )
            return await upsert_drawer_grant(drawer_id=d_id, body=body, principal=principal, db=db)
        g_id = uuid.UUID(args["grant_id"])
        await kick_drawer_member(drawer_id=d_id, grant_id=g_id, principal=principal, db=db)
        return {"status": "kicked", "grant_id": str(g_id)}

    if name == "collection_manage":
        body = CollectionCreate(
            name=args["name"],
            collection_kind=args.get("collection_kind", "general"),
        )
        return await create_collection(drawer_id=uuid.UUID(args["drawer_id"]), body=body, principal=principal, db=db)

    if name == "file_upload_text_or_base64":
        drawer_id = uuid.UUID(args["drawer_id"])
        col_id = uuid.UUID(args["collection_id"]) if args.get("collection_id") else None
        drawer = (
            await db.execute(
                select(Drawer).where(
                    Drawer.tenant_id == principal.tenant_id,
                    Drawer.id == drawer_id,
                    Drawer.status == "active",
                )
            )
        ).scalar_one_or_none()
        if drawer is None:
            raise HTTPException(status_code=404, detail="抽屉不存在")
        if col_id and not await db.scalar(
            select(Collection.id).where(
                Collection.tenant_id == principal.tenant_id,
                Collection.id == col_id,
                Collection.drawer_id == drawer.id,
            )
        ):
            raise denied()
        acc = await resolve_collection_access(db, principal.user, drawer, col_id)
        if not acc.allows("upload"):
            raise HTTPException(status_code=403, detail="无权向目标抽屉或分类上传")
        scope_key = "file:submit_public" if drawer.drawer_type in ("company_public", "department") else "file:upload_personal"
        ag_grant = await require_agent_delegation(
            db, principal, scope_key=scope_key, action="mcp.file_upload", target_type="drawer", drawer_id=drawer_id
        )

        filename = args["filename"]
        if args.get("base64_content"):
            raw_bytes = base64.b64decode(args["base64_content"], validate=True)
        else:
            raw_bytes = (args.get("text_content") or "").encode("utf-8")
        mime_type = args.get("mime_type") or mimetypes.guess_type(filename)[0] or "text/plain"

        await consume_quota(db, quota_pool_id=drawer.quota_pool_id, size_bytes=len(raw_bytes))
        sha256, obj_key, thumb_key = await store_asset_blob(raw_bytes, mime_type)

        origin = OriginRecord(
            origin_uploader_id=principal.user.id,
            origin_drawer_id=drawer.id,
            origin_filename=filename,
            origin_sha256=sha256,
            origin_channel=principal.auth_mode,
            origin_agent_id=principal.agent_token.id if principal.agent_token else None,
        )
        db.add(origin)
        await db.flush()

        pub_status = "pending_stage1" if drawer.publish_policy == "pre_audit" else "published"
        node = AssetNode(
            drawer_id=drawer.id,
            collection_id=col_id,
            origin_id=origin.id,
            derivation_type="original",
            title=filename,
            mime_type=mime_type,
            current_version_num=1,
            tags_json=[str(t) for t in args.get("tags", [])],
            publish_status=pub_status,
            created_by=principal.user.id,
        )
        db.add(node)
        await db.flush()
        ver = AssetVersion(
            asset_id=node.id,
            version_num=1,
            blob_sha256=sha256,
            minio_object_key=obj_key,
            thumbnail_object_key=thumb_key,
            size_bytes=len(raw_bytes),
            editor_user_id=principal.user.id,
            via_agent_id=principal.agent_token.id if principal.agent_token else None,
            commit_message=args.get("commit_message", "Agent 自动归档上传"),
            diff_summary="MCP Agent 初始上传",
        )
        db.add(ver)
        await db.flush()
        node.current_version_id = ver.id

        await record_audit(
            db,
            action="asset.upload",
            target_type="asset",
            actor_user_id=principal.user.id,
            auth_mode=principal.auth_mode,
            agent_token_id=principal.agent_token.id if principal.agent_token else None,
            delegation_grant_id=ag_grant.id if ag_grant else None,
            target_id=node.id,
            drawer_id=drawer.id,
            origin_id=origin.id,
            detail_json={"filename": filename, "size_bytes": len(raw_bytes)},
            ip_address=principal.ip_address,
        )
        await db.commit()
        ingest_res = await process_asset_ingest(
            db,
            asset_id=node.id,
            version_id=ver.id,
            compile_wiki=None if principal.mount_id else args.get("compile_wiki"),
        )
        return {
            "asset_id": str(node.id),
            "origin_id": str(origin.id),
            "publish_status": pub_status,
            "ingest": ingest_res,
        }

    if name == "file_get_download_link":
        asset_id = uuid.UUID(args["asset_id"])
        node = (
            await db.execute(
                select(AssetNode).where(
                    AssetNode.tenant_id == principal.tenant_id,
                    AssetNode.id == asset_id,
                    AssetNode.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if node is None:
            raise HTTPException(status_code=404, detail="文件不存在")
        drawer = (
            await db.execute(
                select(Drawer).where(
                    Drawer.tenant_id == principal.tenant_id,
                    Drawer.id == node.drawer_id,
                )
            )
        ).scalar_one()
        acc = await resolve_asset_access(db, principal.user, drawer, node)
        if not acc.allows("download"):
            raise HTTPException(status_code=403, detail="无权下载该原文件（可能受仅预览权限限制）")
        await require_agent_delegation(
            db, principal, scope_key="file:download_url", action="mcp.download_link", target_type="asset", drawer_id=drawer.id, target_id=node.id
        )
        return {
            "asset_id": str(node.id),
            "title": node.title,
            "api_download_path": f"/api/v1/assets/{node.id}/content?download=true",
            "api_preview_path": f"/api/v1/assets/{node.id}/content?download=false",
        }

    if name == "kb_federated_search":
        body = SearchRequest.model_validate({"limit": 15, **args})
        grant = await require_agent_delegation(
            db, principal, scope_key="kb:search", action="mcp.kb_search", target_type="search", drawer_id=body.drawer_id
        )
        hits, expanded_terms = await federated_hybrid_search(
            db, user=principal.user, query=body.query, drawer_id=body.drawer_id, limit=body.limit,
            allowed_drawer_ids=principal.tool_drawer_ids if principal.mount_id else delegation_drawers(grant),
            published_only=bool(principal.mount_id),
        )
        return {"total": len(hits), "expanded_terms": expanded_terms, "hits": hits}

    if name == "wiki_read_and_cite":
        return await get_wiki_page_detail(page_id=uuid.UUID(args["page_id"]), principal=principal, db=db)

    if name == "asset_trace_origin":
        return await trace_asset_lineage(asset_id=uuid.UUID(args["asset_id"]), principal=principal, db=db)

    if name == "access_request_submit":
        await require_agent_delegation(
            db, principal, scope_key="kb:search", action="mcp.access_request", target_type="drawer",
            drawer_id=uuid.UUID(args["drawer_id"]),
        )
        body = AccessRequestCreate(
            requested_role=args.get("requested_role", "viewer_download"),
            requested_expires_days=args.get("requested_expires_days"),
            reason=args.get("reason", "AI Agent 代发起申请"),
        )
        return await create_access_request(drawer_id=uuid.UUID(args["drawer_id"]), body=body, principal=principal, db=db)

    if name == "access_request_decide":
        body = AccessRequestDecision(
            decision=args["decision"],
            granted_role=args.get("granted_role"),
            expires_days=args.get("expires_days"),
            note=args.get("note", "通过 AI Agent 对话审批"),
        )
        return await decide_access_request(request_id=uuid.UUID(args["request_id"]), body=body, principal=principal, db=db)

    if name == "governance_decide_content":
        body = ContentDecisionRequest(decision=args["decision"], note=args.get("note", "通过 AI Agent 对话审批"))
        return await decide_asset_publication(asset_id=uuid.UUID(args["asset_id"]), body=body, principal=principal, db=db)

    if name == "feed_and_audit_summary":
        await require_agent_delegation(
            db, principal, scope_key="file:read", action="mcp.audit_summary", target_type="audit",
            drawer_id=uuid.UUID(args["drawer_id"]) if args.get("drawer_id") else None,
        )
        d_id = uuid.UUID(args["drawer_id"]) if args.get("drawer_id") else None
        return await list_audit_logs(
            drawer_id=d_id, origin_id=None, action=None, limit=int(args.get("limit", 20)), principal=principal, db=db
        )

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"未知 MCP 工具: {name}")


async def _approval_drawer(
    db: AsyncSession, principal: AuthPrincipal, access: StewardAccess, name: str, args: dict,
) -> uuid.UUID:
    """Lock the actual target before entering a handler that may commit."""
    if args["decision"] not in ("approve", "reject"):
        raise denied()
    if name == "access_request_decide":
        target = AccessRequest
        condition = AccessRequest.id == uuid.UUID(args["request_id"])
        state, stages = AccessRequest.status, ("pending", "stage1_approved")
    else:
        target = AssetNode
        condition = (
            (AssetNode.id == uuid.UUID(args["asset_id"])) & AssetNode.is_deleted.is_(False)
            & await access.collection_filter(db, AssetNode, "governance:approve_content")
        )
        state, stages = AssetNode.publish_status, ("pending_stage1", "pending_stage2")
    stmt = (
        select(Drawer, state)
        .join(target, target.drawer_id == Drawer.id)
        .where(condition, target.drawer_id.in_(principal.tool_drawer_ids or ()), Drawer.status == "active")
        .with_for_update(of=target)
    )
    row = (await db.execute(stmt)).one_or_none()
    if not row:
        raise denied()
    drawer, current = row
    principal.require_approval_stage(drawer, current, *stages)
    return drawer.id


async def _mounted_call(db: AsyncSession, principal: AuthPrincipal, name: str, args: dict, metadata: dict):
    resolving = name == "steward_resolve_context"
    audit = dict(
        actor_user_id=principal.user.id, auth_mode=principal.auth_mode,
        agent_token_id=principal.agent_token.id if principal.agent_token else None,
        action="steward.resolve_context" if resolving else "mcp.tool_invoked",
        target_type="steward_mount", target_id=principal.mount_id, ip_address=principal.ip_address,
    )
    detail = {"tool": name if any(t["name"] == name for t in MCP_TOOLS) else "unknown"}
    try:
        if not principal.mount_id:
            raise denied()
        raw = args if resolving else metadata.get("steward")
        if not raw or (resolving and "steward" in metadata and metadata["steward"] != raw):
            raise denied()
        request = StewardResolveContextIn.model_validate(raw)
        access = await resolve_steward_context(db, principal, request)
        detail.update(binding_id=str(access.binding.id), mode=access.context.mode)
        drawer_id = None
        if not resolving:
            if name not in access.context.allowed_tools:
                raise denied()
            schema = next(t["inputSchema"] for t in MCP_TOOLS if t["name"] == name)
            if set(args) - schema["properties"].keys() or not set(schema.get("required", ())) <= args.keys():
                raise HTTPException(422, "无效的挂载工具参数")
            principal.tool_drawer_ids = set(access.context.tool_drawer_ids[name])
            if name in ("access_request_decide", "governance_decide_content"):
                drawer_id = await _approval_drawer(db, principal, access, name, args)
            elif args.get("drawer_id") is not None or name == "file_upload_text_or_base64":
                drawer_id = uuid.UUID(args["drawer_id"])
                if drawer_id not in principal.tool_drawer_ids:
                    raise denied()
        # Upload and approval handlers commit their own transactions.
        grant_ids = access.grants_for(name, drawer_id)
        if not grant_ids:
            raise denied()
        if resolving:
            result = access.context
        elif name == "drawer_recent_digest":
            result = await drawer_recent_digest(db, access, DrawerRecentDigestIn.model_validate(args))
        elif name == "pending_approvals_list":
            result = await pending_approvals_list(db, access, PendingApprovalsIn.model_validate(args))
        else:
            result = await _dispatch_mcp_tool(name, args, principal, db)
        if name == "wiki_read_and_cite":
            drawer_id = uuid.UUID(result["drawer_id"])
            if drawer_id not in principal.tool_drawer_ids:
                raise denied()
        await touch_mount(db, request.target_mount_id)
        detail["grant_ids"] = list(map(str, grant_ids))
        await record_audit(db, **audit, drawer_id=drawer_id, delegation_grant_id=grant_ids[0], detail_json=detail)
        await db.commit()
        return result
    except (HTTPException, ValueError, TypeError, AttributeError) as exc:
        # Do not commit partial business writes when persisting a denial.
        await db.rollback()
        await record_audit(db, **audit, result="denied_delegation", detail_json=detail)
        await db.commit()
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(422, "无效的挂载上下文或工具参数") from exc


@router.post("/mcp")
async def mcp_streamable_http_endpoint(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: AsyncSession = Depends(get_db),
):
    """MCP JSON-RPC 2.0 Streamable HTTP endpoint authenticated via Employee Agent Token."""
    try:
        payload = await request.json()
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    if not isinstance(payload, dict) or not isinstance(payload.get("params", {}), dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    method = payload.get("method")
    rpc_id = payload.get("id")
    params = payload.get("params") or {}

    if method == "notifications/initialized" or rpc_id is None:
        return Response(status_code=status.HTTP_202_ACCEPTED)

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "enterprise-drawer-wiki-hub", "version": "0.2.0"},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

    if method == "tools/list":
        if principal.mount_id:
            allowed = {"steward_resolve_context"}
            metadata = params.get("_meta")
            if isinstance(metadata, dict) and "steward" in metadata:
                try:
                    context = await _mounted_call(db, principal, "steward_resolve_context", metadata["steward"], {})
                    allowed.update(context.allowed_tools)
                except HTTPException:
                    pass
            tools = [t for t in MCP_TOOLS if t["name"] in allowed]
        else:
            tools = [t for t in MCP_TOOLS if t["name"] not in MOUNT_ONLY]
        return {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": tools}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        arguments = params.get("arguments", {})
        metadata = params.get("_meta", {})
        try:
            if not isinstance(tool_name, str) or not isinstance(arguments, dict) or not isinstance(metadata, dict):
                raise HTTPException(422, "无效的工具参数")
            if principal.mount_id or tool_name in MOUNT_ONLY or "steward" in metadata:
                res = await _mounted_call(db, principal, tool_name, arguments, metadata)
            else:
                res = await _dispatch_mcp_tool(tool_name, arguments, principal, db)
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(jsonable_encoder(res), ensure_ascii=False, indent=2)}],
                    "isError": False,
                },
            }
        except HTTPException as exc:
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": f"[拒绝/错误 {exc.status_code}] {exc.detail}"}],
                    "isError": True,
                },
            }
        except Exception:
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "content": [{"type": "text", "text": "工具执行失败，请核对参数或联系管理员"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": rpc_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }
