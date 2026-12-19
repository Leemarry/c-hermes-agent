"""Runtime model proxy tests: auth, key isolation, protocols, tools and audit."""

import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select

from app.api.routes import models_admin
from app.core.security import encrypt_secret
from app.core.tenant import DEFAULT_TENANT_ID, tenant_scope
from app.models import (
    AgentAssignment,
    AgentPersona,
    AiModelProvider,
    AuditLog,
    ChannelBinding,
    Drawer,
    StewardMount,
    Tenant,
)
from app.services import steward_runtime_service as runtime_service
from test_phase1_invariants import auth_headers, login_user

RUNTIME = "/api/v1/stewards/runtime/chat"
SECRET_POOL = "sk-pool-secret-runtime-123456"
SECRET_PRIVATE = "sk-private-secret-runtime-654321"
SECRET_PRIVATE_2 = "sk-private-secret-runtime-999999"


class FakeResponse:
    def __init__(self, status_code=200, data=None, *, text=None, json_error=False):
        self.status_code = status_code
        self._data = data
        self.text = text if text is not None else json.dumps(data or {})
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("not json")
        return self._data


class FakeUpstream:
    def __init__(self):
        self.requests = []
        self.handler = None
        self.client_kwargs = None

    def install(self, monkeypatch, module=None):
        fake = self

        class FakeClient:
            def __init__(self, *args, **kwargs):
                fake.client_kwargs = kwargs

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def post(self, url, headers=None, json=None):
                snapshot = {
                    "url": url,
                    "headers": dict(headers or {}),
                    "json": json,
                }
                fake.requests.append(snapshot)
                assert fake.handler is not None
                result = fake.handler(url, dict(headers or {}), json)
                if isinstance(result, BaseException):
                    raise result
                return result

        target = module or runtime_service
        monkeypatch.setattr(target.httpx, "AsyncClient", FakeClient)
        return self


def chat_reply(content="", tool_calls=None, status=200):
    message = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return FakeResponse(status, {"choices": [{"message": message}]})


def responses_reply(content="", tool_calls=None, status=200):
    output = []
    if content:
        output.append(
            {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": content}],
            }
        )
    for call in tool_calls or []:
        output.append(call)
    return FakeResponse(status, {"output": output})


def tool_def(name, *, description="client tool", parameters=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": parameters
            or {"type": "object", "properties": {"query": {"type": "string"}}},
        },
    }


def payload_for(s, *, content="hello", messages=None, tools=None):
    body = {"context": dict(s.ctx), "messages": messages or [{"role": "user", "content": content}]}
    if tools is not None:
        body["tools"] = tools
    return body


async def runtime_call(client, s, body, *, headers=None):
    return await client.post(
        RUNTIME,
        headers=headers if headers is not None else auth_headers(s.token),
        json=body,
    )


async def grant_scopes(client, s):
    grants = [
        {"scope_key": "kb:search", "is_enabled": True},
        {"scope_key": "file:read", "is_enabled": True},
    ]
    resp = await client.put(
        f"/api/v1/agents/tokens/{s.token_id}/delegations",
        headers=auth_headers(s.web),
        json={"confirmed_in_web": True, "grants": grants},
    )
    assert resp.status_code == 200, resp.text


@pytest.fixture
async def runtime_env(client, db_session_factory):
    async def create(
        *,
        provider=True,
        api_protocol="openai_chat",
        pool_base_url="http://mock-pool/v1",
        pool_key=SECRET_POOL,
        pool_model="mock-model",
        extra_public=False,
    ):
        web, user = await login_user(client, "admin", "Admin@123456")
        admin_id = UUID(user["id"])
        token_resp = await client.post(
            "/api/v1/agents/tokens",
            headers=auth_headers(web),
            json={"name": f"runtime-{uuid4().hex[:6]}", "agent_type": "custom"},
        )
        assert token_resp.status_code == 201, token_resp.text
        token_data = token_resp.json()
        token_id = UUID(token_data["id"])
        raw_token = token_data["raw_token"]

        async with db_session_factory() as db:
            public = await db.scalar(
                select(Drawer).where(
                    Drawer.tenant_id == DEFAULT_TENANT_ID,
                    Drawer.drawer_type == "company_public",
                    Drawer.visibility_mode == "org_open",
                    Drawer.status == "active",
                )
            )
            assert public is not None
            extra = None
            if extra_public:
                extra = Drawer(
                    tenant_id=DEFAULT_TENANT_ID,
                    name=f"公开二区-{uuid4().hex[:5]}",
                    drawer_type="company_public",
                    owner_user_id=admin_id,
                    quota_pool_id=public.quota_pool_id,
                    visibility_mode="org_open",
                    join_policy="auto_join",
                    status="active",
                    ai_privacy_mode="cloud_allowed",
                )
                db.add(extra)
                await db.flush()

            provider_row = None
            if provider:
                provider_row = AiModelProvider(
                    tenant_id=DEFAULT_TENANT_ID,
                    provider_key=f"runtime_{uuid4().hex[:10]}",
                    display_name="Mock Pool",
                    base_url=pool_base_url,
                    api_key_encrypted=encrypt_secret(pool_key),
                    api_protocol=api_protocol,
                    model_id=pool_model,
                    model_name="Mock Model",
                    capability_slot="text_llm",
                    supports_vision=True,
                    is_local_private=False,
                    is_default=True,
                    raw_config_json={},
                    created_by=admin_id,
                )
                db.add(provider_row)
                await db.flush()

            persona = AgentPersona(
                tenant_id=DEFAULT_TENANT_ID,
                name="PM",
                owner_scope="org_shared",
                owner_user_id=None,
                status="active",
            )
            db.add(persona)
            await db.flush()
            mount = StewardMount(
                tenant_id=DEFAULT_TENANT_ID,
                name="Runtime Agent",
                mount_scope="org_group",
                runtime_type="hermes",
                persona_id=persona.id,
                service_agent_token_id=token_id,
                model_provider_id=provider_row.id if provider_row else None,
                model_override_json={},
                entry_modes_json=["dm", "group"],
                allowed_scopes_json=[
                    "kb:search",
                    "file:read",
                    "file:submit_public",
                ],
                status="active",
            )
            db.add(mount)
            await db.flush()
            db.add(
                AgentAssignment(
                    tenant_id=DEFAULT_TENANT_ID,
                    mount_id=mount.id,
                    user_id=admin_id,
                    role="owner",
                    assigned_by=admin_id,
                )
            )
            chat_id = f"oc_{uuid4().hex[:20]}"
            bound = [str(public.id)]
            if extra is not None:
                bound.append(str(extra.id))
            binding = ChannelBinding(
                tenant_id=DEFAULT_TENANT_ID,
                platform="feishu_group",
                external_chat_id=chat_id,
                display_name="研发群",
                owner_mode="external_steward",
                bound_drawer_ids_json=bound,
                responder_mount_ids_json=[str(mount.id)],
                primary_broadcaster_mount_id=mount.id,
                enabled=True,
            )
            db.add(binding)
            await db.commit()
            ctx = dict(
                platform="feishu_group",
                external_chat_id=chat_id,
                sender_external_id="external-admin",
                target_mount_id=str(mount.id),
            )
            env = SimpleNamespace(
                web=web,
                admin_id=admin_id,
                token=raw_token,
                token_id=token_id,
                mount=mount,
                mount_id=mount.id,
                binding=binding,
                binding_id=binding.id,
                persona=persona,
                persona_id=persona.id,
                public=public,
                public_id=public.id,
                extra=extra,
                extra_id=extra.id if extra is not None else None,
                provider=provider_row,
                provider_id=provider_row.id if provider_row else None,
                ctx=ctx,
            )
        await grant_scopes(client, env)
        return env

    return create


async def _runtime_audits(db_session_factory):
    async with db_session_factory() as db:
        return list(
            (
                await db.scalars(
                    select(AuditLog)
                    .where(AuditLog.action == "steward.runtime_chat")
                    .order_by(AuditLog.occurred_at, AuditLog.id)
                )
            ).all()
        )


async def test_runtime_auth_and_permission_fail_closed(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env()
    upstream = FakeUpstream()
    upstream.handler = lambda url, headers, body: chat_reply("pong")
    upstream.install(monkeypatch)

    body = payload_for(s)
    assert (
        await client.post(RUNTIME, json=body)
    ).status_code == 401
    assert (
        await runtime_call(client, s, body, headers=auth_headers("dh_ag_invalid"))
    ).status_code == 401
    query_resp = await client.post(f"{RUNTIME}?token={s.token}", json=body)
    assert query_resp.status_code == 401
    query_header_resp = await client.post(
        f"{RUNTIME}?token={s.token}", headers=auth_headers(s.token), json=body
    )
    assert query_header_resp.status_code == 401

    web_resp = await runtime_call(client, s, body, headers=auth_headers(s.web))
    assert web_resp.status_code == 403

    unmounted = (
        await client.post(
            "/api/v1/agents/tokens",
            headers=auth_headers(s.web),
            json={"name": "unmounted", "agent_type": "custom"},
        )
    ).json()
    assert (
        await runtime_call(
            client, s, body, headers=auth_headers(unmounted["raw_token"])
        )
    ).status_code == 403

    wrong_mount = payload_for(s)
    wrong_mount["context"]["target_mount_id"] = str(uuid4())
    assert (await runtime_call(client, s, wrong_mount)).status_code == 403

    wrong_chat = payload_for(s)
    wrong_chat["context"]["external_chat_id"] = "oc_wrong_chat"
    assert (await runtime_call(client, s, wrong_chat)).status_code == 403

    # Live revocation of Web delegation blocks a tool that is no longer confirmed.
    revoke = await client.put(
        f"/api/v1/agents/tokens/{s.token_id}/delegations",
        headers=auth_headers(s.web),
        json={
            "confirmed_in_web": True,
            "grants": [{"scope_key": "file:read", "is_enabled": False}],
        },
    )
    assert revoke.status_code == 200, revoke.text
    assert (
        await runtime_call(
            client, s, payload_for(s, tools=[tool_def("wiki_read_and_cite")])
        )
    ).status_code == 403
    # kb:search remains granted.
    ok = await runtime_call(
        client, s, payload_for(s, tools=[tool_def("kb_federated_search")])
    )
    assert ok.status_code == 200, ok.text
    assert len(upstream.requests) == 1

    # Disabling the Web binding fails closed immediately.
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding_id)
        binding.enabled = False
        await db.commit()
    assert (await runtime_call(client, s, body)).status_code == 403

    # Disabling the persona/mount also fails closed.
    async with db_session_factory() as db:
        binding = await db.get(ChannelBinding, s.binding_id)
        binding.enabled = True
        persona = await db.get(AgentPersona, s.persona_id)
        persona.status = "disabled"
        await db.commit()
    assert (await runtime_call(client, s, body)).status_code == 403

    async with db_session_factory() as db:
        persona = await db.get(AgentPersona, s.persona_id)
        persona.status = "active"
        mount = await db.get(StewardMount, s.mount_id)
        mount.status = "disabled"
        await db.commit()
    assert (await runtime_call(client, s, body)).status_code == 403

    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.status = "active"
        assignment = await db.scalar(
            select(AgentAssignment).where(
                AgentAssignment.tenant_id == DEFAULT_TENANT_ID,
                AgentAssignment.mount_id == s.mount_id,
                AgentAssignment.user_id == s.admin_id,
            )
        )
        await db.delete(assignment)
        await db.commit()
    assert (await runtime_call(client, s, body)).status_code == 403
    assert len(upstream.requests) == 1


async def test_runtime_request_validation_rejects_extra_fields_and_bad_tools(
    client, runtime_env, monkeypatch
):
    s = await runtime_env()
    upstream = FakeUpstream()
    upstream.handler = lambda url, headers, body: chat_reply("nope")
    upstream.install(monkeypatch)

    secret_marker = "sk-client-injected-secret"
    resp = await client.post(
        RUNTIME,
        headers={"Authorization": f"Bearer {s.token}", "Content-Type": "application/json"},
        content=json.dumps(
            {
                **payload_for(s),
                "model": "evil-model",
                "base_url": "https://evil.invalid",
                "api_key": secret_marker,
            }
        ).encode(),
    )
    assert resp.status_code == 422
    assert secret_marker not in resp.text
    assert "evil.invalid" not in resp.text

    malformed = await client.post(
        RUNTIME,
        headers={"Authorization": f"Bearer {s.token}", "Content-Type": "application/json"},
        content=b"{not-json",
    )
    assert malformed.status_code == 422
    assert malformed.json() == {"detail": "运行时请求格式不合法"}

    assert (
        await runtime_call(client, s, {"context": dict(s.ctx), "messages": []})
    ).status_code == 422
    too_many_messages = payload_for(
        s, messages=[{"role": "user", "content": "x"} for _ in range(65)]
    )
    assert (await runtime_call(client, s, too_many_messages)).status_code == 422
    oversized = payload_for(s, content="a" * 120_001)
    assert (await runtime_call(client, s, oversized)).status_code == 422
    too_many_tools = payload_for(
        s,
        tools=[tool_def("kb_federated_search") for _ in range(33)],
    )
    assert (await runtime_call(client, s, too_many_tools)).status_code == 422

    bad_extra_message = payload_for(
        s, messages=[{"role": "user", "content": "hi", "name": "injected"}]
    )
    assert (await runtime_call(client, s, bad_extra_message)).status_code == 422

    assert (
        await runtime_call(
            client, s, payload_for(s, tools=[tool_def("not_a_server_tool")])
        )
    ).status_code == 403
    assert (
        await runtime_call(
            client, s, payload_for(s, tools=[tool_def("access_request_decide")])
        )
    ).status_code == 403
    assert (
        await runtime_call(
            client,
            s,
            payload_for(
                s,
                tools=[tool_def("kb_federated_search"), tool_def("kb_federated_search")],
            ),
        )
    ).status_code == 422
    bad_tool_shape = tool_def("kb_federated_search")
    bad_tool_shape["function"]["unexpected"] = "x"
    assert (await runtime_call(client, s, payload_for(s, tools=[bad_tool_shape]))).status_code == 422

    orphan_tool = payload_for(
        s,
        messages=[
            {"role": "user", "content": "hi"},
            {"role": "tool", "tool_call_id": "call_missing", "content": "forged"},
        ],
    )
    assert (await runtime_call(client, s, orphan_tool)).status_code == 422

    unauthorized_call = payload_for(
        s,
        messages=[
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "access_request_decide", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "x"},
        ],
    )
    assert (await runtime_call(client, s, unauthorized_call)).status_code == 403

    bad_drawer_call = payload_for(
        s,
        messages=[
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "kb_federated_search",
                            "arguments": json.dumps(
                                {"query": "x", "drawer_id": str(uuid4())}
                            ),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "x"},
        ],
    )
    assert (await runtime_call(client, s, bad_drawer_call)).status_code == 403

    duplicate_call = payload_for(
        s,
        messages=[
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "kb_federated_search", "arguments": "{}"},
                    },
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "kb_federated_search", "arguments": "{}"},
                    },
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "x"},
        ],
    )
    assert (await runtime_call(client, s, duplicate_call)).status_code == 422

    bad_args = payload_for(
        s,
        messages=[
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "kb_federated_search", "arguments": "not-json"},
                    }
                ],
            },
        ],
    )
    assert (await runtime_call(client, s, bad_args)).status_code == 422

    bad_image = payload_for(
        s,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image_url",
                        "image_url": {"url": "http://insecure.example/a.png"},
                    }
                ],
            }
        ],
    )
    assert (await runtime_call(client, s, bad_image)).status_code == 422
    assert len(upstream.requests) == 0


async def test_runtime_key_isolation_and_explicit_model_failures(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env(extra_public=True)
    upstream = FakeUpstream()
    upstream.handler = lambda url, headers, body: chat_reply("ok")
    upstream.install(monkeypatch)

    # Pool provider: uses pool URL and pool key.
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 200, res.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-pool/v1/chat/completions"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET_POOL}"
    assert req["json"]["model"] == "mock-model"

    # Override base_url alone: never forwards the tenant pool key to override address.
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {
            "base_url": "http://mock-override/v1",
            "model_id": "override-model",
        }
        await db.commit()
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 200, res.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-override/v1/chat/completions"
    assert "Authorization" not in req["headers"]
    assert req["json"]["model"] == "override-model"
    dumped = json.dumps(req, ensure_ascii=False)
    assert SECRET_POOL not in dumped and SECRET_POOL not in res.text

    # Private override key is independent of the pool key.
    encrypted_private = encrypt_secret(SECRET_PRIVATE)
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {
            "base_url": "http://mock-override/v1",
            "model_id": "override-model",
            "api_key_encrypted": encrypted_private,
        }
        await db.commit()
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 200, res.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-override/v1/chat/completions"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET_PRIVATE}"
    assert SECRET_POOL not in json.dumps(req, ensure_ascii=False)
    assert SECRET_PRIVATE not in res.text

    # Private key without base_url overrides the pool key only, keeping pool URL.
    encrypted_private_2 = encrypt_secret(SECRET_PRIVATE_2)
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {"api_key_encrypted": encrypted_private_2}
        await db.commit()
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 200, res.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-pool/v1/chat/completions"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET_PRIVATE_2}"

    # Explicit invalid override must fail 503 without calling upstream or falling back.
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {"api_protocol": "invalid_protocol"}
        await db.commit()
    calls_before = len(upstream.requests)
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 503
    assert len(upstream.requests) == calls_before

    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {"base_url": "ftp://bad.invalid/v1"}
        await db.commit()
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 503

    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {"api_key_encrypted": "not-valid-fernet"}
        await db.commit()
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 503

    # Explicit provider set to embedding slot must fail 503, not fall back to default model.
    async with db_session_factory() as db:
        embedding = AiModelProvider(
            tenant_id=DEFAULT_TENANT_ID,
            provider_key=f"embed_{uuid4().hex[:8]}",
            display_name="Embedding",
            base_url="http://mock-embed/v1",
            api_key_encrypted=encrypt_secret("sk-embed-secret"),
            api_protocol="openai_chat",
            model_id="embed-model",
            model_name="Embedding",
            capability_slot="embedding",
            supports_vision=False,
            is_local_private=False,
            is_default=False,
            raw_config_json={},
            created_by=s.admin_id,
        )
        db.add(embedding)
        await db.flush()
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {}
        mount.model_provider_id = embedding.id
        await db.commit()
    calls_before = len(upstream.requests)
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 503
    assert len(upstream.requests) == calls_before

    # Explicit provider belonging to another tenant must fail 503, with no fallback.
    other_tenant_id = uuid4()
    async with db_session_factory() as db:
        db.add(
            Tenant(
                id=other_tenant_id,
                slug=f"other-{uuid4().hex[:8]}",
                name="Other Tenant",
                status="active",
                max_agents=5,
                max_channel_accounts=5,
                allow_employee_create_agent=True,
                allow_private_model_key=True,
                settings_json={},
            )
        )
        await db.flush()
        other_provider = AiModelProvider(
            tenant_id=other_tenant_id,
            provider_key="other_provider",
            display_name="Other",
            base_url="http://other-tenant/v1",
            api_key_encrypted=encrypt_secret("sk-other-tenant"),
            api_protocol="openai_chat",
            model_id="other-model",
            model_name="Other",
            capability_slot="text_llm",
            supports_vision=False,
            is_local_private=False,
            is_default=True,
            raw_config_json={},
            created_by=s.admin_id,
        )
        with tenant_scope(other_tenant_id):
            db.add(other_provider)
            await db.flush()
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_provider_id = other_provider.id
        await db.commit()
    calls_before = len(upstream.requests)
    res = await runtime_call(client, s, payload_for(s))
    assert res.status_code == 503
    assert len(upstream.requests) == calls_before

    # No pool provider and no override => 503; a complete private override works alone.
    async with db_session_factory() as db:
        existing_providers = (
            await db.scalars(
                select(AiModelProvider).where(
                    AiModelProvider.tenant_id == DEFAULT_TENANT_ID
                )
            )
        ).all()
        for provider in existing_providers:
            provider.is_default = False
            provider.capability_slot = "vision_vlm"
        await db.commit()
    no_model = await runtime_env(provider=False)
    res = await runtime_call(client, no_model, payload_for(no_model))
    assert res.status_code == 503
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, no_model.mount_id)
        mount.model_override_json = {
            "base_url": "http://mock-private-only/v1",
            "model_id": "private-only-model",
            "api_protocol": "openai_chat",
            "api_key_encrypted": encrypt_secret(SECRET_PRIVATE),
        }
        await db.commit()
    res = await runtime_call(client, no_model, payload_for(no_model))
    assert res.status_code == 200, res.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-private-only/v1/chat/completions"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET_PRIVATE}"
    assert req["json"]["model"] == "private-only-model"


async def test_runtime_chat_text_vision_tools_and_audit(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env()
    upstream = FakeUpstream()
    replies = [
        chat_reply("这是答案"),
        chat_reply("图中是猫"),
        chat_reply(
            content="需要更多资料",
            tool_calls=[
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {
                        "name": "kb_federated_search",
                        "arguments": json.dumps(
                            {"query": "next", "drawer_id": str(s.public_id)}
                        ),
                    },
                },
                {
                    "id": "call_3",
                    "type": "function",
                    "function": {
                        "name": "wiki_read_and_cite",
                        "arguments": json.dumps({"page_id": str(uuid4())}),
                    },
                },
                {
                    "id": "call_4",
                    "type": "function",
                    "function": {
                        "name": "kb_federated_search",
                        "arguments": json.dumps(
                            {"query": "stolen", "drawer_id": str(uuid4())}
                        ),
                    },
                },
                {
                    "id": "call_5",
                    "type": "function",
                    "function": {"name": "kb_federated_search", "arguments": "bad-json"},
                },
            ],
        ),
    ]
    upstream.handler = lambda url, headers, body: replies.pop(0)
    upstream.install(monkeypatch)

    text = await runtime_call(client, s, payload_for(s, content="你好"))
    assert text.status_code == 200, text.text
    assert text.headers.get("cache-control") == "no-store"
    assert text.json() == {
        "choices": [{"message": {"role": "assistant", "content": "这是答案"}}]
    }
    first_req = upstream.requests[-1]
    assert first_req["url"] == "http://mock-pool/v1/chat/completions"
    assert first_req["headers"]["Authorization"] == f"Bearer {SECRET_POOL}"
    assert first_req["json"]["model"] == "mock-model"
    assert first_req["json"]["messages"] == [{"role": "user", "content": "你好"}]

    image_data = "data:image/png;base64,aGVsbG8="
    vision = await runtime_call(
        client,
        s,
        payload_for(
            s,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "看图"},
                        {"type": "image_url", "image_url": {"url": image_data}},
                    ],
                }
            ],
        ),
    )
    assert vision.status_code == 200, vision.text
    assert vision.json()["choices"][0]["message"]["content"] == "图中是猫"
    vision_req = upstream.requests[-1]["json"]
    parts = vision_req["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "看图"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"] == image_data

    history = [
        {"role": "system", "content": "只使用授权工具"},
        {"role": "user", "content": "找资料"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "kb_federated_search",
                        "arguments": json.dumps(
                            {"query": "x", "drawer_id": str(s.public_id)}
                        ),
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "旧结果"},
        {"role": "user", "content": "继续"},
    ]
    tools = [
        tool_def(
            "kb_federated_search",
            description="INJECTED-CLIENT-DESCRIPTION",
            parameters={"type": "object", "properties": {"evil": {"type": "string"}}},
        ),
        tool_def("drawer_list_accessible"),
    ]
    tool_resp = await runtime_call(
        client, s, payload_for(s, messages=history, tools=tools)
    )
    assert tool_resp.status_code == 200, tool_resp.text
    message = tool_resp.json()["choices"][0]["message"]
    assert message["content"] == "需要更多资料"
    assert [c["id"] for c in message["tool_calls"]] == ["call_2"]
    assert message["tool_calls"][0]["function"]["name"] == "kb_federated_search"
    outgoing = upstream.requests[-1]["json"]
    assert [t["function"]["name"] for t in outgoing["tools"]] == [
        "kb_federated_search",
        "drawer_list_accessible",
    ]
    dumped_tools = json.dumps(outgoing["tools"], ensure_ascii=False)
    assert "INJECTED-CLIENT-DESCRIPTION" not in dumped_tools
    assert '"evil"' not in dumped_tools
    assert outgoing["messages"][2]["tool_calls"][0]["id"] == "call_1"
    assert outgoing["messages"][3] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": "旧结果",
    }

    audits = await _runtime_audits(db_session_factory)
    assert [a.result for a in audits] == ["success", "success", "success"]
    latest = audits[-1]
    assert latest.actor_user_id == s.admin_id
    assert latest.agent_token_id == s.token_id
    assert latest.target_id == s.mount_id
    assert latest.detail_json == {"model_id": "mock-model"}
    assert SECRET_POOL not in json.dumps(latest.detail_json, ensure_ascii=False)
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        assert mount.last_heartbeat_at is not None


async def test_runtime_responses_protocol_vision_and_tool_roundtrip(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env(api_protocol="openai_responses")
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        mount.model_override_json = {"temperature": 0.2, "max_tokens": 64, "top_p": 0.9}
        await db.commit()
    upstream = FakeUpstream()
    replies = [
        responses_reply("responses-answer"),
        responses_reply("responses-vision"),
        responses_reply(
            "responses-tools",
            tool_calls=[
                {
                    "type": "function_call",
                    "call_id": "call_ok",
                    "name": "kb_federated_search",
                    "arguments": json.dumps({"query": "x", "drawer_id": str(s.public_id)}),
                },
                {
                    "type": "function_call",
                    "call_id": "call_denied",
                    "name": "access_request_decide",
                    "arguments": "{}",
                },
            ],
        ),
    ]
    upstream.handler = lambda url, headers, body: replies.pop(0)
    upstream.install(monkeypatch)

    text = await runtime_call(
        client,
        s,
        payload_for(
            s,
            messages=[
                {"role": "system", "content": "系统指令"},
                {"role": "user", "content": "问题"},
            ],
        ),
    )
    assert text.status_code == 200, text.text
    assert text.json()["choices"][0]["message"] == {
        "role": "assistant",
        "content": "responses-answer",
    }
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-pool/v1/responses"
    assert req["headers"]["Authorization"] == f"Bearer {SECRET_POOL}"
    payload = req["json"]
    assert payload["model"] == "mock-model"
    assert payload["instructions"] == "系统指令"
    assert payload["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "问题"}]}
    ]
    assert payload["max_output_tokens"] == 64
    assert payload["temperature"] == 0.2
    assert payload["top_p"] == 0.9
    assert "messages" not in payload

    image_data = "data:image/png;base64,aGVsbG8="
    vision = await runtime_call(
        client,
        s,
        payload_for(
            s,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "看图"},
                        {"type": "image_url", "image_url": {"url": image_data}},
                    ],
                }
            ],
        ),
    )
    assert vision.status_code == 200, vision.text
    input_parts = upstream.requests[-1]["json"]["input"][0]["content"]
    assert input_parts[0] == {"type": "input_text", "text": "看图"}
    assert input_parts[1] == {"type": "input_image", "image_url": image_data}

    history = [
        {"role": "system", "content": "sys"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "kb_federated_search",
                        "arguments": json.dumps(
                            {"query": "x", "drawer_id": str(s.public_id)}
                        ),
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call_1", "content": "tool-output"},
        {"role": "user", "content": "继续"},
    ]
    tool_resp = await runtime_call(
        client,
        s,
        payload_for(
            s,
            messages=history,
            tools=[tool_def("kb_federated_search"), tool_def("drawer_list_accessible")],
        ),
    )
    assert tool_resp.status_code == 200, tool_resp.text
    message = tool_resp.json()["choices"][0]["message"]
    assert message["content"] == "responses-tools"
    assert len(message["tool_calls"]) == 1
    assert message["tool_calls"][0]["id"] == "call_ok"
    assert message["tool_calls"][0]["function"]["name"] == "kb_federated_search"
    outgoing = upstream.requests[-1]["json"]
    assert outgoing["tools"][0] == {
        "type": "function",
        "name": "kb_federated_search",
        "description": outgoing["tools"][0]["description"],
        "parameters": outgoing["tools"][0]["parameters"],
    }
    assert "function" not in outgoing["tools"][0]
    input_items = outgoing["input"]
    call_items = [i for i in input_items if i.get("type") == "function_call"]
    output_items = [i for i in input_items if i.get("type") == "function_call_output"]
    assert call_items[0]["call_id"] == "call_1"
    assert call_items[0]["name"] == "kb_federated_search"
    assert output_items == [
        {"type": "function_call_output", "call_id": "call_1", "output": "tool-output"}
    ]


async def test_runtime_upstream_failures_timeout_and_audit_redaction(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env()
    upstream = FakeUpstream()
    raw_prompt = "RAW-PROMPT-LEAK-MARKER"
    upstream_body = "UPSTREAM-BODY-LEAK-MARKER sk-upstream-secret"
    replies = [
        FakeResponse(500, text=upstream_body),
        FakeResponse(200, json_error=True),
        httpx.ReadTimeout("TIMEOUT-SECRET-MARKER"),
        FakeResponse(200, {"unexpected": "MALFORMED-UPSTREAM-MARKER"}),
        httpx.ConnectError("CONNECT-SECRET-MARKER"),
        chat_reply("最后成功"),
    ]
    upstream.handler = lambda url, headers, body: replies.pop(0)
    upstream.install(monkeypatch)

    body = payload_for(s, content=raw_prompt)
    for expected, result, detail in [
        (502, "upstream_error", {"model_id": "mock-model"}),
        (502, "upstream_error", {"model_id": "mock-model"}),
        (504, "timeout", {"model_id": "mock-model"}),
        (502, "upstream_error", {"model_id": "mock-model"}),
        (502, "upstream_error", {"model_id": "mock-model"}),
    ]:
        resp = await runtime_call(client, s, body)
        assert resp.status_code == expected, resp.text
        text = resp.text
        for marker in (
            raw_prompt,
            upstream_body,
            "sk-upstream-secret",
            "TIMEOUT-SECRET-MARKER",
            "CONNECT-SECRET-MARKER",
            "MALFORMED-UPSTREAM-MARKER",
            SECRET_POOL,
        ):
            assert marker not in text
        audits = await _runtime_audits(db_session_factory)
        assert audits[-1].result == result
        assert audits[-1].detail_json == detail

    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        assert mount.last_heartbeat_at is None

    ok = await runtime_call(client, s, body)
    assert ok.status_code == 200, ok.text
    assert ok.json()["choices"][0]["message"]["content"] == "最后成功"
    audits = await _runtime_audits(db_session_factory)
    serialized = json.dumps(
        [{"result": a.result, "detail": a.detail_json} for a in audits],
        ensure_ascii=False,
    )
    for marker in (
        raw_prompt,
        upstream_body,
        "sk-upstream-secret",
        "TIMEOUT-SECRET-MARKER",
        SECRET_POOL,
    ):
        assert marker not in serialized
    async with db_session_factory() as db:
        mount = await db.get(StewardMount, s.mount_id)
        assert mount.last_heartbeat_at is not None


async def test_runtime_tool_history_respects_revoked_and_disabled_drawers(
    client, runtime_env, db_session_factory, monkeypatch
):
    s = await runtime_env(extra_public=True)
    upstream = FakeUpstream()
    upstream.handler = lambda url, headers, body: chat_reply("safe")
    upstream.install(monkeypatch)

    def history_for(drawer_id):
        return [
            {"role": "user", "content": "查资料"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {
                            "name": "kb_federated_search",
                            "arguments": json.dumps(
                                {"query": "x", "drawer_id": str(drawer_id)}
                            ),
                        },
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "结果"},
            {"role": "user", "content": "继续"},
        ]

    first = await runtime_call(client, s, payload_for(s, messages=history_for(s.public_id)))
    assert first.status_code == 200, first.text
    assert len(upstream.requests) == 1

    # Turning AI processing off removes that drawer from the next authorization context.
    async with db_session_factory() as db:
        drawer = await db.get(Drawer, s.public_id)
        drawer.ai_privacy_mode = "disabled"
        await db.commit()
    denied = await runtime_call(client, s, payload_for(s, messages=history_for(s.public_id)))
    assert denied.status_code == 403
    assert len(upstream.requests) == 1

    # Another allowed drawer still works with a fresh tool call scope.
    allowed = await runtime_call(
        client, s, payload_for(s, messages=history_for(s.extra_id), tools=[tool_def("kb_federated_search")])
    )
    assert allowed.status_code == 200, allowed.text
    assert len(upstream.requests) == 2

    # With every bound drawer AI-disabled, resolution itself fails closed.
    async with db_session_factory() as db:
        extra = await db.get(Drawer, s.extra_id)
        extra.ai_privacy_mode = "disabled"
        await db.commit()
    closed = await runtime_call(client, s, payload_for(s))
    assert closed.status_code == 403
    assert len(upstream.requests) == 2


async def test_admin_model_connectivity_probe_routes_by_protocol(client, monkeypatch):
    web, _ = await login_user(client, "admin", "Admin@123456")
    admin = auth_headers(web)
    upstream = FakeUpstream()
    upstream.handler = lambda url, headers, body: FakeResponse(200, {"ok": True})
    upstream.install(monkeypatch, module=models_admin)

    base = {
        "provider": "probe_chat",
        "base_url": "http://mock-probe/v1",
        "api_key": "sk-probe-secret",
        "model_id": "probe-model",
        "model_name": "Probe Model",
        "capability_slot": "text_llm",
        "supports_vision": True,
        "is_local_private": False,
        "is_default": False,
    }
    chat = await client.post(
        "/api/v1/admin/models/test-connection",
        headers=admin,
        json={**base, "api_protocol": "openai_chat"},
    )
    assert chat.status_code == 200, chat.text
    assert chat.json()["status"] == "ok"
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-probe/v1/chat/completions"
    assert req["headers"]["Authorization"] == "Bearer sk-probe-secret"
    assert req["json"]["messages"] == [{"role": "user", "content": "ping"}]
    assert req["json"]["max_tokens"] == 5

    responses = await client.post(
        "/api/v1/admin/models/test-connection",
        headers=admin,
        json={**base, "provider": "probe_resp", "api_protocol": "openai_responses"},
    )
    assert responses.status_code == 200, responses.text
    assert responses.json()["status"] == "ok"
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-probe/v1/responses"
    assert req["json"] == {
        "model": "probe-model",
        "input": "ping",
        "max_output_tokens": 5,
    }
    assert "messages" not in req["json"]

    embedding = await client.post(
        "/api/v1/admin/models/test-connection",
        headers=admin,
        json={
            **base,
            "provider": "probe_embed",
            "api_protocol": "openai_responses",
            "capability_slot": "embedding",
            "model_id": "embed-model",
        },
    )
    assert embedding.status_code == 200, embedding.text
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-probe/v1/embeddings"
    assert req["json"] == {"model": "embed-model", "input": "ping"}

    saved = await client.post(
        "/api/v1/admin/models",
        headers=admin,
        json={
            **base,
            "provider": "saved_responses",
            "api_protocol": "openai_responses",
        },
    )
    assert saved.status_code == 201, saved.text
    provider_id = saved.json()["id"]
    tested = await client.post(
        f"/api/v1/admin/models/{provider_id}/test",
        headers=admin,
    )
    assert tested.status_code == 200, tested.text
    assert tested.json()["last_test_status"] == "ok"
    req = upstream.requests[-1]
    assert req["url"] == "http://mock-probe/v1/responses"
    assert req["json"]["input"] == "ping"
