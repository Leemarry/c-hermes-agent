"""Agent persona workshop: CRUD, lifecycle, isolation, authorization and audit."""

from uuid import UUID, uuid4

from sqlalchemy import select

from app.models import AgentPersona, AuditLog, Drawer
from test_phase1_invariants import auth_headers, login_user

PREFIX = "/api/v1/stewards"
PERSONA_KEYS = {
    "id",
    "name",
    "owner_scope",
    "owner_user_id",
    "avatar",
    "role_preset",
    "system_prompt",
    "bound_skill_ids_json",
    "preferred_model_id",
    "default_drawer_ids_json",
    "allowed_extension_slots_json",
    "status",
}


async def _token(client, web, name="persona-agent"):
    response = await client.post(
        "/api/v1/agents/tokens",
        headers=auth_headers(web),
        json={"name": name, "agent_type": "hermes"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _public_drawer_id(db_session_factory):
    async with db_session_factory() as db:
        drawers = (await db.scalars(select(Drawer))).all()
    return next(d.id for d in drawers if d.visibility_mode == "org_open")


def _mount_body(persona_id, token_id, **overrides):
    body = {
        "name": "角色工坊挂载",
        "mount_scope": "org_group",
        "runtime_type": "hermes",
        "persona_id": persona_id,
        "service_agent_token_id": token_id,
        "allowed_scopes_json": ["file:read"],
        "allowed_extension_slots_json": [],
        "status": "disabled",
    }
    body.update(overrides)
    return body


def _update_from_persona(persona, **overrides):
    body = {
        "name": persona["name"],
        "avatar": persona["avatar"],
        "role_preset": persona["role_preset"],
        "system_prompt": persona["system_prompt"],
        "bound_skill_ids_json": list(persona["bound_skill_ids_json"]),
        "preferred_model_id": persona["preferred_model_id"],
        "default_drawer_ids_json": list(persona["default_drawer_ids_json"]),
        "allowed_extension_slots_json": list(persona["allowed_extension_slots_json"]),
        "status": persona["status"],
    }
    body.update(overrides)
    return body


async def test_org_persona_workshop_crud_status_delete_audit_and_mount_checks(
    client, db_session_factory
):
    admin_web, admin = await login_user(client, "admin", "Admin@123456")
    admin_uid = UUID(admin["id"])
    public_id = await _public_drawer_id(db_session_factory)

    assert (await client.get(f"{PREFIX}/personas", headers=auth_headers(admin_web))).json() == []

    for body, expected in [
        ({"name": "坏预设", "owner_scope": "org_shared", "role_preset": "wizard"}, 422),
        (
            {"name": "带状态创建", "owner_scope": "org_shared", "status": "disabled"},
            422,
        ),
        (
            {
                "name": "未知模型",
                "owner_scope": "org_shared",
                "preferred_model_id": str(uuid4()),
            },
            404,
        ),
        (
            {
                "name": "未知抽屉",
                "owner_scope": "org_shared",
                "default_drawer_ids_json": [str(uuid4())],
            },
            404,
        ),
    ]:
        resp = await client.post(
            f"{PREFIX}/personas", headers=auth_headers(admin_web), json=body
        )
        assert resp.status_code == expected, (body, resp.text)

    custom_resp = await client.post(
        f"{PREFIX}/personas",
        headers=auth_headers(admin_web),
        json={
            "name": "  自定义研究角色  ",
            "owner_scope": "org_shared",
            "role_preset": "custom",
            "system_prompt": "先给出证据再下结论",
            "bound_skill_ids_json": ["research"],
            "default_drawer_ids_json": [str(public_id)],
            "allowed_extension_slots_json": ["shell"],
        },
    )
    assert custom_resp.status_code == 201, custom_resp.text
    custom = custom_resp.json()
    assert set(custom) == PERSONA_KEYS
    assert custom["name"] == "自定义研究角色"
    assert custom["owner_scope"] == "org_shared" and custom["owner_user_id"] is None
    assert custom["status"] == "active" and custom["default_drawer_ids_json"] == [str(public_id)]
    assert custom["allowed_extension_slots_json"] == ["shell"]

    preset_resp = await client.post(
        f"{PREFIX}/personas",
        headers=auth_headers(admin_web),
        json={"name": "产品预设角色", "owner_scope": "org_shared", "role_preset": "pm"},
    )
    assert preset_resp.status_code == 201, preset_resp.text
    preset = preset_resp.json()

    listed = (await client.get(f"{PREFIX}/personas", headers=auth_headers(admin_web))).json()
    assert {p["id"] for p in listed} == {custom["id"], preset["id"]}
    assert all(p["status"] == "active" for p in listed)

    # PUT fully replaces content and lifecycle; forbidden owner/id fields are rejected.
    for forbidden in (
        {"owner_scope": "org_shared"},
        {"owner_user_id": None},
        {"id": str(uuid4())},
        {"deleted_at": None},
    ):
        resp = await client.put(
            f"{PREFIX}/personas/{preset['id']}",
            headers=auth_headers(admin_web),
            json=_update_from_persona(preset, **forbidden),
        )
        assert resp.status_code == 422, resp.text
    switched = await client.put(
        f"{PREFIX}/personas/{preset['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(preset, name="产品设计角色", role_preset="designer", status="disabled"),
    )
    assert switched.status_code == 200, switched.text
    switched_json = switched.json()
    assert switched_json["name"] == "产品设计角色"
    assert switched_json["role_preset"] == "designer"
    assert switched_json["status"] == "disabled"
    assert switched_json["system_prompt"] == "" and switched_json["default_drawer_ids_json"] == []

    # Disabled rows remain listed for the admin workshop.
    listed = (await client.get(f"{PREFIX}/personas", headers=auth_headers(admin_web))).json()
    by_id = {p["id"]: p for p in listed}
    assert by_id[preset["id"]]["status"] == "disabled"
    assert by_id[custom["id"]]["status"] == "active"

    # Missing/personal personas are 404 on admin update/delete; disabled cannot bind mounts.
    assert (
        await client.put(
            f"{PREFIX}/personas/{uuid4()}",
            headers=auth_headers(admin_web),
            json=_update_from_persona(custom),
        )
    ).status_code == 404
    assert (
        await client.delete(f"{PREFIX}/personas/{uuid4()}", headers=auth_headers(admin_web))
    ).status_code == 404

    token = await _token(client, admin_web, "lifecycle")
    disabled_mount = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(preset["id"], token["id"]),
    )
    assert disabled_mount.status_code == 403, disabled_mount.text
    assert "停用" in disabled_mount.json()["detail"]

    active_mount_resp = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(custom["id"], token["id"]),
    )
    assert active_mount_resp.status_code == 201, active_mount_resp.text
    active_mount = active_mount_resp.json()
    update_to_disabled = await client.put(
        f"{PREFIX}/mounts/{active_mount['id']}",
        headers=auth_headers(admin_web),
        json=_mount_body(preset["id"], token["id"], status="disabled"),
    )
    assert update_to_disabled.status_code == 403, update_to_disabled.text

    # Re-enable and bind, then export succeeds; deleting the bound persona fails closed.
    reenabled = await client.put(
        f"{PREFIX}/personas/{preset['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(switched_json, status="active"),
    )
    assert reenabled.status_code == 200 and reenabled.json()["status"] == "active"
    new_token = await _token(client, admin_web, "bound-export")
    bound_resp = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(preset["id"], new_token["id"], status="active"),
    )
    assert bound_resp.status_code == 201, bound_resp.text
    bound_mount = bound_resp.json()
    assert (
        await client.post(
            f"{PREFIX}/mounts/{bound_mount['id']}/export",
            headers=auth_headers(admin_web),
        )
    ).status_code == 200

    deleted = await client.delete(
        f"{PREFIX}/personas/{preset['id']}", headers=auth_headers(admin_web)
    )
    assert deleted.status_code == 204
    after = (await client.get(f"{PREFIX}/personas", headers=auth_headers(admin_web))).json()
    assert preset["id"] not in {p["id"] for p in after}
    assert (
        await client.put(
            f"{PREFIX}/personas/{preset['id']}",
            headers=auth_headers(admin_web),
            json=_update_from_persona(reenabled.json()),
        )
    ).status_code == 404
    assert (
        await client.delete(f"{PREFIX}/personas/{preset['id']}", headers=auth_headers(admin_web))
    ).status_code == 404
    async with db_session_factory() as db:
        row = await db.get(AgentPersona, UUID(preset["id"]))
        assert row is not None and row.status == "disabled" and row.deleted_at is not None
    deleted_mount = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(preset["id"], token["id"]),
    )
    assert deleted_mount.status_code == 404, deleted_mount.text
    export_after_delete = await client.post(
        f"{PREFIX}/mounts/{bound_mount['id']}/export",
        headers=auth_headers(admin_web),
    )
    assert export_after_delete.status_code == 403, export_after_delete.text
    assert "停用或已删除" in export_after_delete.json()["detail"]

    # Disabling an active role also blocks new/updated mounts and bound mount export.
    disabled_again = await client.put(
        f"{PREFIX}/personas/{custom['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(custom, status="disabled"),
    )
    assert disabled_again.status_code == 200
    other_token = await _token(client, admin_web, "export-disabled")
    blocked_mount = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(custom["id"], other_token["id"]),
    )
    assert blocked_mount.status_code == 403
    reenabled_custom = await client.put(
        f"{PREFIX}/personas/{custom['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(disabled_again.json(), status="active"),
    )
    assert reenabled_custom.status_code == 200
    bound_export = await client.post(
        f"{PREFIX}/mounts",
        headers=auth_headers(admin_web),
        json=_mount_body(custom["id"], other_token["id"]),
    )
    assert bound_export.status_code == 201, bound_export.text
    re_disabled = await client.put(
        f"{PREFIX}/personas/{custom['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(reenabled_custom.json(), status="disabled"),
    )
    assert re_disabled.status_code == 200
    assert (
        await client.post(
            f"{PREFIX}/mounts/{bound_export.json()['id']}/export",
            headers=auth_headers(admin_web),
        )
    ).status_code == 403

    async with db_session_factory() as db:
        logs = (
            await db.scalars(
                select(AuditLog).where(AuditLog.target_type == "agent_persona")
            )
        ).all()
    actions = {log.action for log in logs}
    assert {
        "steward.persona_create",
        "steward.persona_update",
        "steward.persona_delete",
    } <= actions
    assert all(log.actor_user_id == admin_uid and log.auth_mode == "web_session" for log in logs)
    create_logs = [log for log in logs if log.action == "steward.persona_create"]
    custom_create = next(log for log in create_logs if str(log.target_id) == custom["id"])
    assert custom_create.detail_json["owner_scope"] == "org_shared"
    assert custom_create.detail_json["owner_user_id"] is None
    assert custom_create.detail_json["role_preset"] == "custom"
    assert custom_create.detail_json["default_drawer_ids"] == [str(public_id)]
    assert custom_create.detail_json["status"] == "active"
    delete_log = next(
        log
        for log in logs
        if log.action == "steward.persona_delete" and str(log.target_id) == preset["id"]
    )
    assert delete_log.detail_json["deleted"] is True
    assert delete_log.detail_json["status"] == "disabled"
    assert {str(log.target_id) for log in logs} >= {custom["id"], preset["id"]}


async def test_personal_persona_isolation_authorized_read_and_agent_write_denied(
    client, db_session_factory
):
    admin_web, admin = await login_user(client, "admin", "Admin@123456")
    sub_web, sub = await login_user(client, "subadmin", "SubAdmin@123")
    zhang_web, zhang = await login_user(client, "zhangsan", "User@123456")
    zhang_uid = UUID(zhang["id"])

    org_resp = await client.post(
        f"{PREFIX}/personas",
        headers=auth_headers(admin_web),
        json={"name": "组织活跃角色", "owner_scope": "org_shared", "role_preset": "analyst"},
    )
    assert org_resp.status_code == 201
    org_persona = org_resp.json()
    disabled_org_resp = await client.post(
        f"{PREFIX}/personas",
        headers=auth_headers(admin_web),
        json={"name": "组织停用角色", "owner_scope": "org_shared", "role_preset": "pm"},
    )
    disabled_org = disabled_org_resp.json()
    await client.put(
        f"{PREFIX}/personas/{disabled_org['id']}",
        headers=auth_headers(admin_web),
        json=_update_from_persona(disabled_org, status="disabled"),
    )

    # Personal create rejects owner spoofing and status injection; refs are validated.
    for body, expected in [
        ({"name": "伪造属主", "owner_user_id": str(zhang_uid)}, 422),
        ({"name": "伪造范围", "owner_scope": "org_shared"}, 422),
        ({"name": "注入状态", "status": "disabled"}, 422),
        ({"name": "未知模型", "preferred_model_id": str(uuid4())}, 404),
        ({"name": "未知抽屉", "default_drawer_ids_json": [str(uuid4())]}, 404),
    ]:
        resp = await client.post(
            f"{PREFIX}/personas/mine", headers=auth_headers(zhang_web), json=body
        )
        assert resp.status_code == expected, (body, resp.text)

    mine_resp = await client.post(
        f"{PREFIX}/personas/mine",
        headers=auth_headers(zhang_web),
        json={"name": "张三自定义角色", "role_preset": "custom", "system_prompt": "我的助手"},
    )
    assert mine_resp.status_code == 201, mine_resp.text
    mine = mine_resp.json()
    assert mine["owner_scope"] == "user_personal"
    assert mine["owner_user_id"] == str(zhang_uid)
    assert mine["status"] == "active"

    admin_mine = await client.post(
        f"{PREFIX}/personas/mine",
        headers=auth_headers(admin_web),
        json={"name": "总监管个人角色", "role_preset": "default"},
    )
    assert admin_mine.status_code == 201
    admin_personal = admin_mine.json()

    zhang_mine = (
        await client.get(f"{PREFIX}/personas/mine", headers=auth_headers(zhang_web))
    ).json()
    assert [p["id"] for p in zhang_mine] == [mine["id"]]
    admin_mine_list = (
        await client.get(f"{PREFIX}/personas/mine", headers=auth_headers(admin_web))
    ).json()
    assert [p["id"] for p in admin_mine_list] == [admin_personal["id"]]
    assert (
        await client.get(f"{PREFIX}/personas/mine", headers=auth_headers(sub_web))
    ).json() == []

    # Admin management list excludes every personal persona; personal endpoint hides others.
    org_list = (await client.get(f"{PREFIX}/personas", headers=auth_headers(admin_web))).json()
    assert {p["id"] for p in org_list} == {org_persona["id"], disabled_org["id"]}
    for path, method, body in [
        ("/personas/{id}", "PUT", _update_from_persona(mine)),
        ("/personas/{id}", "DELETE", None),
    ]:
        resp = await client.request(
            method,
            f"{PREFIX}{path.format(id=mine['id'])}",
            headers=auth_headers(admin_web),
            json=body,
        )
        assert resp.status_code == 404, resp.text
    for path, method, body in [
        ("/personas/mine/{id}", "PUT", _update_from_persona(mine)),
        ("/personas/mine/{id}", "DELETE", None),
    ]:
        for attacker in (sub_web, admin_web):
            resp = await client.request(
                method,
                f"{PREFIX}{path.format(id=mine['id'])}",
                headers=auth_headers(attacker),
                json=body,
            )
            assert resp.status_code == 404, resp.text
    org_via_mine = await client.put(
        f"{PREFIX}/personas/mine/{org_persona['id']}",
        headers=auth_headers(zhang_web),
        json=_update_from_persona(org_persona),
    )
    assert org_via_mine.status_code == 404

    # Authorized read: web users see active org roles + only their own active personal roles.
    zhang_authorized = (
        await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(zhang_web))
    ).json()
    assert {p["id"] for p in zhang_authorized} == {org_persona["id"], mine["id"]}
    sub_authorized = (
        await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(sub_web))
    ).json()
    assert [p["id"] for p in sub_authorized] == [org_persona["id"]]
    admin_authorized = (
        await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(admin_web))
    ).json()
    assert {p["id"] for p in admin_authorized} == {org_persona["id"], admin_personal["id"]}

    # Disable own personal role: hidden from authorized read, still listed in mine.
    disabled_mine = await client.put(
        f"{PREFIX}/personas/mine/{mine['id']}",
        headers=auth_headers(zhang_web),
        json=_update_from_persona(mine, name="张三停用角色", status="disabled"),
    )
    assert disabled_mine.status_code == 200, disabled_mine.text
    assert disabled_mine.json()["name"] == "张三停用角色"
    assert disabled_mine.json()["status"] == "disabled"
    zhang_authorized = (
        await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(zhang_web))
    ).json()
    assert [p["id"] for p in zhang_authorized] == [org_persona["id"]]
    mines = (
        await client.get(f"{PREFIX}/personas/mine", headers=auth_headers(zhang_web))
    ).json()
    assert mines[0]["status"] == "disabled"
    reactivated = await client.put(
        f"{PREFIX}/personas/mine/{mine['id']}",
        headers=auth_headers(zhang_web),
        json=_update_from_persona(disabled_mine.json(), status="active"),
    )
    assert reactivated.status_code == 200
    assert mine["id"] in {
        p["id"]
        for p in (
            await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(zhang_web))
        ).json()
    }

    # Agent Token read sees only active authorized roles and can never mutate.
    agent = await _token(client, zhang_web, "zhang-agent")
    agent_authorized = await client.get(
        f"{PREFIX}/personas/authorized", headers=auth_headers(agent["raw_token"])
    )
    assert agent_authorized.status_code == 200, agent_authorized.text
    assert {p["id"] for p in agent_authorized.json()} == {org_persona["id"], mine["id"]}
    for method, path, body in [
        ("GET", f"{PREFIX}/personas", None),
        ("GET", f"{PREFIX}/personas/mine", None),
        ("POST", f"{PREFIX}/personas", {"name": "X", "owner_scope": "org_shared"}),
        ("PUT", f"{PREFIX}/personas/{org_persona['id']}", _update_from_persona(org_persona)),
        ("DELETE", f"{PREFIX}/personas/{org_persona['id']}", None),
        ("POST", f"{PREFIX}/personas/mine", {"name": "X"}),
        ("PUT", f"{PREFIX}/personas/mine/{mine['id']}", _update_from_persona(mine)),
        ("DELETE", f"{PREFIX}/personas/mine/{mine['id']}", None),
    ]:
        resp = await client.request(
            method, path, headers=auth_headers(agent["raw_token"]), json=body
        )
        assert resp.status_code == 403, (method, path, resp.text)

    # Soft-delete own personal role.
    deleted = await client.delete(
        f"{PREFIX}/personas/mine/{mine['id']}", headers=auth_headers(zhang_web)
    )
    assert deleted.status_code == 204
    assert (
        await client.get(f"{PREFIX}/personas/mine", headers=auth_headers(zhang_web))
    ).json() == []
    assert {
        p["id"]
        for p in (
            await client.get(f"{PREFIX}/personas/authorized", headers=auth_headers(zhang_web))
        ).json()
    } == {org_persona["id"]}
    assert (
        await client.get(
            f"{PREFIX}/personas/authorized", headers=auth_headers(agent["raw_token"])
        )
    ).json()[0]["id"] == org_persona["id"]
    assert (
        await client.delete(
            f"{PREFIX}/personas/mine/{mine['id']}", headers=auth_headers(zhang_web)
        )
    ).status_code == 404
    assert (
        await client.put(
            f"{PREFIX}/personas/mine/{mine['id']}",
            headers=auth_headers(zhang_web),
            json=_update_from_persona(reactivated.json()),
        )
    ).status_code == 404
    async with db_session_factory() as db:
        row = await db.get(AgentPersona, UUID(mine["id"]))
        assert row is not None and row.deleted_at is not None and row.status == "disabled"

    async with db_session_factory() as db:
        logs = (
            await db.scalars(
                select(AuditLog).where(AuditLog.target_type == "agent_persona")
            )
        ).all()
    personal_logs = [
        log
        for log in logs
        if log.detail_json and log.detail_json.get("owner_scope") == "user_personal"
    ]
    zhang_logs = [log for log in personal_logs if log.actor_user_id == zhang_uid]
    assert {log.action for log in zhang_logs} == {
        "steward.persona_create",
        "steward.persona_update",
        "steward.persona_delete",
    }
    assert all(
        log.auth_mode == "web_session" and log.detail_json["owner_user_id"] == str(zhang_uid)
        for log in zhang_logs
    )
    admin_personal_logs = [
        log
        for log in personal_logs
        if log.detail_json.get("owner_user_id") == admin["id"]
    ]
    assert admin_personal_logs and all(log.actor_user_id == UUID(admin["id"]) for log in admin_personal_logs)
