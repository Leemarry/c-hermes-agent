"""Backend-B acceptance tests for drawer_recent_digest and pending_approvals_list."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.api.routes.steward_tools import (
    PENDING_MAX_ITEMS,
    drawer_recent_digest,
    pending_approvals_list,
)
from app.models import (
    AccessRequest,
    AgentAssignment,
    AgentPersona,
    AgentToken,
    AssetNode,
    AssetVersion,
    ChannelBinding,
    Collection,
    CollectionGrant,
    Drawer,
    ExternalIdentityLink,
    OriginRecord,
    StewardMount,
    User,
    WikiPage,
    WikiRevision,
)
from app.schemas.steward import (
    DrawerRecentDigestIn,
    DrawerRecentDigestOut,
    PendingApprovalsIn,
    PendingApprovalsOut,
    StewardResolveContextIn,
)
from app.services.permission_service import AuthPrincipal
from app.services.steward_service import resolve_steward_context
from test_phase1_invariants import auth_headers, login_user


async def _user_id(db_session_factory, username):
    async with db_session_factory() as db:
        return await db.scalar(select(User.id).where(User.username == username))


async def _drawer_map(db_session_factory):
    async with db_session_factory() as db:
        return (await db.scalars(select(Drawer))).all()


async def _collections(db_session_factory, drawer_id):
    async with db_session_factory() as db:
        return (
            await db.scalars(
                select(Collection)
                .where(Collection.drawer_id == drawer_id)
                .order_by(Collection.sort_order, Collection.name)
            )
        ).all()


async def _setup_access(
    client,
    db_session_factory,
    *,
    username,
    password,
    mount_scope,
    bound_drawer_ids,
    scopes,
):
    web, user = await login_user(client, username, password)
    uid = UUID(user["id"])
    token_resp = await client.post(
        "/api/v1/agents/tokens",
        headers=auth_headers(web),
        json={"name": f"{mount_scope}-{uuid4().hex[:6]}", "agent_type": "hermes", "expires_days": 30},
    )
    assert token_resp.status_code == 201, token_resp.text
    token = token_resp.json()
    token_id = UUID(token["id"])
    group = mount_scope == "org_group"
    platform = "feishu_group" if group else "feishu_dm"
    chat_id = f"chat-{uuid4().hex}"
    sender = f"sender-{uuid4().hex}"
    async with db_session_factory() as db:
        persona = AgentPersona(
            name=f"角色-{username}-{uuid4().hex[:4]}",
            owner_scope="org_shared" if group else "user_personal",
            owner_user_id=None if group else uid,
        )
        db.add(persona)
        await db.flush()
        mount = StewardMount(
            name=f"挂载-{username}",
            mount_scope=mount_scope,
            runtime_type="hermes",
            persona_id=persona.id,
            service_agent_token_id=token_id,
            allowed_scopes_json=list(scopes),
            status="active",
        )
        db.add(mount)
        await db.flush()
        db.add(
            AgentAssignment(
                mount_id=mount.id,
                user_id=uid,
                role="owner",
                assigned_by=uid,
            )
        )
        link = None
        if not group:
            link = ExternalIdentityLink(
                user_id=uid,
                platform=platform,
                external_user_id=sender,
                verified_at=datetime.now(timezone.utc),
            )
            db.add(link)
            await db.flush()
        binding = ChannelBinding(
            platform=platform,
            external_chat_id=chat_id,
            external_identity_link_id=link.id if link else None,
            display_name="测试通道",
            owner_mode="external_steward",
            bound_drawer_ids_json=[str(x) for x in bound_drawer_ids],
            primary_broadcaster_mount_id=mount.id,
            responder_mount_ids_json=[str(mount.id)],
            max_agent_hops=2,
            enabled=True,
        )
        db.add(binding)
        await db.commit()
    deleg = await client.put(
        f"/api/v1/agents/tokens/{token_id}/delegations",
        headers=auth_headers(web),
        json={
            "confirmed_in_web": True,
            "grants": [{"scope_key": s, "is_enabled": True} for s in scopes],
        },
    )
    assert deleg.status_code == 200, deleg.text
    return SimpleNamespace(
        web=web,
        uid=uid,
        token=token["raw_token"],
        token_id=token_id,
        mount_id=mount.id,
        persona_id=persona.id,
        binding_id=binding.id,
        ctx={
            "platform": platform,
            "external_chat_id": chat_id,
            "sender_external_id": sender,
            "target_mount_id": str(mount.id),
        },
    )


async def _load_access(db, setup):
    principal = AuthPrincipal(
        user=await db.get(User, setup.uid),
        auth_mode="agent_mcp",
        agent_token=await db.get(AgentToken, setup.token_id),
        mount_id=setup.mount_id,
    )
    return await resolve_steward_context(db, principal, StewardResolveContextIn(**setup.ctx))


async def _add_asset(
    db,
    *,
    drawer_id,
    collection_id,
    user_id,
    title,
    occurred_at,
    version_num=1,
    publish_status="published",
    diff_summary="",
    metadata=None,
    is_deleted=False,
):
    origin = OriginRecord(
        origin_uploader_id=user_id,
        origin_drawer_id=drawer_id,
        origin_filename=title,
        origin_sha256=uuid4().hex + uuid4().hex,
    )
    db.add(origin)
    await db.flush()
    node = AssetNode(
        drawer_id=drawer_id,
        collection_id=collection_id,
        origin_id=origin.id,
        title=title,
        mime_type="text/plain",
        current_version_num=version_num,
        publish_status=publish_status,
        created_by=user_id,
        is_deleted=is_deleted,
        extracted_metadata_json=metadata or {},
        created_at=occurred_at,
        updated_at=occurred_at,
    )
    db.add(node)
    await db.flush()
    version = AssetVersion(
        asset_id=node.id,
        version_num=version_num,
        blob_sha256=origin.origin_sha256,
        minio_object_key=f"blobs/{origin.id}",
        size_bytes=16,
        editor_user_id=user_id,
        commit_message="test",
        diff_summary=diff_summary,
        created_at=occurred_at,
    )
    db.add(version)
    await db.flush()
    node.current_version_id = version.id
    return node


async def _add_version(db, node, *, version_num, occurred_at, diff_summary=""):
    version = AssetVersion(
        asset_id=node.id,
        version_num=version_num,
        blob_sha256=uuid4().hex + uuid4().hex,
        minio_object_key=f"blobs/{uuid4().hex}",
        size_bytes=16,
        editor_user_id=node.created_by,
        commit_message="update",
        diff_summary=diff_summary,
        created_at=occurred_at,
    )
    db.add(version)
    await db.flush()
    node.current_version_num = version_num
    node.current_version_id = version.id
    node.updated_at = occurred_at
    return version


async def _add_wiki_page(db, *, drawer_id, collection_id, slug, title, page_type="entity", content_md="body"):
    page = WikiPage(
        drawer_id=drawer_id,
        collection_id=collection_id,
        slug=slug,
        title=title,
        page_type=page_type,
        content_md=content_md,
    )
    db.add(page)
    await db.flush()
    return page


async def _add_revision(
    db,
    page,
    *,
    revision_num,
    occurred_at,
    user_id,
    status="committed",
    change_summary="",
    diff_patch="",
):
    revision = WikiRevision(
        wiki_page_id=page.id,
        revision_num=revision_num,
        author_user_id=user_id,
        content_md="updated",
        change_summary=change_summary,
        diff_patch=diff_patch,
        status=status,
        created_at=occurred_at,
    )
    db.add(revision)
    await db.flush()
    return revision


@pytest.fixture
async def tool_fixtures(client, db_session_factory):
    admin_uid = await _user_id(db_session_factory, "admin")
    sub_uid = await _user_id(db_session_factory, "subadmin")
    zhang_uid = await _user_id(db_session_factory, "zhangsan")

    async def create_access(*, username, password, mount_scope, drawers, scopes):
        return await _setup_access(
            client,
            db_session_factory,
            username=username,
            password=password,
            mount_scope=mount_scope,
            bound_drawer_ids=drawers,
            scopes=scopes,
        )

    return SimpleNamespace(
        admin_uid=admin_uid,
        sub_uid=sub_uid,
        zhang_uid=zhang_uid,
        create_access=create_access,
    )


def _drawers_by_role(drawers, *owners):
    public = next(d for d in drawers if d.visibility_mode == "org_open")
    vip = next(d for d in drawers if d.visibility_mode == "discoverable")
    personal = next(
        d for d in drawers if d.drawer_type == "personal" and d.owner_user_id in owners
    )
    return public, vip, personal


async def test_drawer_recent_digest_filters_published_window_and_group_scope(
    client, db_session_factory, tool_fixtures
):
    f = tool_fixtures
    drawers = await _drawer_map(db_session_factory)
    public, _vip, admin_personal = _drawers_by_role(drawers, f.admin_uid)
    setup = await f.create_access(
        username="admin",
        password="Admin@123456",
        mount_scope="org_group",
        drawers=[public.id, admin_personal.id],
        scopes=["kb:search", "file:read"],
    )
    cols = await _collections(db_session_factory, public.id)
    col = cols[0]
    personal_cols = await _collections(db_session_factory, admin_personal.id)

    now = datetime.now(timezone.utc)
    recent = now - timedelta(hours=2)
    newer = now - timedelta(minutes=30)
    old = now - timedelta(hours=48)

    async with db_session_factory() as db:
        fresh = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=col.id,
            user_id=f.admin_uid,
            title="新海报.png",
            occurred_at=recent,
            diff_summary="初始上传版本",
            metadata={"vision_description": "一张蓝色科技海报", "ocr_text": "限时活动"},
        )
        updated = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=col.id,
            user_id=f.admin_uid,
            title="方案.txt",
            occurred_at=recent,
            diff_summary="初始上传版本",
        )
        v2 = await _add_version(
            db, updated, version_num=2, occurred_at=newer, diff_summary="文本变更：+2 行 / -1 行"
        )
        hidden = [
            await _add_asset(
                db,
                drawer_id=public.id,
                collection_id=col.id,
                user_id=f.admin_uid,
                title="过期文件.txt",
                occurred_at=old,
                diff_summary="旧内容",
            ),
            await _add_asset(
                db,
                drawer_id=public.id,
                collection_id=col.id,
                user_id=f.admin_uid,
                title="待审文件.txt",
                occurred_at=recent,
                publish_status="pending_stage1",
            ),
            await _add_asset(
                db,
                drawer_id=public.id,
                collection_id=col.id,
                user_id=f.admin_uid,
                title="已删文件.txt",
                occurred_at=recent,
                is_deleted=True,
            ),
            await _add_asset(
                db,
                drawer_id=admin_personal.id,
                collection_id=personal_cols[0].id,
                user_id=f.admin_uid,
                title="个人私密.txt",
                occurred_at=recent,
            ),
        ]
        page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=col.id,
            slug="entity-page",
            title="方案知识页",
        )
        committed = await _add_revision(
            db,
            page,
            revision_num=1,
            occurred_at=recent,
            user_id=f.admin_uid,
            change_summary="增量编译《方案.txt》v2",
        )
        candidate = await _add_revision(
            db,
            page,
            revision_num=2,
            occurred_at=recent,
            user_id=f.admin_uid,
            status="candidate_pending",
            change_summary="候选修订",
        )
        old_rev = await _add_revision(
            db,
            page,
            revision_num=0,
            occurred_at=old,
            user_id=f.admin_uid,
            change_summary="过期修订",
        )
        index_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=None,
            slug="index",
            title="目录",
            page_type="index",
        )
        index_rev = await _add_revision(
            db, index_page, revision_num=1, occurred_at=recent, user_id=f.admin_uid
        )
        await db.commit()

        access = await _load_access(db, setup)
        out = await drawer_recent_digest(
            db, access, DrawerRecentDigestIn(since_hours=24, include_diff=True)
        )
        DrawerRecentDigestOut.model_validate(out.model_dump(mode="json"))
        by_key = {(item.kind, item.target_id, item.version): item for item in out.items}
        assert set(by_key) == {
            ("asset_created", fresh.id, 1),
            ("asset_created", updated.id, 1),
            ("asset_version", updated.id, 2),
            ("wiki_revision", committed.id, 1),
        }
        created_item = by_key[("asset_created", fresh.id, 1)]
        assert created_item.title == "新海报.png"
        assert created_item.diff_summary == "初始上传版本"
        assert created_item.vision_summary == "一张蓝色科技海报"
        assert created_item.ocr_summary == "限时活动"
        assert created_item.web_url == f"/?drawer_id={public.id}&asset_id={fresh.id}"
        version_item = by_key[("asset_version", updated.id, 2)]
        assert version_item.diff_summary == "文本变更：+2 行 / -1 行"
        wiki_item = by_key[("wiki_revision", committed.id, 1)]
        assert wiki_item.drawer_id == public.id
        assert wiki_item.title == "方案知识页"
        assert wiki_item.diff_summary == "增量编译《方案.txt》v2"
        assert wiki_item.web_url == f"/?drawer_id={public.id}&tab=wiki&wiki_page_id={page.id}"
        excluded_ids = {hidden[0].id, hidden[1].id, hidden[2].id, hidden[3].id, candidate.id, old_rev.id, index_rev.id}
        assert all(item.target_id not in excluded_ids for item in out.items)
        timestamps = [item.occurred_at for item in out.items]
        assert timestamps == sorted(timestamps, reverse=True)
        assert version_item.occurred_at == newer

        # include_diff=False strips diff summaries but keeps multimodal summaries.
        plain = await drawer_recent_digest(
            db, access, DrawerRecentDigestIn(since_hours=24, include_diff=False)
        )
        assert len(plain.items) == 4
        assert all(item.diff_summary is None for item in plain.items)
        plain_fresh = next(item for item in plain.items if item.target_id == fresh.id)
        assert plain_fresh.vision_summary == "一张蓝色科技海报"

        # drawer_id can only narrow the resolved scope; out-of-scope drawers return empty items.
        narrowed = await drawer_recent_digest(
            db, access, DrawerRecentDigestIn(drawer_id=public.id, since_hours=24, include_diff=True)
        )
        assert len(narrowed.items) == 4
        for excluded in (admin_personal.id, uuid4()):
            empty = await drawer_recent_digest(
                db, access, DrawerRecentDigestIn(drawer_id=excluded, since_hours=24, include_diff=True)
            )
            assert empty.model_dump(mode="json") == {"items": []}
        assert v2.version_num == 2


async def test_drawer_recent_digest_enforces_collection_acl_for_regulator(
    client, db_session_factory, tool_fixtures
):
    f = tool_fixtures
    drawers = await _drawer_map(db_session_factory)
    public, vip, _personal = _drawers_by_role(drawers, f.admin_uid)
    setup = await f.create_access(
        username="subadmin",
        password="SubAdmin@123",
        mount_scope="user_personal_byo",
        drawers=[public.id, vip.id],
        scopes=["kb:search", "file:read"],
    )
    cols = await _collections(db_session_factory, public.id)
    allowed_col, denied_col = cols[0], cols[1]
    vip_col = (await _collections(db_session_factory, vip.id))[0]
    now = datetime.now(timezone.utc) - timedelta(hours=1)

    async with db_session_factory() as db:
        db.add(
            CollectionGrant(
                collection_id=denied_col.id,
                subject_type="user",
                subject_id=f.sub_uid,
                effect="deny",
            )
        )
        visible_asset = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=allowed_col.id,
            user_id=f.admin_uid,
            title="可见资料.txt",
            occurred_at=now,
        )
        denied_asset = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=denied_col.id,
            user_id=f.admin_uid,
            title="拒绝分类资料.txt",
            occurred_at=now,
        )
        vip_asset = await _add_asset(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            user_id=f.admin_uid,
            title="大抽屉资料.txt",
            occurred_at=now,
        )
        visible_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=allowed_col.id,
            slug="allowed-page",
            title="可见知识页",
        )
        visible_rev = await _add_revision(
            db, visible_page, revision_num=1, occurred_at=now, user_id=f.admin_uid
        )
        denied_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=denied_col.id,
            slug="denied-page",
            title="拒绝父分类知识页",
        )
        denied_rev = await _add_revision(
            db, denied_page, revision_num=1, occurred_at=now, user_id=f.admin_uid
        )
        await db.commit()

        access = await _load_access(db, setup)
        assert access.context.mode == "dm_mode"
        out = await drawer_recent_digest(
            db, access, DrawerRecentDigestIn(since_hours=24, include_diff=True)
        )
        targets = {(item.kind, item.target_id) for item in out.items}
        assert targets == {
            ("asset_created", visible_asset.id),
            ("asset_created", vip_asset.id),
            ("wiki_revision", visible_rev.id),
        }
        assert denied_asset.id not in {item.target_id for item in out.items}
        assert denied_rev.id not in {item.target_id for item in out.items}


async def test_pending_approvals_admin_two_tier_stage_filtering(
    client, db_session_factory, tool_fixtures
):
    f = tool_fixtures
    admin_web, _ = await login_user(client, "admin", "Admin@123456")
    drawers = await _drawer_map(db_session_factory)
    public, vip, admin_personal = _drawers_by_role(drawers, f.admin_uid)
    collab_resp = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(admin_web),
        json={"name": "总监管协同空间", "drawer_type": "collab", "carve_quota_mb": 10},
    )
    assert collab_resp.status_code == 201, collab_resp.text
    collab_id = UUID(collab_resp.json()["id"])
    setup = await f.create_access(
        username="admin",
        password="Admin@123456",
        mount_scope="user_personal_byo",
        drawers=[public.id, vip.id, collab_id],
        scopes=[
            "kb:search",
            "file:read",
            "access:approve_owned",
            "governance:approve_access",
            "governance:approve_content",
        ],
    )
    pub_col = (await _collections(db_session_factory, public.id))[0]
    vip_col = (await _collections(db_session_factory, vip.id))[0]
    collab_col = (await _collections(db_session_factory, collab_id))[0]
    now = datetime.now(timezone.utc)

    async with db_session_factory() as db:
        req_collab = AccessRequest(
            drawer_id=collab_id,
            applicant_user_id=f.zhang_uid,
            status="pending",
            created_at=now - timedelta(minutes=5),
        )
        req_public = AccessRequest(
            drawer_id=public.id,
            applicant_user_id=f.zhang_uid,
            status="pending",
            created_at=now - timedelta(minutes=4),
        )
        req_vip_pending = AccessRequest(
            drawer_id=vip.id,
            applicant_user_id=f.zhang_uid,
            status="pending",
            created_at=now - timedelta(minutes=3),
        )
        req_vip_stage1 = AccessRequest(
            drawer_id=vip.id,
            applicant_user_id=f.zhang_uid,
            status="stage1_approved",
            created_at=now - timedelta(minutes=2),
        )
        req_rejected = AccessRequest(
            drawer_id=vip.id,
            applicant_user_id=f.zhang_uid,
            status="rejected",
            created_at=now - timedelta(minutes=1),
        )
        db.add_all([req_collab, req_public, req_vip_pending, req_vip_stage1, req_rejected])
        await db.flush()

        content_public = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            user_id=f.zhang_uid,
            title="公共待审.txt",
            occurred_at=now,
            publish_status="pending_stage1",
        )
        content_vip_stage2 = await _add_asset(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            user_id=f.zhang_uid,
            title="核心终审.txt",
            occurred_at=now,
            publish_status="pending_stage2",
        )
        content_vip_stage1 = await _add_asset(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            user_id=f.zhang_uid,
            title="核心初审.txt",
            occurred_at=now,
            publish_status="pending_stage1",
        )
        content_published = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            user_id=f.zhang_uid,
            title="已发布.txt",
            occurred_at=now,
            publish_status="published",
        )
        content_rejected = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            user_id=f.zhang_uid,
            title="已拒绝.txt",
            occurred_at=now,
            publish_status="rejected",
        )
        content_deleted = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            user_id=f.zhang_uid,
            title="已删除.txt",
            occurred_at=now,
            publish_status="pending_stage1",
            is_deleted=True,
        )
        public_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            slug="cand-public",
            title="公共候选知识页",
        )
        wiki_candidate = await _add_revision(
            db,
            public_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        wiki_committed = await _add_revision(
            db,
            public_page,
            revision_num=2,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="committed",
        )
        collab_page = await _add_wiki_page(
            db,
            drawer_id=collab_id,
            collection_id=collab_col.id,
            slug="cand-collab",
            title="协同候选知识页",
        )
        wiki_collab = await _add_revision(
            db,
            collab_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        await db.commit()

        access = await _load_access(db, setup)
        out = await pending_approvals_list(db, access, PendingApprovalsIn())
        PendingApprovalsOut.model_validate(out.model_dump(mode="json"))
        keys = {(item.kind, item.target_id) for item in out.items}
        assert keys == {
            ("access", req_collab.id),
            ("access", req_public.id),
            ("access", req_vip_stage1.id),
            ("content", content_public.id),
            ("content", content_vip_stage2.id),
            ("wiki", wiki_candidate.id),
        }
        access_item = next(item for item in out.items if item.target_id == req_public.id)
        assert "张三" in access_item.title and public.name in access_item.title
        assert access_item.status == "pending"
        assert next(item for item in out.items if item.target_id == req_vip_stage1.id).status == "stage1_approved"
        assert next(item for item in out.items if item.target_id == content_vip_stage2.id).status == "pending_stage2"
        assert next(item for item in out.items if item.target_id == wiki_candidate.id).status == "candidate_pending"
        excluded = {
            req_vip_pending.id,
            req_rejected.id,
            content_vip_stage1.id,
            content_published.id,
            content_rejected.id,
            content_deleted.id,
            wiki_committed.id,
            wiki_collab.id,
        }
        assert all(item.target_id not in excluded for item in out.items)
        timestamps = [item.created_at for item in out.items]
        assert timestamps == sorted(timestamps, reverse=True)

        vip_only = await pending_approvals_list(
            db, access, PendingApprovalsIn(drawer_id=vip.id)
        )
        assert {(item.kind, item.target_id) for item in vip_only.items} == {
            ("access", req_vip_stage1.id),
            ("content", content_vip_stage2.id),
        }
        for excluded_drawer in (admin_personal.id, uuid4()):
            empty = await pending_approvals_list(
                db, access, PendingApprovalsIn(drawer_id=excluded_drawer)
            )
            assert empty.model_dump(mode="json") == {"items": []}


async def test_pending_approvals_subadmin_stage_and_collection_deny(
    client, db_session_factory, tool_fixtures
):
    f = tool_fixtures
    drawers = await _drawer_map(db_session_factory)
    public, vip, _personal = _drawers_by_role(drawers, f.admin_uid)
    setup = await f.create_access(
        username="subadmin",
        password="SubAdmin@123",
        mount_scope="user_personal_byo",
        drawers=[public.id, vip.id],
        scopes=[
            "kb:search",
            "file:read",
            "governance:approve_access",
            "governance:approve_content",
        ],
    )
    pub_cols = await _collections(db_session_factory, public.id)
    allowed_col, denied_col = pub_cols[0], pub_cols[1]
    vip_col = (await _collections(db_session_factory, vip.id))[0]
    now = datetime.now(timezone.utc)

    async with db_session_factory() as db:
        db.add(
            CollectionGrant(
                collection_id=denied_col.id,
                subject_type="user",
                subject_id=f.sub_uid,
                effect="deny",
            )
        )
        req_public = AccessRequest(
            drawer_id=public.id, applicant_user_id=f.zhang_uid, status="pending"
        )
        req_vip_pending = AccessRequest(
            drawer_id=vip.id, applicant_user_id=f.zhang_uid, status="pending"
        )
        req_vip_stage1 = AccessRequest(
            drawer_id=vip.id, applicant_user_id=f.zhang_uid, status="stage1_approved"
        )
        db.add_all([req_public, req_vip_pending, req_vip_stage1])
        await db.flush()

        content_allowed = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=allowed_col.id,
            user_id=f.zhang_uid,
            title="可见待审.txt",
            occurred_at=now,
            publish_status="pending_stage1",
        )
        content_denied = await _add_asset(
            db,
            drawer_id=public.id,
            collection_id=denied_col.id,
            user_id=f.zhang_uid,
            title="拒绝分类待审.txt",
            occurred_at=now,
            publish_status="pending_stage1",
        )
        content_vip_stage1 = await _add_asset(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            user_id=f.zhang_uid,
            title="核心初审.txt",
            occurred_at=now,
            publish_status="pending_stage1",
        )
        content_vip_stage2 = await _add_asset(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            user_id=f.zhang_uid,
            title="核心终审.txt",
            occurred_at=now,
            publish_status="pending_stage2",
        )
        allowed_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=allowed_col.id,
            slug="allowed-candidate",
            title="可见候选页",
        )
        wiki_allowed = await _add_revision(
            db,
            allowed_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        denied_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=denied_col.id,
            slug="denied-candidate",
            title="拒绝分类候选页",
        )
        wiki_denied = await _add_revision(
            db,
            denied_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        vip_page = await _add_wiki_page(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            slug="vip-candidate",
            title="核心候选页",
        )
        wiki_vip = await _add_revision(
            db,
            vip_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        await db.commit()

        access = await _load_access(db, setup)
        assert access.context.mode == "dm_mode"
        out = await pending_approvals_list(db, access, PendingApprovalsIn())
        keys = {(item.kind, item.target_id) for item in out.items}
        assert keys == {
            ("access", req_public.id),
            ("access", req_vip_pending.id),
            ("content", content_allowed.id),
            ("content", content_vip_stage1.id),
            ("wiki", wiki_allowed.id),
            ("wiki", wiki_vip.id),
        }
        excluded = {
            req_vip_stage1.id,
            content_denied.id,
            content_vip_stage2.id,
            wiki_denied.id,
        }
        assert all(item.target_id not in excluded for item in out.items)
        assert next(item for item in out.items if item.target_id == req_vip_pending.id).status == "pending"
        assert next(item for item in out.items if item.target_id == content_vip_stage1.id).status == "pending_stage1"

        public_only = await pending_approvals_list(
            db, access, PendingApprovalsIn(drawer_id=public.id)
        )
        assert {(item.kind, item.target_id) for item in public_only.items} == {
            ("access", req_public.id),
            ("content", content_allowed.id),
            ("wiki", wiki_allowed.id),
        }


async def test_pending_approvals_sql_stage_filter_beats_limit_and_hides_dissolved(
    client, db_session_factory, tool_fixtures
):
    f = tool_fixtures
    drawers = await _drawer_map(db_session_factory)
    public, vip, _personal = _drawers_by_role(drawers, f.admin_uid)
    setup = await f.create_access(
        username="subadmin",
        password="SubAdmin@123",
        mount_scope="user_personal_byo",
        drawers=[public.id, vip.id],
        scopes=[
            "kb:search",
            "file:read",
            "governance:approve_access",
            "governance:approve_content",
        ],
    )
    pub_col = (await _collections(db_session_factory, public.id))[0]
    vip_col = (await _collections(db_session_factory, vip.id))[0]
    now = datetime.now(timezone.utc)
    overflow = PENDING_MAX_ITEMS + 5

    async with db_session_factory() as db:
        origin = OriginRecord(
            origin_uploader_id=f.zhang_uid,
            origin_drawer_id=vip.id,
            origin_filename="bulk.txt",
            origin_sha256=uuid4().hex + uuid4().hex,
        )
        db.add(origin)
        await db.flush()
        # Newer rows that belong to the second approval stage must be filtered in SQL
        # so they cannot crowd out the older first-stage rows behind the LIMIT.
        db.add_all(
            [
                AccessRequest(
                    drawer_id=vip.id,
                    applicant_user_id=f.zhang_uid,
                    status="stage1_approved",
                    created_at=now - timedelta(seconds=i),
                )
                for i in range(overflow)
            ]
        )
        db.add_all(
            [
                AssetNode(
                    drawer_id=vip.id,
                    collection_id=vip_col.id,
                    origin_id=origin.id,
                    title=f"核心终审-{i}",
                    mime_type="text/plain",
                    publish_status="pending_stage2",
                    created_by=f.zhang_uid,
                    created_at=now - timedelta(seconds=i),
                    updated_at=now - timedelta(seconds=i),
                )
                for i in range(overflow)
            ]
        )
        valid_request = AccessRequest(
            drawer_id=vip.id,
            applicant_user_id=f.zhang_uid,
            status="pending",
            created_at=now - timedelta(days=1),
        )
        db.add(valid_request)
        valid_asset = AssetNode(
            drawer_id=vip.id,
            collection_id=vip_col.id,
            origin_id=origin.id,
            title="核心初审-旧",
            mime_type="text/plain",
            publish_status="pending_stage1",
            created_by=f.zhang_uid,
            created_at=now - timedelta(days=1),
            updated_at=now - timedelta(days=1),
        )
        db.add(valid_asset)
        await db.flush()

        vip_page = await _add_wiki_page(
            db,
            drawer_id=vip.id,
            collection_id=vip_col.id,
            slug="vip-cand",
            title="核心候选页",
        )
        wiki_vip = await _add_revision(
            db,
            vip_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        public_page = await _add_wiki_page(
            db,
            drawer_id=public.id,
            collection_id=pub_col.id,
            slug="public-cand",
            title="公共候选页",
        )
        wiki_public = await _add_revision(
            db,
            public_page,
            revision_num=1,
            occurred_at=now,
            user_id=f.zhang_uid,
            status="candidate_pending",
        )
        await db.commit()

        access = await _load_access(db, setup)
        # Dissolve one drawer after access resolution: its wiki candidate must disappear.
        (await db.get(Drawer, public.id)).status = "dissolved"
        await db.commit()

        out = await pending_approvals_list(db, access, PendingApprovalsIn())
        keys = {(item.kind, item.target_id) for item in out.items}
        assert keys == {
            ("access", valid_request.id),
            ("content", valid_asset.id),
            ("wiki", wiki_vip.id),
        }
        assert all(item.target_id != wiki_public.id for item in out.items)
