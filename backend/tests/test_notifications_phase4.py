import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.models.audit import EventDelivery
from app.models.org import User
from app.services.digest_service import (
    build_user_digest,
    count_pending_approvals,
    cron_due,
    run_due_digests,
    validate_cron,
)
from app.services.search_service import compute_user_acl_filters
from tests.test_phase1_invariants import auth_headers, login_user


class FakeRedis:
    def __init__(self):
        self.keys: dict[str, str] = {}

    async def set(self, key: str, value: str, nx: bool = False, ex: int | None = None) -> bool:
        if nx and key in self.keys:
            return False
        self.keys[key] = value
        return True


def test_phase4_cron_parser_and_shanghai_due_matching():
    valid = [
        "0 9 * * 1-5",
        "*/15 8-18 * * *",
        "0 9 1,15 * *",
        "30 8 * * 0",
        "0 9 * * 7",
        "5,35 9-17/2 1-10 * *",
    ]
    for expr in valid:
        assert validate_cron(expr), expr

    invalid = [
        "",
        "* * * *",
        "* * * * * *",
        "60 9 * * *",
        "0 24 * * *",
        "0 9 0 * *",
        "0 9 * 13 *",
        "0 9 * * 8",
        "*/0 * * * *",
        "0 9 L * *",
        "a b c d e",
        "0 9 * * 1,",
    ]
    for expr in invalid:
        assert not validate_cron(expr), expr

    # 2026-12-21 01:00 UTC == Monday 09:00 in Shanghai (UTC+8)
    monday_0900 = datetime(2026, 12, 21, 1, 0, tzinfo=timezone.utc)
    assert cron_due("0 9 * * 1-5", monday_0900)
    assert cron_due("0 9 * * 1", monday_0900)
    assert cron_due("0 9 * * 7", datetime(2026, 12, 20, 1, 0, tzinfo=timezone.utc))
    assert not cron_due("0 9 * * 0", monday_0900)
    assert not cron_due("0 9 * * 1-5", monday_0900 + timedelta(minutes=1))
    assert not cron_due("0 9 * * 1-5", datetime(2026, 12, 21, 2, 0, tzinfo=timezone.utc))
    # DOM/DOW are both restricted -> Vixie OR semantics (day 21 OR Monday matches)
    assert cron_due("0 9 1 * 1", monday_0900)
    assert not cron_due("0 9 1 * *", monday_0900)
    # DOM "*" + DOW restricted -> AND semantics
    assert cron_due("0 9 * * 1", monday_0900)
    assert validate_cron("*/15 8-18 * * *")


@pytest.mark.asyncio
async def test_phase4_endpoints_redaction_validation_and_web_session_only(client):
    zs_tok, _ = await login_user(client, "zhangsan", "User@123456")

    created = await client.post(
        "/api/v1/notifications/endpoints",
        headers=auth_headers(zs_tok),
        json={
            "channel_type": "webhook",
            "target_config_json": {
                "url": "https://hooks.example.com/secret-path?token=abc123",
                "secret": "topsecret",
                "password": "pw-value",
                "custom_token": "tok-value",
                "apiKey": "camel-secret-key",
                "authorization": "Bearer zzz-auth",
                "label": "团队群通知",
            },
        },
    )
    assert created.status_code == 201, created.text
    endpoint_id = created.json()["id"]

    listed = await client.get("/api/v1/notifications/endpoints", headers=auth_headers(zs_tok))
    assert listed.status_code == 200
    body_text = listed.text
    assert "topsecret" not in body_text
    assert "secret-path" not in body_text
    assert "abc123" not in body_text
    assert "pw-value" not in body_text
    assert "tok-value" not in body_text
    assert "camel-secret-key" not in body_text
    assert "zzz-auth" not in body_text
    item = next(e for e in listed.json() if e["id"] == endpoint_id)
    cfg = item["target_config_json"]
    assert cfg["url"] == "https://hooks.example.com/***"
    assert cfg["secret"] == "***"
    assert cfg["password"] == "***"
    assert cfg["custom_token"] == "***"
    assert cfg["apiKey"] == "***"
    assert cfg["authorization"] == "***"
    assert cfg["label"] == "团队群通知"

    bad_configs = [
        ("webhook", {"url": "http://hooks.example.com/x"}),
        ("webhook", {"url": "https://localhost/x"}),
        ("webhook", {"url": "https://127.0.0.1/x"}),
        ("webhook", {"url": "https://10.1.2.3/x"}),
        ("webhook", {"url": "https://169.254.169.254/latest"}),
        ("webhook", {"url": "https://[::1]/x"}),
        ("webhook", {"url": "https://user:pass@example.com/x"}),
        ("webhook", {}),
        ("feishu_bot", {"webhook_url": "http://open.feishu.cn/hook/token"}),
        ("email", {"smtp_host": "smtp.company.local", "to_email": "not-an-email"}),
        ("email", {"smtp_host": "smtp.company.local", "to_email": "a@b.com", "smtp_port": 0}),
        ("email", {"smtp_host": "smtp://company.local", "to_email": "a@b.com"}),
    ]
    for channel_type, cfg in bad_configs:
        resp = await client.post(
            "/api/v1/notifications/endpoints",
            headers=auth_headers(zs_tok),
            json={"channel_type": channel_type, "target_config_json": cfg},
        )
        assert resp.status_code == 400, (channel_type, cfg, resp.text)

    feishu_ok = await client.post(
        "/api/v1/notifications/endpoints",
        headers=auth_headers(zs_tok),
        json={
            "channel_type": "feishu_bot",
            "target_config_json": {"webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/hidden-hook-token"},
        },
    )
    assert feishu_ok.status_code == 201, feishu_ok.text
    email_ok = await client.post(
        "/api/v1/notifications/endpoints",
        headers=auth_headers(zs_tok),
        json={
            "channel_type": "email",
            "target_config_json": {"smtp_host": "smtp.company.local", "to_email": "zhangsan@company.local", "smtp_port": 587},
        },
    )
    assert email_ok.status_code == 201, email_ok.text
    listed_after = await client.get("/api/v1/notifications/endpoints", headers=auth_headers(zs_tok))
    assert "hidden-hook-token" not in listed_after.text
    feishu_item = next(e for e in listed_after.json() if e["id"] == feishu_ok.json()["id"])
    assert feishu_item["target_config_json"]["webhook_url"] == "https://open.feishu.cn/***"

    agent = await client.post(
        "/api/v1/agents/tokens",
        headers=auth_headers(zs_tok),
        json={"name": "Phase4 越权探测 Agent", "agent_type": "hermes"},
    )
    assert agent.status_code == 201, agent.text
    agent_headers = auth_headers(agent.json()["raw_token"])

    forbidden_calls = [
        ("GET", "/api/v1/notifications/endpoints", None),
        (
            "POST",
            "/api/v1/notifications/endpoints",
            {"channel_type": "webhook", "target_config_json": {"url": "https://hooks.example.com/a"}},
        ),
        ("DELETE", f"/api/v1/notifications/endpoints/{endpoint_id}", None),
        ("GET", "/api/v1/notifications/subscriptions", None),
        (
            "POST",
            "/api/v1/notifications/subscriptions",
            {"drawer_id": None, "keywords_json": [], "channels_json": ["sse"]},
        ),
        ("DELETE", f"/api/v1/notifications/subscriptions/{uuid.uuid4()}", None),
        ("POST", "/api/v1/notifications/digest/run", None),
    ]
    for method, path, payload in forbidden_calls:
        resp = await client.request(method, path, headers=agent_headers, json=payload)
        assert resp.status_code == 403, (method, path, resp.status_code, resp.text)

    # Own web session still sees its endpoint after agent attempts
    still_there = await client.get("/api/v1/notifications/endpoints", headers=auth_headers(zs_tok))
    assert any(e["id"] == endpoint_id for e in still_there.json())


@pytest.mark.asyncio
async def test_phase4_subscription_acl_validation_and_isolation(client):
    zs_tok, zs_user = await login_user(client, "zhangsan", "User@123456")
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")

    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")
    open_public = next(d for d in zs_drawers if d["name"] == "公司公共图库与制度库")
    zs_cols = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/collections", headers=auth_headers(zs_tok))).json()
    zs_col = zs_cols[0]
    admin_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(admin_tok))).json()["accessible"]
    admin_personal = next(d for d in admin_drawers if d["drawer_type"] == "personal")

    created = await client.post(
        "/api/v1/notifications/subscriptions",
        headers=auth_headers(zs_tok),
        json={
            "drawer_id": zs_personal["id"],
            "collection_id": zs_col["id"],
            "keywords_json": [" 合同 ", "合同", "", "报价"],
            "urgency_threshold": "high",
            "channels_json": ["sse", "webhook", "sse"],
            "digest_cron": "0 9 * * 1-5",
        },
    )
    assert created.status_code == 201, created.text

    all_scope = await client.post(
        "/api/v1/notifications/subscriptions",
        headers=auth_headers(zs_tok),
        json={"drawer_id": None, "keywords_json": [], "channels_json": ["sse"], "digest_cron": ""},
    )
    assert all_scope.status_code == 201, all_scope.text

    listed = (await client.get("/api/v1/notifications/subscriptions", headers=auth_headers(zs_tok))).json()
    scoped = next(s for s in listed if s["id"] == created.json()["id"])
    assert scoped["drawer_name"] == zs_personal["name"]
    assert scoped["collection_id"] == zs_col["id"]
    assert scoped["keywords_json"] == ["合同", "报价"]
    assert scoped["channels_json"] == ["sse", "webhook"]
    assert scoped["urgency_threshold"] == "high"
    assert scoped["digest_cron"] == "0 9 * * 1-5"
    unscoped = next(s for s in listed if s["id"] == all_scope.json()["id"])
    assert unscoped["drawer_name"] is None
    assert unscoped["digest_cron"] is None

    forbidden_payloads = [
        ({"drawer_id": str(uuid.uuid4()), "channels_json": ["sse"]}, 404),
        ({"drawer_id": admin_personal["id"], "channels_json": ["sse"]}, 404),
        ({"drawer_id": open_public["id"], "collection_id": zs_col["id"], "channels_json": ["sse"]}, 400),
        ({"drawer_id": None, "keywords_json": [f"k{i}" for i in range(21)], "channels_json": ["sse"]}, 400),
        ({"drawer_id": None, "keywords_json": ["x" * 65], "channels_json": ["sse"]}, 400),
        ({"drawer_id": None, "channels_json": ["sms"]}, 400),
        ({"drawer_id": None, "channels_json": []}, 400),
        ({"drawer_id": None, "channels_json": ["sse"], "urgency_threshold": "urgent"}, 400),
        ({"drawer_id": None, "channels_json": ["sse"], "digest_cron": "* * * *"}, 400),
        ({"drawer_id": None, "channels_json": ["sse"], "digest_cron": "61 9 * * *"}, 400),
    ]
    for payload, expected in forbidden_payloads:
        resp = await client.post("/api/v1/notifications/subscriptions", headers=auth_headers(zs_tok), json=payload)
        assert resp.status_code == expected, (payload, resp.status_code, resp.text)

    # Denied sub-collection must look nonexistent to subscriber (404, no existence leak)
    pub_cols = (await client.get(f"/api/v1/drawers/{open_public['id']}/collections", headers=auth_headers(admin_tok))).json()
    denied_col = pub_cols[0]
    grant = await client.post(
        f"/api/v1/drawers/collections/{denied_col['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": zs_user["id"], "effect": "deny"},
    )
    assert grant.status_code in (200, 201), grant.text
    denied_sub = await client.post(
        "/api/v1/notifications/subscriptions",
        headers=auth_headers(zs_tok),
        json={"drawer_id": open_public["id"], "collection_id": denied_col["id"], "channels_json": ["sse"]},
    )
    assert denied_sub.status_code == 404, denied_sub.text

    # Cross-user isolation: admin cannot see/delete-effect zhangsan's subscription, zhangsan cannot affect admin's
    admin_sub = await client.post(
        "/api/v1/notifications/subscriptions",
        headers=auth_headers(admin_tok),
        json={"drawer_id": admin_personal["id"], "keywords_json": ["预算"], "channels_json": ["sse"]},
    )
    assert admin_sub.status_code == 201, admin_sub.text
    zs_list = (await client.get("/api/v1/notifications/subscriptions", headers=auth_headers(zs_tok))).json()
    assert all(s["id"] != admin_sub.json()["id"] for s in zs_list)
    admin_list = (await client.get("/api/v1/notifications/subscriptions", headers=auth_headers(admin_tok))).json()
    assert [s["id"] for s in admin_list] == [admin_sub.json()["id"]]
    cross_del = await client.delete(
        f"/api/v1/notifications/subscriptions/{admin_sub.json()['id']}", headers=auth_headers(zs_tok)
    )
    assert cross_del.status_code == 204
    admin_still = (await client.get("/api/v1/notifications/subscriptions", headers=auth_headers(admin_tok))).json()
    assert any(s["id"] == admin_sub.json()["id"] for s in admin_still)

    own_del = await client.delete(
        f"/api/v1/notifications/subscriptions/{created.json()['id']}", headers=auth_headers(zs_tok)
    )
    assert own_del.status_code == 204
    zs_after = (await client.get("/api/v1/notifications/subscriptions", headers=auth_headers(zs_tok))).json()
    assert all(s["id"] != created.json()["id"] for s in zs_after)


@pytest.mark.asyncio
async def test_phase4_digest_acl_publish_filter_pending_scope_and_scheduled_dedupe(client, db_session_factory):
    admin_tok, admin_user = await login_user(client, "admin", "Admin@123456")
    sub_tok, _ = await login_user(client, "subadmin", "SubAdmin@123")
    zs_tok, zs_user = await login_user(client, "zhangsan", "User@123456")

    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")
    open_public = next(d for d in zs_drawers if d["name"] == "公司公共图库与制度库")
    admin_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(admin_tok))).json()["accessible"]
    admin_personal = next(d for d in admin_drawers if d["drawer_type"] == "personal")
    admin_open = next(d for d in admin_drawers if d["name"] == "公司公共图库与制度库")

    async def upload(token: str, drawer_id: str, filename: str, content: bytes, collection_id: str | None = None):
        data = {"collection_id": collection_id} if collection_id else {}
        resp = await client.post(
            f"/api/v1/drawers/{drawer_id}/assets",
            headers=auth_headers(token),
            data=data,
            files={"file": (filename, content, "text/plain")},
        )
        assert resp.status_code == 201, resp.text
        return resp.json()

    # 1. Personal private file (only zhangsan) vs admin secret (must never leak to zhangsan)
    await upload(zs_tok, zs_personal["id"], "zs_private_plan.txt", b"zhangsan private plan")
    await upload(admin_tok, admin_personal["id"], "admin_secret.txt", b"admin only secret")

    # 2. Public open drawer: allowed collection notice + denied sub-collection budget file
    pub_cols = (await client.get(f"/api/v1/drawers/{open_public['id']}/collections", headers=auth_headers(admin_tok))).json()
    allowed_col = pub_cols[0]
    denied_col = next((c for c in pub_cols if c["id"] != allowed_col["id"]), None)
    assert denied_col is not None
    await upload(admin_tok, admin_open["id"], "open_public_notice.txt", b"open notice visible to all", allowed_col["id"])
    await upload(admin_tok, admin_open["id"], "denied_budget.txt", b"denied collection budget", denied_col["id"])
    grant = await client.post(
        f"/api/v1/drawers/collections/{denied_col['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": zs_user["id"], "effect": "deny"},
    )
    assert grant.status_code in (200, 201), grant.text

    # 3. Pre-audit drawer zhangsan can access: other user's pending draft hidden, own pending upload visible
    pre_drawer_resp = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(admin_tok),
        json={
            "name": "Phase4预审测试库",
            "drawer_type": "company_public",
            "visibility_mode": "org_open",
            "join_policy": "auto_join",
            "governance_mode": "single_tier",
            "publish_policy": "pre_audit",
            "initial_collections": ["方案"],
            "initial_member_ids": [zs_user["id"]],
            "initial_member_role": "editor",
        },
    )
    assert pre_drawer_resp.status_code == 201, pre_drawer_resp.text
    pre_drawer = pre_drawer_resp.json()
    pre_cols = (await client.get(f"/api/v1/drawers/{pre_drawer['id']}/collections", headers=auth_headers(admin_tok))).json()
    admin_pending = await upload(admin_tok, pre_drawer["id"], "pending_admin_draft.txt", b"admin draft pending", pre_cols[0]["id"])
    zs_pending = await upload(zs_tok, pre_drawer["id"], "pending_zs_own.txt", b"zs own pending", pre_cols[0]["id"])
    assert admin_pending["publish_status"] == "pending_stage1"
    assert zs_pending["publish_status"] == "pending_stage1"

    # 4. Pending approvals scope: zhangsan (non-approver) sees 0 even after a pending VIP request exists
    bob = await client.post(
        "/api/v1/org/users",
        headers=auth_headers(admin_tok),
        json={
            "username": "bob_phase4",
            "email": "bob_phase4@company.local",
            "password": "Password123!",
            "display_name": "Bob Phase4",
        },
    )
    assert bob.status_code == 201, bob.text
    bob_tok, _ = await login_user(client, "bob_phase4", "Password123!")
    bob_vip_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(bob_tok))).json()["discoverable"]
    bob_vip = next(d for d in bob_vip_drawers if "核心客户" in d["name"])
    req = await client.post(
        f"/api/v1/drawers/{bob_vip['id']}/access-requests",
        headers=auth_headers(bob_tok),
        json={"requested_role": "editor", "reason": "Phase4 待办范围测试"},
    )
    assert req.status_code == 201, req.text

    async with db_session_factory() as db:
        zs = (await db.execute(select(User).where(User.username == "zhangsan"))).scalar_one()
        admin = (await db.execute(select(User).where(User.username == "admin"))).scalar_one()
        sub = (await db.execute(select(User).where(User.username == "subadmin"))).scalar_one()
        zs_acl = await compute_user_acl_filters(db, zs)
        admin_acl = await compute_user_acl_filters(db, admin)
        sub_acl = await compute_user_acl_filters(db, sub)
        assert await count_pending_approvals(db, zs, zs_acl) == 0
        assert await count_pending_approvals(db, admin, admin_acl) >= 1
        assert await count_pending_approvals(db, sub, sub_acl) >= 1

        now = datetime.now(timezone.utc)
        digest = await build_user_digest(db, zs, [(None, None)], now=now)
        summary = digest["summary"]
        assert "zs_private_plan.txt" in summary
        assert "open_public_notice.txt" in summary
        assert "pending_zs_own.txt" in summary
        assert "admin_secret.txt" not in summary
        assert "denied_budget.txt" not in summary
        assert "pending_admin_draft.txt" not in summary
        assert digest["pending_approvals_count"] == 0
        assert digest["accessible_scopes"] >= 1
        assert digest["count"] >= 3

        scoped = await build_user_digest(db, zs, [(uuid.UUID(open_public["id"]), None)], now=now)
        assert "open_public_notice.txt" in scoped["summary"]
        assert "zs_private_plan.txt" not in scoped["summary"]
        assert "pending_zs_own.txt" not in scoped["summary"]
        assert "denied_budget.txt" not in scoped["summary"]

        denied_scope = await build_user_digest(
            db, zs, [(uuid.UUID(open_public["id"]), uuid.UUID(denied_col["id"]))], now=now
        )
        assert denied_scope["accessible_scopes"] == 0
        assert denied_scope["count"] == 0
        assert "denied_budget.txt" not in denied_scope["summary"]

        admin_digest = await build_user_digest(db, admin, [(None, None)], now=now)
        assert "admin_secret.txt" in admin_digest["summary"]
        assert "zs_private_plan.txt" not in admin_digest["summary"]
        assert admin_digest["pending_approvals_count"] >= 1

    # 5. Manual digest endpoint also uses ACL/publish filtering
    manual = await client.post("/api/v1/notifications/digest/run", headers=auth_headers(zs_tok))
    assert manual.status_code == 200, manual.text
    manual_summary = manual.json()["summary"]
    assert "open_public_notice.txt" in manual_summary
    assert "admin_secret.txt" not in manual_summary
    assert "denied_budget.txt" not in manual_summary

    async with db_session_factory() as db:
        await db.execute(delete(EventDelivery).where(EventDelivery.event_type == "digest.periodic"))
        await db.commit()

    fixed_now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    local_slot = fixed_now.astimezone(timezone(timedelta(hours=8)))
    scheduled_cron = f"{local_slot.minute} {local_slot.hour} * * *"
    sub_create = await client.post(
        "/api/v1/notifications/subscriptions",
        headers=auth_headers(zs_tok),
        json={"drawer_id": None, "keywords_json": [], "channels_json": ["sse"], "digest_cron": scheduled_cron},
    )
    assert sub_create.status_code == 201, sub_create.text

    redis = FakeRedis()
    async with db_session_factory() as db:
        sent = await run_due_digests(db, now=fixed_now, redis_client=redis)
    assert sent == 1
    assert any(
        k.startswith("drawer:digest_scheduled:") and k.endswith(local_slot.strftime("%Y%m%d%H%M"))
        for k in redis.keys
    )

    async with db_session_factory() as db:
        rows = (
            await db.execute(
                select(EventDelivery).where(
                    EventDelivery.recipient_user_id == uuid.UUID(zs_user["id"]),
                    EventDelivery.event_type == "digest.periodic",
                )
            )
        ).scalars().all()
        assert len(rows) == 1
        scheduled_summary = rows[0].payload_json["summary"]
        assert "open_public_notice.txt" in scheduled_summary
        assert "admin_secret.txt" not in scheduled_summary
        assert "denied_budget.txt" not in scheduled_summary
        assert rows[0].payload_json["context"]["scheduled"] is True

        # Same minute + same Redis key -> skipped even after DB rows removed (Redis guard)
        await db.execute(delete(EventDelivery).where(EventDelivery.event_type == "digest.periodic"))
        await db.commit()
    async with db_session_factory() as db:
        sent_redis_dedupe = await run_due_digests(db, now=fixed_now, redis_client=redis)
    assert sent_redis_dedupe == 0
    async with db_session_factory() as db:
        count_after_redis = len(
            (
                await db.execute(
                    select(EventDelivery.id).where(
                        EventDelivery.recipient_user_id == uuid.UUID(zs_user["id"]),
                        EventDelivery.event_type == "digest.periodic",
                    )
                )
            ).all()
        )
    assert count_after_redis == 0

    # Fresh Redis -> DB minute dedupe catches duplicate when delivery was created within the same slot minute
    redis_fresh = FakeRedis()
    async with db_session_factory() as db:
        sent_fresh = await run_due_digests(db, now=fixed_now, redis_client=redis_fresh)
    assert sent_fresh == 1
    minute_start = fixed_now.replace(second=0, microsecond=0)
    async with db_session_factory() as db:
        delivery = (
            await db.execute(
                select(EventDelivery).where(
                    EventDelivery.recipient_user_id == uuid.UUID(zs_user["id"]),
                    EventDelivery.event_type == "digest.periodic",
                )
            )
        ).scalars().one()
        delivery.created_at = minute_start + timedelta(seconds=5)
        await db.commit()
    async with db_session_factory() as db:
        sent_db_dedupe = await run_due_digests(db, now=fixed_now, redis_client=FakeRedis())
    assert sent_db_dedupe == 0

    # Non-due minute -> no digest at all
    async with db_session_factory() as db:
        sent_not_due = await run_due_digests(db, now=fixed_now + timedelta(minutes=1), redis_client=FakeRedis())
    assert sent_not_due == 0


@pytest.mark.asyncio
async def test_phase4_sse_rejects_query_token_and_requires_bearer_header(client):
    zs_tok, _ = await login_user(client, "zhangsan", "User@123456")

    query_only = await client.get("/api/v1/events/stream", params={"token": zs_tok})
    assert query_only.status_code == 401, query_only.text
    assert "Authorization" in query_only.text
    assert zs_tok not in query_only.text

    missing_header = await client.get("/api/v1/events/stream")
    assert missing_header.status_code == 401, missing_header.text
    assert "Authorization" in missing_header.text

    # Even a valid header must not be paired with a token query parameter (prevents access-log leakage)
    both = await client.get(
        "/api/v1/events/stream", params={"token": zs_tok}, headers=auth_headers(zs_tok)
    )
    assert both.status_code == 401, both.text
    assert "Authorization" in both.text
