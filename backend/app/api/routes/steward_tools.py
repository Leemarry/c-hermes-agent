"""MCP steward tools executed with a per-call StewardAccess resolved by steward_service."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AccessRequest,
    AssetNode,
    AssetVersion,
    Drawer,
    User,
    WikiPage,
    WikiRevision,
)
from app.schemas.steward import (
    DigestItem,
    DrawerRecentDigestIn,
    DrawerRecentDigestOut,
    PendingApproval,
    PendingApprovalsIn,
    PendingApprovalsOut,
)
from app.services.steward_service import StewardAccess

DIGEST_MAX_ITEMS = 50
PENDING_MAX_ITEMS = 200
SUMMARY_MAX_CHARS = 500


def _clip(value: Any, limit: int = SUMMARY_MAX_CHARS) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:limit]


def _asset_summaries(node: AssetNode) -> tuple[str | None, str | None]:
    meta = node.extracted_metadata_json or {}
    return _clip(meta.get("vision_description")), _clip(meta.get("ocr_text"))


def _stage_condition(drawer_model, status_column, user: User, first: str, second: str):
    """Mirror require_approval_stage in SQL so filtering happens before LIMIT."""
    if user.global_role == "sub_admin":
        return status_column == first
    if user.global_role == "super_admin":
        return or_(
            and_(drawer_model.governance_mode == "two_tier", status_column == second),
            and_(drawer_model.governance_mode != "two_tier", status_column == first),
        )
    return and_(drawer_model.governance_mode != "two_tier", status_column == first)


def _sort_key(item: DigestItem | PendingApproval) -> tuple[datetime, str]:
    return item.occurred_at if isinstance(item, DigestItem) else item.created_at, str(item.target_id)


async def drawer_recent_digest(
    db: AsyncSession, access: StewardAccess, body: DrawerRecentDigestIn
) -> DrawerRecentDigestOut:
    """Recent published assets, committed wiki revisions and multimodal summaries for allowed drawers."""
    allowed = access.drawer_ids_for("file:read")
    if body.drawer_id is not None:
        allowed = allowed & {body.drawer_id}
    if not allowed:
        return DrawerRecentDigestOut(items=[])

    since = datetime.now(timezone.utc) - timedelta(hours=body.since_hours)
    items: list[DigestItem] = []

    asset_clause = await access.collection_filter(db, AssetNode, "file:read")
    asset_rows = (
        await db.execute(
            select(AssetVersion, AssetNode)
            .join(AssetNode, AssetNode.id == AssetVersion.asset_id)
            .where(
                AssetVersion.created_at >= since,
                AssetNode.drawer_id.in_(allowed),
                asset_clause,
            )
            .order_by(AssetVersion.created_at.desc())
            .limit(DIGEST_MAX_ITEMS)
        )
    ).all()
    for version, node in asset_rows:
        vision_summary, ocr_summary = _asset_summaries(node)
        items.append(
            DigestItem(
                drawer_id=node.drawer_id,
                kind="asset_created" if version.version_num == 1 else "asset_version",
                target_id=node.id,
                title=node.title,
                version=version.version_num,
                occurred_at=version.created_at,
                diff_summary=_clip(version.diff_summary) if body.include_diff else None,
                vision_summary=vision_summary,
                ocr_summary=ocr_summary,
                web_url=f"/?drawer_id={node.drawer_id}&asset_id={node.id}",
            )
        )

    wiki_clause = await access.collection_filter(db, WikiPage, "file:read")
    wiki_rows = (
        await db.execute(
            select(WikiRevision, WikiPage)
            .join(WikiPage, WikiPage.id == WikiRevision.wiki_page_id)
            .where(
                WikiRevision.status == "committed",
                WikiRevision.created_at >= since,
                WikiPage.drawer_id.in_(allowed),
                wiki_clause,
            )
            .order_by(WikiRevision.created_at.desc())
            .limit(DIGEST_MAX_ITEMS)
        )
    ).all()
    for revision, page in wiki_rows:
        summary = None
        if body.include_diff:
            summary = _clip(revision.change_summary) or _clip(revision.diff_patch)
        items.append(
            DigestItem(
                drawer_id=page.drawer_id,
                kind="wiki_revision",
                target_id=revision.id,
                title=page.title,
                version=revision.revision_num,
                occurred_at=revision.created_at,
                diff_summary=summary,
                vision_summary=None,
                ocr_summary=None,
                web_url=f"/?drawer_id={page.drawer_id}&tab=wiki&wiki_page_id={page.id}",
            )
        )

    items.sort(key=_sort_key, reverse=True)
    return DrawerRecentDigestOut(items=items[:DIGEST_MAX_ITEMS])


async def pending_approvals_list(
    db: AsyncSession, access: StewardAccess, body: PendingApprovalsIn
) -> PendingApprovalsOut:
    """Pending access requests, content reviews and wiki candidates within the caller's scopes."""
    owned_access_ids = access.drawer_ids_for("access:approve_owned")
    gov_access_ids = access.drawer_ids_for("governance:approve_access")
    gov_content_ids = access.drawer_ids_for("governance:approve_content")
    if body.drawer_id is not None:
        owned_access_ids = owned_access_ids & {body.drawer_id}
        gov_access_ids = gov_access_ids & {body.drawer_id}
        gov_content_ids = gov_content_ids & {body.drawer_id}

    user = access.user
    items: list[PendingApproval] = []

    access_drawer_ids = owned_access_ids | gov_access_ids
    if access_drawer_ids:
        rows = (
            await db.execute(
                select(AccessRequest, Drawer, User)
                .join(Drawer, Drawer.id == AccessRequest.drawer_id)
                .join(User, User.id == AccessRequest.applicant_user_id)
                .where(
                    AccessRequest.drawer_id.in_(access_drawer_ids),
                    AccessRequest.status.in_(("pending", "stage1_approved")),
                    Drawer.status == "active",
                    _stage_condition(
                        Drawer, AccessRequest.status, user, "pending", "stage1_approved"
                    ),
                )
                .order_by(AccessRequest.created_at.desc())
                .limit(PENDING_MAX_ITEMS)
            )
        ).all()
        for request, drawer, applicant in rows:
            items.append(
                PendingApproval(
                    drawer_id=drawer.id,
                    kind="access",
                    target_id=request.id,
                    title=f"{applicant.display_name} 申请加入抽屉【{drawer.name}】",
                    status=request.status,
                    created_at=request.created_at,
                )
            )

    if gov_content_ids:
        asset_clause = await access.collection_filter(db, AssetNode, "governance:approve_content")
        asset_rows = (
            await db.scalars(
                select(AssetNode)
                .join(Drawer, Drawer.id == AssetNode.drawer_id)
                .where(
                    AssetNode.drawer_id.in_(gov_content_ids),
                    AssetNode.is_deleted.is_(False),
                    AssetNode.publish_status.in_(("pending_stage1", "pending_stage2")),
                    Drawer.status == "active",
                    _stage_condition(
                        Drawer,
                        AssetNode.publish_status,
                        user,
                        "pending_stage1",
                        "pending_stage2",
                    ),
                    asset_clause,
                )
                .order_by(AssetNode.created_at.desc())
                .limit(PENDING_MAX_ITEMS)
            )
        ).all()
        for asset in asset_rows:
            items.append(
                PendingApproval(
                    drawer_id=asset.drawer_id,
                    kind="content",
                    target_id=asset.id,
                    title=asset.title,
                    status=asset.publish_status,
                    created_at=asset.created_at,
                )
            )

        wiki_clause = await access.collection_filter(db, WikiPage, "governance:approve_content")
        wiki_rows = (
            await db.execute(
                select(WikiRevision, WikiPage)
                .join(WikiPage, WikiPage.id == WikiRevision.wiki_page_id)
                .join(Drawer, Drawer.id == WikiPage.drawer_id)
                .where(
                    WikiRevision.status == "candidate_pending",
                    WikiPage.drawer_id.in_(gov_content_ids),
                    Drawer.status == "active",
                    wiki_clause,
                )
                .order_by(WikiRevision.created_at.desc())
                .limit(PENDING_MAX_ITEMS)
            )
        ).all()
        for revision, page in wiki_rows:
            items.append(
                PendingApproval(
                    drawer_id=page.drawer_id,
                    kind="wiki",
                    target_id=revision.id,
                    title=page.title,
                    status="candidate_pending",
                    created_at=revision.created_at,
                )
            )

    items.sort(key=_sort_key, reverse=True)
    return PendingApprovalsOut(items=items[:PENDING_MAX_ITEMS])
