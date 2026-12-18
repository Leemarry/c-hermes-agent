import io

import pytest
from PIL import Image


async def login_user(client, username: str, password: str) -> tuple[str, dict]:
    resp = await client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    return data["access_token"], data["user"]


def auth_headers(token: str, channel: str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if channel:
        headers["x-agent-channel"] = channel
    return headers


@pytest.mark.asyncio
async def test_super_admin_privacy_isolation_and_audit_ticket(client):
    """SuperAdmin cannot peek inside an employee's personal drawer without an explicit AuditPenetrationTicket."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")

    # Create employee Alice
    resp = await client.post(
        "/api/v1/org/users",
        headers=auth_headers(admin_tok),
        json={
            "username": "alice",
            "email": "alice@company.local",
            "password": "Password123!",
            "display_name": "Alice",
            "global_role": "employee",
            "quota_limit_gb": 10,
        },
    )
    assert resp.status_code == 201, resp.text
    alice_id = resp.json()["id"]

    alice_tok, _ = await login_user(client, "alice", "Password123!")
    alice_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(alice_tok))).json()["accessible"]
    alice_personal = next(d for d in alice_drawers if d["drawer_type"] == "personal")

    # Alice uploads a private note
    up = await client.post(
        f"/api/v1/drawers/{alice_personal['id']}/assets",
        headers=auth_headers(alice_tok),
        files={"file": ("secret_plan.txt", b"My personal draft", "text/plain")},
    )
    assert up.status_code == 201, up.text
    asset_id = up.json()["id"]

    # SuperAdmin cannot list or read Alice's personal drawer directly
    admin_list = await client.get(
        f"/api/v1/drawers/{alice_personal['id']}/assets", headers=auth_headers(admin_tok)
    )
    assert admin_list.status_code == 403

    admin_read = await client.get(
        f"/api/v1/assets/{asset_id}/content", headers=auth_headers(admin_tok)
    )
    assert admin_read.status_code == 403

    # SuperAdmin issues an explicit compliance ticket -> now authorized and logged
    ticket_resp = await client.post(
        "/api/v1/org/penetration-tickets",
        headers=auth_headers(admin_tok),
        json={
            "target_user_id": alice_id,
            "ticket_type": "compliance_audit",
            "reason": "离职合规审计交接",
            "valid_hours": 12,
        },
    )
    assert ticket_resp.status_code == 201, ticket_resp.text

    admin_read_ok = await client.get(
        f"/api/v1/assets/{asset_id}/content", headers=auth_headers(admin_tok)
    )
    assert admin_read_ok.status_code == 200
    assert admin_read_ok.content == b"My personal draft"


@pytest.mark.asyncio
async def test_quota_carving_collab_kick_and_dissolve_reclaim(client):
    """10G master pool -> carve 1G collab -> invite Bob -> kick Bob (instant 403) -> dissolve & reclaim 1G."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")

    for uname, dname in [("alice2", "Alice2"), ("bob", "Bob")]:
        r = await client.post(
            "/api/v1/org/users",
            headers=auth_headers(admin_tok),
            json={
                "username": uname,
                "email": f"{uname}@company.local",
                "password": "Password123!",
                "display_name": dname,
                "quota_limit_gb": 10,
            },
        )
        assert r.status_code == 201
    bob_id = r.json()["id"]

    alice_tok, _ = await login_user(client, "alice2", "Password123!")
    bob_tok, _ = await login_user(client, "bob", "Password123!")

    # Cannot carve 11 GB out of 10 GB
    bad_carve = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(alice_tok),
        json={"name": "OverQuota", "drawer_type": "collab", "carve_quota_mb": 11 * 1024},
    )
    assert bad_carve.status_code == 400

    # Carve 1 GB (1024 MB) for collab with Bob
    carve = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(alice_tok),
        json={
            "name": "3人项目协同抽屉",
            "drawer_type": "collab",
            "carve_quota_mb": 1024,
            "initial_member_ids": [bob_id],
            "initial_member_role": "viewer_preview",  # preview-only, cannot download!
        },
    )
    assert carve.status_code == 201, carve.text
    collab_id = carve.json()["id"]

    # Master available should drop by 1 GB
    me_after = (await client.get("/api/v1/auth/me", headers=auth_headers(alice_tok))).json()
    assert me_after["master_quota"]["allocated_to_children_bytes"] == 1024 * 1024 * 1024

    # Upload an image to collab drawer
    img_buf = io.BytesIO()
    Image.new("RGB", (32, 32), color="blue").save(img_buf, format="PNG")
    up = await client.post(
        f"/api/v1/drawers/{collab_id}/assets",
        headers=auth_headers(alice_tok),
        files={"file": ("poster.png", img_buf.getvalue(), "image/png")},
    )
    assert up.status_code == 201
    asset_id = up.json()["id"]
    assert up.json()["has_thumbnail"] is True

    # Bob can preview & see thumbnail, but CANNOT download (viewer_preview)
    assert (await client.get(f"/api/v1/assets/{asset_id}/content", headers=auth_headers(bob_tok))).status_code == 200
    assert (
        await client.get(f"/api/v1/assets/{asset_id}/content?download=true", headers=auth_headers(bob_tok))
    ).status_code == 403

    # Alice kicks Bob -> instant revocation
    grants = (await client.get(f"/api/v1/drawers/{collab_id}/grants", headers=auth_headers(alice_tok))).json()
    bob_grant_id = next(g["id"] for g in grants if g["subject_id"] == bob_id)
    kick = await client.delete(f"/api/v1/drawers/{collab_id}/grants/{bob_grant_id}", headers=auth_headers(alice_tok))
    assert kick.status_code == 204

    assert (await client.get(f"/api/v1/assets/{asset_id}/content", headers=auth_headers(bob_tok))).status_code == 403

    # Alice dissolves collab -> 1G quota is reclaimed back to master pool
    dissolve = await client.delete(f"/api/v1/drawers/{collab_id}", headers=auth_headers(alice_tok))
    assert dissolve.status_code == 200
    assert dissolve.json()["reclaimed_bytes"] == 1024 * 1024 * 1024

    me_reclaimed = (await client.get("/api/v1/auth/me", headers=auth_headers(alice_tok))).json()
    assert me_reclaimed["master_quota"]["allocated_to_children_bytes"] == 0


@pytest.mark.asyncio
async def test_web_confirmed_ai_delegation_and_conversational_approval(client):
    """Agent tokens are Fail-Closed until the user confirms scopes in Web; once confirmed, Agent can approve requests."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")

    emp_resp = await client.post(
        "/api/v1/org/users",
        headers=auth_headers(admin_tok),
        json={
            "username": "charlie",
            "email": "charlie@company.local",
            "password": "Password123!",
            "display_name": "Charlie",
        },
    )
    assert emp_resp.status_code == 201
    charlie_tok, _ = await login_user(client, "charlie", "Password123!")

    # Charlie discovers controlled public drawer and submits an access request
    drawers_data = (await client.get("/api/v1/drawers", headers=auth_headers(charlie_tok))).json()
    vip_drawer = next(d for d in drawers_data["discoverable"] if "核心客户" in d["name"])
    req_resp = await client.post(
        f"/api/v1/drawers/{vip_drawer['id']}/access-requests",
        headers=auth_headers(charlie_tok),
        json={"requested_role": "viewer_download", "requested_expires_days": 30, "reason": "跟进华南客户"},
    )
    assert req_resp.status_code == 201
    request_id = req_resp.json()["id"]

    # SuperAdmin mints a Hermes Agent token via Web session
    ag_tok_resp = await client.post(
        "/api/v1/agents/tokens",
        headers=auth_headers(admin_tok),
        json={"name": "超管Hermes-微信", "agent_type": "hermes"},
    )
    assert ag_tok_resp.status_code == 201
    ag_id = ag_tok_resp.json()["id"]
    raw_ag_token = ag_tok_resp.json()["raw_token"]

    # Agent CANNOT approve before Web confirmation (Fail-Closed!)
    denied = await client.post(
        f"/api/v1/drawers/access-requests/{request_id}/decide",
        headers=auth_headers(raw_ag_token, channel="mcp"),
        json={"decision": "approve", "note": "AI尝试越权审批"},
    )
    assert denied.status_code == 403

    # Agent CANNOT grant itself permissions either (must be web_session!)
    self_grant_attempt = await client.put(
        f"/api/v1/agents/tokens/{ag_id}/delegations",
        headers=auth_headers(raw_ag_token, channel="mcp"),
        json={"confirmed_in_web": True, "grants": [{"scope_key": "governance:approve_access", "is_enabled": True}]},
    )
    assert self_grant_attempt.status_code == 403

    # SuperAdmin explicitly confirms scope on Web UI
    confirm = await client.put(
        f"/api/v1/agents/tokens/{ag_id}/delegations",
        headers=auth_headers(admin_tok),
        json={
            "confirmed_in_web": True,
            "grants": [{"scope_key": "governance:approve_access", "is_enabled": True}],
        },
    )
    assert confirm.status_code == 200

    # Now SuperAdmin replies "通过" to Hermes -> Hermes approves directly without browser!
    approved = await client.post(
        f"/api/v1/drawers/access-requests/{request_id}/decide",
        headers=auth_headers(raw_ag_token, channel="mcp"),
        json={"decision": "approve", "note": "超管微信确认通过"},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"
    assert approved.json()["decided_via_agent_id"] == ag_id

    # Charlie immediately gains access to the VIP public drawer
    charlie_after = (await client.get("/api/v1/drawers", headers=auth_headers(charlie_tok))).json()
    assert any(d["id"] == vip_drawer["id"] for d in charlie_after["accessible"])

    # Audit trail shows both the blocked attempt and the confirmed AI execution
    activity = (await client.get("/api/v1/agents/activity", headers=auth_headers(admin_tok))).json()
    assert any(a["result"] == "denied_delegation" for a in activity)
    assert any(a["result"] == "success" and a["action"] == "access.request_approved" for a in activity)


@pytest.mark.asyncio
async def test_origin_lineage_branch_promotion_and_collection_deny(client):
    """Test Git-branch snapshot promotion keeping origin_id + Collection-level Deny override + Hermes model config."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    u_resp = await client.post(
        "/api/v1/org/users",
        headers=auth_headers(admin_tok),
        json={
            "username": "diana",
            "email": "diana@company.local",
            "password": "Password123!",
            "display_name": "Diana",
        },
    )
    assert u_resp.status_code == 201
    diana_id = u_resp.json()["id"]
    diana_tok, _ = await login_user(client, "diana", "Password123!")

    diana_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(diana_tok))).json()["accessible"]
    personal = next(d for d in diana_drawers if d["drawer_type"] == "personal")
    open_public = next(d for d in diana_drawers if d["drawer_type"] == "company_public")

    # Diana uploads v1 and v2 to personal drawer
    up1 = await client.post(
        f"/api/v1/drawers/{personal['id']}/assets",
        headers=auth_headers(diana_tok),
        files={"file": ("quote.txt", b"line1\nprice=100\n", "text/plain")},
    )
    assert up1.status_code == 201
    personal_asset_id = up1.json()["id"]
    origin_id = up1.json()["origin_id"]

    up2 = await client.post(
        f"/api/v1/assets/{personal_asset_id}/versions",
        headers=auth_headers(diana_tok),
        files={"file": ("quote.txt", b"line1\nprice=95\n", "text/plain")},
        data={"commit_message": "调整单价到 95"},
    )
    assert up2.status_code == 200
    assert up2.json()["current_version_num"] == 2

    # Promote to open public drawer (note: open public drawer allows org_open read, but upload requires grant or editor)
    # SuperAdmin grants Diana editor on open_public, then restricts one specific collection from her
    grant_resp = await client.post(
        f"/api/v1/drawers/{open_public['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": diana_id, "role": "editor"},
    )
    assert grant_resp.status_code == 201

    pub_cols = (await client.get(f"/api/v1/drawers/{open_public['id']}/collections", headers=auth_headers(admin_tok))).json()
    cust_col = next(c for c in pub_cols if c["name"] == "客户资源")
    work_col = next(c for c in pub_cols if c["name"] == "工作记录")

    # Deny Diana access to "工作记录" inside open_public
    deny_col = await client.post(
        f"/api/v1/drawers/collections/{work_col['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": diana_id, "effect": "deny"},
    )
    assert deny_col.status_code == 201

    # Promote Diana's personal asset into open_public/客户资源
    prom = await client.post(
        f"/api/v1/assets/{personal_asset_id}/promote",
        headers=auth_headers(diana_tok),
        json={"target_drawer_id": open_public["id"], "target_collection_id": cust_col["id"]},
    )
    assert prom.status_code == 201
    pub_asset_id = prom.json()["id"]
    assert prom.json()["origin_id"] == origin_id
    assert prom.json()["parent_asset_id"] == personal_asset_id

    # Admin traces lineage from public asset back to Diana's personal origin
    lineage = (await client.get(f"/api/v1/assets/{pub_asset_id}/lineage", headers=auth_headers(admin_tok))).json()
    assert lineage["origin_id"] == origin_id
    assert lineage["origin_uploader_name"] == "Diana"
    assert lineage["origin_drawer_name"] == "[私有空间-受隐私保护]"  # Admin respects privacy!
    assert len(lineage["ancestry_chain"]) == 2

    # Diana cannot upload into denied collection "工作记录"
    denied_up = await client.post(
        f"/api/v1/drawers/{open_public['id']}/assets",
        headers=auth_headers(diana_tok),
        data={"collection_id": work_col["id"]},
        files={"file": ("blocked.txt", b"no", "text/plain")},
    )
    assert denied_up.status_code == 403

    # Hermes-style custom model config upsert (auto custom_ prefix + masked key)
    m_resp = await client.post(
        "/api/v1/admin/models",
        headers=auth_headers(admin_tok),
        json={
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "api_key": "sk-secret-deepseek-123456",
            "api_protocol": "openai_chat",
            "model_id": "deepseek-chat",
            "model_name": "DeepSeek V3",
            "capability_slot": "text_llm",
            "is_default": True,
        },
    )
    assert m_resp.status_code == 201
    assert m_resp.json()["provider_key"] == "custom_deepseek"
    assert "sk-secret" not in m_resp.json()["api_key_masked"]
