import base64
import io

import httpx
import pytest
from PIL import Image

from tests.test_phase1_invariants import auth_headers, login_user


@pytest.mark.asyncio
async def test_3_demo_users_bootstrap_and_roles(client):
    """Ensure the 3 distinct role demo accounts (admin, subadmin, zhangsan) exist out of the box."""
    _, admin_u = await login_user(client, "admin", "Admin@123456")
    _, sub_u = await login_user(client, "subadmin", "SubAdmin@123")
    _, emp_u = await login_user(client, "zhangsan", "User@123456")

    assert admin_u["global_role"] == "super_admin"
    assert sub_u["global_role"] == "sub_admin"
    assert emp_u["global_role"] == "employee"
    assert emp_u["master_quota"]["quota_limit_bytes"] == 10 * 1024 * 1024 * 1024


@pytest.mark.asyncio
async def test_phase3_pipeline_llm_wiki_human_lock_and_federated_search(client):
    """Test ingest -> Wiki compilation -> Human Lock Candidate PR -> ACL-isolated Federated Search."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    sub_tok, _ = await login_user(client, "subadmin", "SubAdmin@123")
    zs_tok, zs_user = await login_user(client, "zhangsan", "User@123456")

    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")
    open_public = next(d for d in zs_drawers if d["name"] == "公司公共图库与制度库")

    cols = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/collections", headers=auth_headers(zs_tok))).json()
    cust_col = next(c for c in cols if c["name"] == "客户资源")

    # 1. Zhangsan uploads a customer note and triggers ingest pipeline
    up = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        data={"collection_id": cust_col["id"]},
        files={"file": ("east_china_vip.txt", b"Client: StarTech Corp\nQuote: 188000 RMB\n", "text/plain")},
    )
    assert up.status_code == 201
    asset_id = up.json()["id"]

    ingest_res = await client.post(f"/api/v1/assets/{asset_id}/ingest?compile_wiki=true", headers=auth_headers(zs_tok))
    assert ingest_res.status_code == 200, ingest_res.text
    assert ingest_res.json()["chunks_created"] >= 1

    # 2. Verify Wiki pages generated (customer-hub, index, log)
    wiki_list = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/wiki", headers=auth_headers(zs_tok))).json()
    slugs = {w["slug"] for w in wiki_list}
    assert {"customer-hub", "index", "log"}.issubset(slugs)

    cust_wiki_id = next(w["id"] for w in wiki_list if w["slug"] == "customer-hub")
    wiki_detail = (await client.get(f"/api/v1/wiki/pages/{cust_wiki_id}", headers=auth_headers(zs_tok))).json()
    assert "StarTech Corp" in wiki_detail["content_md"]
    assert len(wiki_detail["citations"]) >= 1

    # 3. Zhangsan edits Wiki manually and turns ON Human Lock
    edit_res = await client.put(
        f"/api/v1/wiki/pages/{cust_wiki_id}",
        headers=auth_headers(zs_tok),
        json={
            "content_md": "# 人工权威锁定客户档案\n- StarTech Corp 最终确认报价：180000 RMB",
            "locked_by_human": True,
            "change_summary": "人工精修并锁定",
        },
    )
    assert edit_res.status_code == 200
    assert edit_res.json()["locked_by_human"] is True

    # Uploading another doc triggers a candidate_pending revision instead of overwriting human content
    up2 = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        data={"collection_id": cust_col["id"]},
        files={"file": ("followup.txt", b"StarTech Corp extra discount note\n", "text/plain")},
    )
    assert up2.status_code == 201
    ingest2 = await client.post(f"/api/v1/assets/{up2.json()['id']}/ingest?compile_wiki=true", headers=auth_headers(zs_tok))
    assert ingest2.json()["wiki_revision_status"] == "candidate_pending"

    wiki_after = (await client.get(f"/api/v1/wiki/pages/{cust_wiki_id}", headers=auth_headers(zs_tok))).json()
    assert "人工权威锁定客户档案" in wiki_after["content_md"]
    assert any(r["status"] == "candidate_pending" for r in wiki_after["revisions"])

    # 4. Federated Search: Zhangsan finds StarTech Corp; SuperAdmin & SubAdmin get 0 hits (strict privacy isolation!)
    zs_hits = (
        await client.post("/api/v1/search", headers=auth_headers(zs_tok), json={"query": "StarTech"})
    ).json()["hits"]
    assert len(zs_hits) >= 1

    admin_hits = (
        await client.post("/api/v1/search", headers=auth_headers(admin_tok), json={"query": "StarTech"})
    ).json()["hits"]
    sub_hits = (
        await client.post("/api/v1/search", headers=auth_headers(sub_tok), json={"query": "StarTech"})
    ).json()["hits"]
    assert admin_hits == []
    assert sub_hits == []

    # 5. Collection-level DENY isolation in search on open public drawer
    pub_cols = (await client.get(f"/api/v1/drawers/{open_public['id']}/collections", headers=auth_headers(admin_tok))).json()
    pub_work = next(c for c in pub_cols if c["name"] == "工作记录")
    pub_up = await client.post(
        f"/api/v1/drawers/{open_public['id']}/assets",
        headers=auth_headers(admin_tok),
        data={"collection_id": pub_work["id"]},
        files={"file": ("secret_roadmap.txt", b"SecretProjectOmega internal timeline", "text/plain")},
    )
    assert pub_up.status_code == 201
    await client.post(f"/api/v1/assets/{pub_up.json()['id']}/ingest?compile_wiki=true", headers=auth_headers(admin_tok))

    # Deny Zhangsan access to pub_work collection
    await client.post(
        f"/api/v1/drawers/collections/{pub_work['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": zs_user["id"], "effect": "deny"},
    )
    zs_denied_search = (
        await client.post("/api/v1/search", headers=auth_headers(zs_tok), json={"query": "SecretProjectOmega"})
    ).json()["hits"]
    assert zs_denied_search == []


@pytest.mark.asyncio
async def test_phase4_mcp_server_two_tier_governance_and_events(client):
    """Test MCP JSON-RPC protocol, Web-confirmed delegation gates, two-tier content governance, and proactive digest."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    sub_tok, _ = await login_user(client, "subadmin", "SubAdmin@123")
    zs_tok, zs_user = await login_user(client, "zhangsan", "User@123456")

    # Zhangsan finds VIP controlled public drawer and requests access (triggers access.request_created event!)
    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()
    vip = next(d for d in zs_drawers["discoverable"] if "核心客户" in d["name"])
    req_r = await client.post(
        f"/api/v1/drawers/{vip['id']}/access-requests",
        headers=auth_headers(zs_tok),
        json={"requested_role": "editor", "reason": "上传客户签约方案"},
    )
    assert req_r.status_code == 201
    req_id = req_r.json()["id"]

    # SuperAdmin checks deliveries -> sees actionable access.request_created event
    admin_deliveries = (await client.get("/api/v1/notifications/deliveries", headers=auth_headers(admin_tok))).json()
    assert any(d["event_type"] == "access.request_created" for d in admin_deliveries)

    # Two-tier access approval: SubAdmin approves stage 1 -> SuperAdmin approves via MCP!
    st1 = await client.post(
        f"/api/v1/drawers/access-requests/{req_id}/decide",
        headers=auth_headers(sub_tok),
        json={"decision": "approve", "note": "分监管初审同意"},
    )
    assert st1.status_code == 200
    assert st1.json()["status"] == "stage1_approved"

    # SuperAdmin mints MCP token and authorizes governance scopes in Web
    ag = (
        await client.post(
            "/api/v1/agents/tokens",
            headers=auth_headers(admin_tok),
            json={"name": "超管MCP助手", "agent_type": "hermes"},
        )
    ).json()
    raw_ag = ag["raw_token"]

    # MCP initialize & tools/list
    init_resp = await client.post(
        "/api/v1/mcp",
        headers=auth_headers(raw_ag),
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert init_resp.status_code == 200
    assert init_resp.json()["result"]["serverInfo"]["name"] == "enterprise-drawer-wiki-hub"

    tools_resp = await client.post(
        "/api/v1/mcp",
        headers=auth_headers(raw_ag),
        json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    )
    assert len(tools_resp.json()["result"]["tools"]) >= 13

    # Before Web consent, MCP call to access_request_decide fails closed
    mcp_denied = await client.post(
        "/api/v1/mcp",
        headers=auth_headers(raw_ag),
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "access_request_decide", "arguments": {"request_id": req_id, "decision": "approve"}},
        },
    )
    assert mcp_denied.json()["result"]["isError"] is True

    # SuperAdmin confirms governance scopes + search + upload on Web
    await client.put(
        f"/api/v1/agents/tokens/{ag['id']}/delegations",
        headers=auth_headers(admin_tok),
        json={
            "confirmed_in_web": True,
            "grants": [
                {"scope_key": "governance:approve_access", "is_enabled": True},
                {"scope_key": "governance:approve_content", "is_enabled": True},
                {"scope_key": "kb:search", "is_enabled": True},
            ],
        },
    )

    # Now MCP access_request_decide succeeds!
    mcp_ok = await client.post(
        "/api/v1/mcp",
        headers=auth_headers(raw_ag),
        json={
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "access_request_decide",
                "arguments": {"request_id": req_id, "decision": "approve", "note": "微信MCP秒批"},
            },
        },
    )
    assert mcp_ok.json()["result"]["isError"] is False

    # Zhangsan uploads a file into VIP public drawer (pre_audit + two_tier -> pending_stage1)
    up_vip = await client.post(
        f"/api/v1/drawers/{vip['id']}/assets",
        headers=auth_headers(zs_tok),
        files={"file": ("vip_contract.txt", b"VIP Master Contract 2026\n", "text/plain")},
    )
    assert up_vip.status_code == 201
    vip_asset_id = up_vip.json()["id"]
    assert up_vip.json()["publish_status"] == "pending_stage1"

    # SubAdmin approves stage 1 -> pending_stage2
    gov1 = await client.post(
        f"/api/v1/governance/assets/{vip_asset_id}/decide",
        headers=auth_headers(sub_tok),
        json={"decision": "approve", "note": "分监管初审通过"},
    )
    assert gov1.status_code == 200
    assert gov1.json()["publish_status"] == "pending_stage2"

    # SuperAdmin finalizes via MCP governance_decide_content -> published!
    mcp_gov = await client.post(
        "/api/v1/mcp",
        headers=auth_headers(raw_ag),
        json={
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "governance_decide_content", "arguments": {"asset_id": vip_asset_id, "decision": "approve"}},
        },
    )
    assert mcp_gov.json()["result"]["isError"] is False
    assert "published" in mcp_gov.json()["result"]["content"][0]["text"]

    # Proactive 24h Digest generation
    digest = await client.post("/api/v1/notifications/digest/run", headers=auth_headers(zs_tok))
    assert digest.status_code == 200
    assert "vip_contract.txt" in digest.json()["summary"]


@pytest.mark.asyncio
async def test_multimodal_text_llm_vision_ocr_and_cross_word_semantic_search(client, monkeypatch):
    """Single multimodal text_llm (supports_vision=True) handles BOTH Vision+OCR and cross-word fuzzy search."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    zs_tok, _ = await login_user(client, "zhangsan", "User@123456")

    # Configure ONLY a single text_llm model with supports_vision=True (like deepseek-v4.1-flash-1017)
    m_resp = await client.post(
        "/api/v1/admin/models",
        headers=auth_headers(admin_tok),
        json={
            "provider": "deepseek",
            "base_url": "https://ai.muxllm.com/v1",
            "api_key": "sk-test-key",
            "api_protocol": "openai_chat",
            "model_id": "deepseek-v4.1-flash-1017",
            "model_name": "deepseek-v4.1-flash-1017",
            "capability_slot": "text_llm",
            "supports_vision": True,
            "is_default": True,
        },
    )
    assert m_resp.status_code == 201, m_resp.text
    assert m_resp.json()["supports_vision"] is True

    # Mock ONLY outbound OpenAI-compatible HTTP calls (keep test ASGITransport requests untouched!)
    vision_calls = []
    orig_post = httpx.AsyncClient.post

    async def fake_httpx_post(self, url, *args, **kwargs):
        if not str(url).startswith("https://ai.muxllm.com"):
            return await orig_post(self, url, *args, **kwargs)
        payload = kwargs.get("json") or {}
        msgs = payload.get("messages") or []
        first_content = msgs[0].get("content") if msgs else ""
        if isinstance(first_content, list) and any(p.get("type") == "image_url" for p in first_content):
            vision_calls.append(payload.get("model"))
            reply = (
                '{"description": "蓝色夏季防晒新品促销海报，画面中心有产品瓶身", '
                '"ocr_text": "夏季清凉特惠 全场满299减50 联系客服", '
                '"tags": ["夏季海报", "蓝色风格", "促销图库"]}'
            )
        elif isinstance(first_content, str) and "查询扩展助手" in first_content:
            reply = '["货款", "未结清", "欠款", "账期"]'
        else:
            reply = "# 编译后知识页\n- 已自动收录相关资料内容。"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_httpx_post)

    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")
    cols = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/collections", headers=auth_headers(zs_tok))).json()
    gallery_col = next(c for c in cols if c["name"] == "图库")
    cust_col = next(c for c in cols if c["name"] == "客户资源")

    # 1. Upload an image and verify text_llm automatically acted as Vision+OCR model
    img_buf = io.BytesIO()
    Image.new("RGB", (48, 48), color="navy").save(img_buf, format="PNG")
    img_up = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        data={"collection_id": gallery_col["id"]},
        files={"file": ("summer_promo.png", img_buf.getvalue(), "image/png")},
    )
    assert img_up.status_code == 201
    img_asset_id = img_up.json()["id"]

    ingest_img = await client.post(f"/api/v1/assets/{img_asset_id}/ingest", headers=auth_headers(zs_tok))
    assert ingest_img.status_code == 200
    assert vision_calls == ["deepseek-v4.1-flash-1017"]

    # Asset listing now shows AI vision description, OCR text, and auto tags
    listed = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/assets", headers=auth_headers(zs_tok))).json()
    img_item = next(a for a in listed if a["id"] == img_asset_id)
    assert "夏季海报" in img_item["tags_json"]
    assert "满299减50" in img_item["extracted_metadata_json"]["ocr_text"]

    # Search by OCR text inside the image!
    ocr_search = (
        await client.post("/api/v1/search", headers=auth_headers(zs_tok), json={"query": "满299减50"})
    ).json()
    assert any(h["asset_id"] == img_asset_id for h in ocr_search["hits"])

    # 2. Cross-word semantic fuzzy search without an embedding model
    doc_up = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        data={"collection_id": cust_col["id"]},
        files={"file": ("ar_status.txt", b"Client B still has unpaid balance (huokuan wei jieqing)", "text/plain")},
    )
    # Also test Chinese cross-word match: file says "货款未结清", user searches "应收账款逾期"
    doc_up_zh = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        data={"collection_id": cust_col["id"]},
        files={"file": ("receivables.txt", "华东渠道 货款未结清 跟进记录".encode("utf-8"), "text/plain")},
    )
    assert doc_up.status_code == 201 and doc_up_zh.status_code == 201
    await client.post(f"/api/v1/assets/{doc_up_zh.json()['id']}/ingest", headers=auth_headers(zs_tok))

    semantic_search = (
        await client.post("/api/v1/search", headers=auth_headers(zs_tok), json={"query": "应收账款逾期"})
    ).json()
    assert "未结清" in semantic_search["expanded_terms"]
    assert any(h["asset_id"] == doc_up_zh.json()["id"] for h in semantic_search["hits"])


@pytest.mark.asyncio
async def test_scheme_a_auto_classify_create_collection_vision_compression_and_on_demand_wiki(client, monkeypatch):
    """Verify VLM payload compression (<=1280px while raw stays lossless), AI auto-create collection + tags, and Scheme A Wiki."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    zs_tok, _ = await login_user(client, "zhangsan", "User@123456")

    await client.post(
        "/api/v1/admin/models",
        headers=auth_headers(admin_tok),
        json={
            "provider": "deepseek",
            "base_url": "https://ai.muxllm.com/v1",
            "api_key": "sk-test-key",
            "api_protocol": "openai_chat",
            "model_id": "deepseek-v4.1-flash-1017",
            "model_name": "deepseek-v4.1-flash-1017",
            "capability_slot": "text_llm",
            "supports_vision": True,
            "is_default": True,
        },
    )

    sent_vision_dims = []
    wiki_compile_calls = []
    orig_post = httpx.AsyncClient.post

    async def fake_httpx_post(self, url, *args, **kwargs):
        if not str(url).startswith("https://ai.muxllm.com"):
            return await orig_post(self, url, *args, **kwargs)
        payload = kwargs.get("json") or {}
        msgs = payload.get("messages") or []
        sys_text = msgs[0].get("content") if msgs and isinstance(msgs[0].get("content"), str) else ""
        first_content = msgs[0].get("content") if msgs else ""

        if isinstance(first_content, list) and any(p.get("type") == "image_url" for p in first_content):
            data_url = next(p["image_url"]["url"] for p in first_content if p.get("type") == "image_url")
            header, b64_data = data_url.split(",", 1)
            raw_sent = base64.b64decode(b64_data)
            with Image.open(io.BytesIO(raw_sent)) as im:
                sent_vision_dims.append((im.size, header, len(raw_sent)))
            reply = '{"description": "高清现场展架实拍图", "ocr_text": "2026新品发布会", "tags": ["发布会", "展架图"]}'
        elif "自动分类与打标助手" in sys_text:
            user_msg = msgs[1].get("content", "")
            if "报销" in user_msg or "发票" in user_msg:
                reply = (
                    '{"matched_collection_name": null, "new_collection_name": "财务报销", '
                    '"new_collection_kind": "general", "tags": ["发票", "差旅报销", "财务凭证"], "reason": "识别为差旅报销发票明细"}'
                )
            else:
                reply = (
                    '{"matched_collection_name": "图库", "new_collection_name": null, '
                    '"new_collection_kind": "gallery", "tags": ["发布会现场"], "reason": "高清图片自动归入图库"}'
                )
        elif "知识编译官" in sys_text:
            wiki_compile_calls.append(True)
            reply = "# 财务报销 · 专题知识页\n- 已整理发票金额与差旅明细。"
        else:
            reply = "[]"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_httpx_post)

    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")
    assert zs_personal["auto_compile_wiki"] is False

    # 1. Upload an uncategorized 2400x1600 PNG (noisy/gradient so raw PNG is much larger than compressed JPEG)
    large_img = Image.effect_noise((2400, 1600), 64).convert("RGB")
    raw_buf = io.BytesIO()
    large_img.save(raw_buf, format="PNG")
    raw_png_bytes = raw_buf.getvalue()

    up_img = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        files={"file": ("expo_stage_4k.png", raw_png_bytes, "image/png")},
    )
    assert up_img.status_code == 201
    img_id = up_img.json()["id"]

    ing_img = await client.post(f"/api/v1/assets/{img_id}/ingest", headers=auth_headers(zs_tok))
    assert ing_img.status_code == 200
    ing_img_data = ing_img.json()
    assert ing_img_data["collection_name"] == "图库"
    assert ing_img_data["wiki_compiled"] is False
    assert wiki_compile_calls == []

    # Verify VLM received scaled-down <=1280px JPEG while MinIO retains exact lossless original 2400x1600 PNG
    assert len(sent_vision_dims) == 1
    (vw, vh), v_header, v_len = sent_vision_dims[0]
    assert max(vw, vh) <= 1280
    assert "image/jpeg" in v_header
    assert v_len < len(raw_png_bytes)

    orig_dl = await client.get(f"/api/v1/assets/{img_id}/content?download=true", headers=auth_headers(zs_tok))
    assert orig_dl.status_code == 200
    assert orig_dl.content == raw_png_bytes

    # 2. Upload an uncategorized invoice document -> AI auto-creates "财务报销" sub-collection & extracts tags
    up_doc = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        files={"file": ("travel_invoice.txt", "北京出差交通费与酒店报销发票合计 2680 元".encode("utf-8"), "text/plain")},
    )
    assert up_doc.status_code == 201
    doc_id = up_doc.json()["id"]

    ing_doc = await client.post(f"/api/v1/assets/{doc_id}/ingest", headers=auth_headers(zs_tok))
    assert ing_doc.status_code == 200
    doc_ing_data = ing_doc.json()
    assert doc_ing_data["collection_name"] == "财务报销"
    assert doc_ing_data["auto_created_collection"] is True
    assert "差旅报销" in doc_ing_data["tags"]
    assert doc_ing_data["wiki_compiled"] is False
    assert wiki_compile_calls == []

    # Confirm the newly auto-created collection appears under the drawer's collections
    cols_after = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/collections", headers=auth_headers(zs_tok))).json()
    finance_col = next(c for c in cols_after if c["name"] == "财务报销")
    assert finance_col["custom_schema_json"].get("auto_created") is True

    # Confirm Scheme A skipped Wiki pages so far
    wiki_before = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/wiki", headers=auth_headers(zs_tok))).json()
    assert wiki_before == []

    # 3. Trigger on-demand batch Wiki compilation -> compiles into dedicated per-collection Wiki page!
    batch_wiki = await client.post(f"/api/v1/drawers/{zs_personal['id']}/wiki/compile", headers=auth_headers(zs_tok))
    assert batch_wiki.status_code == 200
    assert batch_wiki.json()["compiled_count"] == 2
    assert len(wiki_compile_calls) == 2

    wiki_after = (await client.get(f"/api/v1/drawers/{zs_personal['id']}/wiki", headers=auth_headers(zs_tok))).json()
    assert any(w["collection_name"] == "财务报销" and "财务报销" in w["title"] for w in wiki_after)

    # Second on-demand compile skips already-cited assets (saves tokens!)
    batch_wiki_2 = await client.post(f"/api/v1/drawers/{zs_personal['id']}/wiki/compile", headers=auth_headers(zs_tok))
    assert batch_wiki_2.status_code == 200
    assert batch_wiki_2.json()["compiled_count"] == 0
    assert batch_wiki_2.json()["skipped_count"] >= 2

    # 4. Manual reclassification updates asset & tags cleanly
    work_col = next(c for c in cols_after if c["name"] == "工作记录")
    patch_res = await client.patch(
        f"/api/v1/assets/{doc_id}",
        headers=auth_headers(zs_tok),
        json={"collection_id": work_col["id"], "tags_json": ["已归档报销"]},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["collection_id"] == work_col["id"]
    assert patch_res.json()["tags_json"] == ["已归档报销"]


@pytest.mark.asyncio
async def test_enterprise_notifications_related_routing_async_queue_and_public_project_drawer(client, db_session_factory, monkeypatch):
    """Verify SuperAdmin public project drawer creation, instant admin notifications, related-user ACL-safe routing, and async webhook delivery."""
    import uuid as _uuid

    from app.services.event_service import process_notification_delivery

    admin_tok, admin_u = await login_user(client, "admin", "Admin@123456")
    _, sub_u = await login_user(client, "subadmin", "SubAdmin@123")
    sub_tok, _ = await login_user(client, "subadmin", "SubAdmin@123")

    # Create two employees: alice3 & bob3
    alice3 = (
        await client.post(
            "/api/v1/org/users",
            headers=auth_headers(admin_tok),
            json={"username": "alice3", "email": "alice3@company.local", "password": "Password123!", "display_name": "Alice3"},
        )
    ).json()
    bob3 = (
        await client.post(
            "/api/v1/org/users",
            headers=auth_headers(admin_tok),
            json={"username": "bob3", "email": "bob3@company.local", "password": "Password123!", "display_name": "Bob3"},
        )
    ).json()
    alice3_tok, _ = await login_user(client, "alice3", "Password123!")
    bob3_tok, _ = await login_user(client, "bob3", "Password123!")

    # Bind external Webhook for admin -> must be queued asynchronously without blocking API latency
    webhook_hits = []
    orig_post = httpx.AsyncClient.post

    async def fake_post(self, url, *args, **kwargs):
        if str(url).startswith("https://hooks.enterprise.local"):
            webhook_hits.append(str(url))
            return httpx.Response(200, json={"ok": True})
        return await orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    await client.post(
        "/api/v1/notifications/endpoints",
        headers=auth_headers(admin_tok),
        json={"channel_type": "webhook", "target_config_json": {"url": "https://hooks.enterprise.local/cb"}},
    )

    # 1. SuperAdmin creates a custom company project drawer with initial_collections & assigned sub_admin & alice3
    pub_create = await client.post(
        "/api/v1/drawers",
        headers=auth_headers(admin_tok),
        json={
            "name": "2026华南智能制造项目库",
            "description": "项目方案与交付资料库",
            "drawer_type": "company_public",
            "visibility_mode": "discoverable",
            "join_policy": "approval_required",
            "governance_mode": "two_tier",
            "publish_policy": "pre_audit",
            "initial_collections": ["项目方案", "交付验收"],
            "sub_admin_ids": [sub_u["id"]],
            "initial_member_ids": [alice3["id"]],
            "initial_member_role": "editor",
        },
    )
    assert pub_create.status_code == 201, pub_create.text
    proj_id = pub_create.json()["id"]

    # Confirm initial_collections created and subadmin sees it as maintainer
    proj_cols = (await client.get(f"/api/v1/drawers/{proj_id}/collections", headers=auth_headers(admin_tok))).json()
    assert {"项目方案", "交付验收"}.issubset({c["name"] for c in proj_cols})
    sub_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(sub_tok))).json()["accessible"]
    assert any(d["id"] == proj_id and d["effective_role"] == "maintainer" for d in sub_drawers)

    # Alice3 received drawer.member_granted unread notification
    a3_summary = (await client.get("/api/v1/notifications/summary", headers=auth_headers(alice3_tok))).json()
    assert a3_summary["unread_count"] >= 1
    assert any(i["event_type"] == "drawer.member_granted" for i in a3_summary["items"])

    # 2. Bob3 requests access -> SuperAdmin sees unread notification + pending_approvals_count immediately & webhook is queued (not blocking API!)
    req_r = await client.post(
        f"/api/v1/drawers/{proj_id}/access-requests",
        headers=auth_headers(bob3_tok),
        json={"requested_role": "editor", "reason": "参与项目交付"},
    )
    assert req_r.status_code == 201

    admin_summary = (await client.get("/api/v1/notifications/summary", headers=auth_headers(admin_tok))).json()
    assert admin_summary["unread_count"] >= 1
    assert admin_summary["pending_approvals_count"] >= 1
    assert any(i["event_type"] == "access.request_created" and "2026华南智能制造项目库" in i["payload_json"]["summary"] for i in admin_summary["items"])

    # External webhook was queued, NOT executed synchronously inside request
    assert webhook_hits == []
    admin_deliveries = (await client.get("/api/v1/notifications/deliveries", headers=auth_headers(admin_tok))).json()
    queued_wh = next(d for d in admin_deliveries if d["channel"] == "webhook" and d["event_type"] == "access.request_created")
    assert queued_wh["delivery_status"] == "queued"

    # Simulate worker async dispatch -> delivers queued webhook cleanly
    from sqlalchemy import select as _select
    from app.models.audit import UserNotificationEndpoint as _Endpoint

    async with db_session_factory() as db:
        ep = (await db.execute(_select(_Endpoint).where(_Endpoint.user_id == _uuid.UUID(admin_u["id"])))).scalar_one()
        w_res = await process_notification_delivery(
            db,
            delivery_id=_uuid.UUID(queued_wh["id"]),
            endpoint_id=ep.id,
            payload=queued_wh["payload_json"],
        )
        assert w_res["status"] == "delivered"
    assert len(webhook_hits) == 1

    # Mark read clears unread count cleanly
    mark_res = await client.post("/api/v1/notifications/read", headers=auth_headers(admin_tok), json={"mark_all": True})
    assert mark_res.status_code == 200
    admin_after_read = (await client.get("/api/v1/notifications/summary", headers=auth_headers(admin_tok))).json()
    assert admin_after_read["unread_count"] == 0

    # 3. Collaborator & origin-author related-to-me notifications + fail-closed revocation check
    collab = (
        await client.post(
            "/api/v1/drawers",
            headers=auth_headers(alice3_tok),
            json={
                "name": "AliceBob协同库",
                "drawer_type": "collab",
                "carve_quota_mb": 200,
                "initial_member_ids": [bob3["id"]],
                "initial_member_role": "editor",
            },
        )
    ).json()

    up = (
        await client.post(
            f"/api/v1/drawers/{collab['id']}/assets",
            headers=auth_headers(alice3_tok),
            files={"file": ("collab_spec.txt", b"initial spec", "text/plain")},
        )
    ).json()
    # Mark Bob3's prior notifications read first
    await client.post("/api/v1/notifications/read", headers=auth_headers(bob3_tok), json={"mark_all": True})

    # Alice3 reclassifies/tags asset -> Bob3 gets asset.updated immediately!
    work_col = next(
        c
        for c in (await client.get(f"/api/v1/drawers/{collab['id']}/collections", headers=auth_headers(alice3_tok))).json()
        if c["name"] == "工作记录"
    )
    await client.patch(
        f"/api/v1/assets/{up['id']}",
        headers=auth_headers(alice3_tok),
        json={"collection_id": work_col["id"], "tags_json": ["协作变更"]},
    )
    bob_after_edit = (await client.get("/api/v1/notifications/summary", headers=auth_headers(bob3_tok))).json()
    assert bob_after_edit["unread_count"] >= 1
    assert any(i["event_type"] == "asset.updated" for i in bob_after_edit["items"])

    # Alice3 compiles Wiki once and edits Wiki -> Bob3 gets wiki.updated!
    await client.post(f"/api/v1/assets/{up['id']}/ingest?compile_wiki=true", headers=auth_headers(alice3_tok))
    wiki_list = (await client.get(f"/api/v1/drawers/{collab['id']}/wiki", headers=auth_headers(alice3_tok))).json()
    target_page = next(w for w in wiki_list if w["page_type"] not in ("index", "log"))
    await client.put(
        f"/api/v1/wiki/pages/{target_page['id']}",
        headers=auth_headers(alice3_tok),
        json={"content_md": "# 协同修订正文\n- 已确认方案", "change_summary": "更新确认结论"},
    )
    bob_after_wiki = (await client.get("/api/v1/notifications/summary", headers=auth_headers(bob3_tok))).json()
    assert any(i["event_type"] == "wiki.updated" for i in bob_after_wiki["items"])

    # Alice3 kicks Bob3 -> subsequent edits in collab MUST NOT notify Bob3 (Fail-Closed!)
    grants = (await client.get(f"/api/v1/drawers/{collab['id']}/grants", headers=auth_headers(alice3_tok))).json()
    bob_grant_id = next(g["id"] for g in grants if g["subject_id"] == bob3["id"])
    await client.delete(f"/api/v1/drawers/{collab['id']}/grants/{bob_grant_id}", headers=auth_headers(alice3_tok))
    await client.post("/api/v1/notifications/read", headers=auth_headers(bob3_tok), json={"mark_all": True})

    await client.patch(
        f"/api/v1/assets/{up['id']}",
        headers=auth_headers(alice3_tok),
        json={"tags_json": ["踢除后保密变更"]},
    )
    bob_after_kick = (await client.get("/api/v1/notifications/summary", headers=auth_headers(bob3_tok))).json()
    assert bob_after_kick["unread_count"] == 0


@pytest.mark.asyncio
async def test_promote_dedup_upgrade_ai_cache_and_cross_drawer_wiki_refs(client, monkeypatch):
    """Verify duplicate promote blocking, same-origin upgrade to v2, zero-cost AI cache inheritance, and ACL-safe Wiki hints."""
    admin_tok, _ = await login_user(client, "admin", "Admin@123456")
    zs_tok, _ = await login_user(client, "zhangsan", "User@123456")

    await client.post(
        "/api/v1/admin/models",
        headers=auth_headers(admin_tok),
        json={
            "provider": "deepseek",
            "base_url": "https://ai.muxllm.com/v1",
            "api_key": "sk-test-key",
            "api_protocol": "openai_chat",
            "model_id": "deepseek-v4.1-flash-1017",
            "model_name": "deepseek-v4.1-flash-1017",
            "capability_slot": "text_llm",
            "supports_vision": True,
            "is_default": True,
        },
    )

    vlm_count = []
    orig_post = httpx.AsyncClient.post

    async def fake_post(self, url, *args, **kwargs):
        if not str(url).startswith("https://ai.muxllm.com"):
            return await orig_post(self, url, *args, **kwargs)
        payload = kwargs.get("json") or {}
        msgs = payload.get("messages") or []
        first_content = msgs[0].get("content") if msgs else ""
        if isinstance(first_content, list) and any(p.get("type") == "image_url" for p in first_content):
            vlm_count.append(1)
            reply = '{"description": "产品外观实拍图", "ocr_text": "SN-2026", "tags": ["实拍", "产品图"]}'
        elif isinstance(first_content, str) and "知识编译官" in first_content:
            reply = "# 知识专题页\n- 收录产品外观实拍图。"
        else:
            reply = '{"matched_collection_name": "图库", "new_collection_name": null, "new_collection_kind": "gallery", "tags": ["实拍"], "reason": "图库素材"}'
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    # Admin gets open public drawer ("公司公共图库与制度库") & VIP controlled drawer ("核心客户资源大抽屉")
    admin_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(admin_tok))).json()["accessible"]
    open_pub = next(d for d in admin_drawers if "公共图库" in d["name"])
    vip_pub = next(d for d in admin_drawers if "核心客户" in d["name"])
    zs_drawers = (await client.get("/api/v1/drawers", headers=auth_headers(zs_tok))).json()["accessible"]
    zs_personal = next(d for d in zs_drawers if d["drawer_type"] == "personal")

    # 1. Zhangsan uploads an image to his personal drawer -> VLM runs ONCE & Wiki compiled in personal drawer
    img_buf = io.BytesIO()
    Image.new("RGB", (64, 64), color="teal").save(img_buf, format="PNG")
    up = await client.post(
        f"/api/v1/drawers/{zs_personal['id']}/assets",
        headers=auth_headers(zs_tok),
        files={"file": ("product_shot.png", img_buf.getvalue(), "image/png")},
    )
    assert up.status_code == 201
    p_asset_id = up.json()["id"]
    await client.post(f"/api/v1/assets/{p_asset_id}/ingest?compile_wiki=true", headers=auth_headers(zs_tok))
    assert len(vlm_count) == 1

    # Grant zhangsan upload rights on open_pub so he can promote there
    _, zs_user = await login_user(client, "zhangsan", "User@123456")
    await client.post(
        f"/api/v1/drawers/{open_pub['id']}/grants",
        headers=auth_headers(admin_tok),
        json={"subject_type": "user", "subject_id": zs_user["id"], "role": "editor"},
    )
    pub_cols = (await client.get(f"/api/v1/drawers/{open_pub['id']}/collections", headers=auth_headers(admin_tok))).json()
    pub_gallery = next(c for c in pub_cols if c["name"] == "图库")

    # 2. First promote personal -> open_pub: inherits VLM cache (vlm_count stays 1!)
    prom1 = await client.post(
        f"/api/v1/assets/{p_asset_id}/promote",
        headers=auth_headers(zs_tok),
        json={"target_drawer_id": open_pub["id"], "target_collection_id": pub_gallery["id"]},
    )
    assert prom1.status_code == 201, prom1.text
    open_asset_id = prom1.json()["id"]
    assert prom1.json()["extracted_metadata_json"].get("inherited_ai_cache") is True
    await client.post(f"/api/v1/assets/{open_asset_id}/ingest?compile_wiki=true", headers=auth_headers(admin_tok))
    assert len(vlm_count) == 1  # Zero duplicate VLM call!

    # 3. Duplicate promote check & HTTP 409 block (both forward A->B again and reverse B->A!)
    chk_dup = (
        await client.get(f"/api/v1/assets/{p_asset_id}/promote-check?target_drawer_id={open_pub['id']}", headers=auth_headers(zs_tok))
    ).json()
    assert chk_dup["status"] == "identical_exists"

    dup_attempt = await client.post(
        f"/api/v1/assets/{p_asset_id}/promote",
        headers=auth_headers(zs_tok),
        json={"target_drawer_id": open_pub["id"], "target_collection_id": pub_gallery["id"]},
    )
    assert dup_attempt.status_code == 409

    # Reverse promote attempt from open_pub back to zs_personal is ALSO blocked cleanly!
    rev_dup = await client.post(
        f"/api/v1/assets/{open_asset_id}/promote",
        headers=auth_headers(zs_tok),
        json={"target_drawer_id": zs_personal["id"]},
    )
    assert rev_dup.status_code == 409

    # Reclassify on promote when user picked a different collection
    pub_work = next(c for c in pub_cols if c["name"] == "工作记录")
    reclass = await client.post(
        f"/api/v1/assets/{p_asset_id}/promote",
        headers=auth_headers(zs_tok),
        json={"target_drawer_id": open_pub["id"], "target_collection_id": pub_work["id"], "conflict_strategy": "reclassify_if_identical"},
    )
    assert reclass.status_code == 201
    assert reclass.json()["id"] == open_asset_id
    assert reclass.json()["collection_id"] == pub_work["id"]

    # 4. Update source image to v2 -> promote upgrades open_asset_id to v2 in-place (NO second card!)
    img_buf2 = io.BytesIO()
    Image.new("RGB", (64, 64), color="purple").save(img_buf2, format="PNG")
    await client.post(
        f"/api/v1/assets/{p_asset_id}/versions",
        headers=auth_headers(zs_tok),
        files={"file": ("product_shot.png", img_buf2.getvalue(), "image/png")},
        data={"commit_message": "新版产品图"},
    )
    chk_upg = (
        await client.get(f"/api/v1/assets/{p_asset_id}/promote-check?target_drawer_id={open_pub['id']}", headers=auth_headers(zs_tok))
    ).json()
    assert chk_upg["status"] == "origin_upgradeable"

    prom_upg = await client.post(
        f"/api/v1/assets/{p_asset_id}/promote",
        headers=auth_headers(zs_tok),
        json={"target_drawer_id": open_pub["id"], "target_collection_id": pub_work["id"], "commit_message": "推送新版 v2"},
    )
    assert prom_upg.status_code == 201
    assert prom_upg.json()["id"] == open_asset_id
    assert prom_upg.json()["current_version_num"] == 2

    open_assets = (await client.get(f"/api/v1/drawers/{open_pub['id']}/assets", headers=auth_headers(admin_tok))).json()
    assert sum(1 for a in open_assets if a["title"] == "product_shot.png") == 1

    # 5. Admin promotes open_asset -> vip_pub (VIP has NO Wiki compiled, yet Admin sees cross-drawer Wiki hint to open_pub + personal? No personal!)
    vip_cols = (await client.get(f"/api/v1/drawers/{vip_pub['id']}/collections", headers=auth_headers(admin_tok))).json()
    vip_work = next(c for c in vip_cols if c["name"] == "工作记录")
    vip_prom = await client.post(
        f"/api/v1/assets/{open_asset_id}/promote",
        headers=auth_headers(admin_tok),
        json={"target_drawer_id": vip_pub["id"], "target_collection_id": vip_work["id"]},
    )
    assert vip_prom.status_code == 201

    # Admin can view open_pub's Wiki (so open_pub appears in related_wiki_refs), but NOT zhangsan's private personal drawer!
    vip_assets_admin = (await client.get(f"/api/v1/drawers/{vip_pub['id']}/assets", headers=auth_headers(admin_tok))).json()
    vip_item = next(a for a in vip_assets_admin if a["id"] == vip_prom.json()["id"])
    ref_drawer_ids = {r["drawer_id"] for r in vip_item["related_wiki_refs"]}
    assert open_pub["id"] in ref_drawer_ids
    assert zs_personal["id"] not in ref_drawer_ids  # Privacy boundary strictly preserved!
