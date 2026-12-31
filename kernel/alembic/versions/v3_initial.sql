DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM pg_catalog.pg_class AS c
        JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
          AND c.relname <> 'alembic_version'
    ) THEN
        RAISE EXCEPTION 'Drawer Hub v3 requires an empty public schema in a separate database';
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE TABLE public.access_requests (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    applicant_user_id uuid NOT NULL,
    requested_role character varying(32) DEFAULT 'viewer_download'::character varying NOT NULL,
    requested_expires_days integer,
    reason text DEFAULT ''::text NOT NULL,
    status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    stage1_by_user_id uuid,
    decided_by_user_id uuid,
    decided_via_agent_id uuid,
    decision_note text DEFAULT ''::text NOT NULL,
    decided_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT access_requests_pkey PRIMARY KEY (id)
);

CREATE TABLE public.agent_assignments (
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    id uuid NOT NULL,
    mount_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role character varying(32) DEFAULT 'member'::character varying NOT NULL,
    assigned_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT agent_assignments_pkey PRIMARY KEY (id),
    CONSTRAINT uq_agent_assignment UNIQUE (mount_id, user_id)
);

CREATE TABLE public.agent_channel_accounts (
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    id uuid NOT NULL,
    mount_id uuid NOT NULL,
    platform character varying(32) NOT NULL,
    account_label character varying(120) DEFAULT ''::character varying NOT NULL,
    external_app_id character varying(255),
    bot_open_id character varying(255),
    credentials_encrypted text DEFAULT ''::text NOT NULL,
    status character varying(32) DEFAULT 'unconfigured'::character varying NOT NULL,
    last_heartbeat_at timestamp with time zone,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT agent_channel_accounts_pkey PRIMARY KEY (id),
    CONSTRAINT uq_agent_channel_app UNIQUE (tenant_id, platform, external_app_id),
    CONSTRAINT uq_agent_channel_mount_platform UNIQUE (mount_id, platform)
);

CREATE TABLE public.agent_delegation_grants (
    id uuid NOT NULL,
    agent_token_id uuid NOT NULL,
    user_id uuid NOT NULL,
    scope_key character varying(64) NOT NULL,
    constraint_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    require_passphrase boolean DEFAULT false NOT NULL,
    confirmed_in_web_at timestamp with time zone NOT NULL,
    is_enabled boolean DEFAULT true NOT NULL,
    revoked_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT agent_delegation_grants_pkey PRIMARY KEY (id),
    CONSTRAINT uq_token_scope UNIQUE (agent_token_id, scope_key)
);

CREATE TABLE public.agent_personas (
    id uuid NOT NULL,
    owner_scope character varying(32) NOT NULL,
    owner_user_id uuid,
    name character varying(120) NOT NULL,
    avatar character varying(512) DEFAULT ''::character varying NOT NULL,
    role_preset character varying(32) DEFAULT 'default'::character varying NOT NULL,
    system_prompt text DEFAULT ''::text NOT NULL,
    bound_skill_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    preferred_model_id uuid,
    default_drawer_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    allowed_extension_slots_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    status character varying(16) DEFAULT 'active'::character varying NOT NULL,
    deleted_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT ck_persona_owner CHECK (((((owner_scope)::text = 'org_shared'::text) AND (owner_user_id IS NULL)) OR (((owner_scope)::text = 'user_personal'::text) AND (owner_user_id IS NOT NULL)))),
    CONSTRAINT ck_persona_preset CHECK (((role_preset)::text = ANY ((ARRAY['default'::character varying, 'pm'::character varying, 'developer'::character varying, 'designer'::character varying, 'analyst'::character varying, 'research'::character varying, 'custom'::character varying])::text[]))),
    CONSTRAINT ck_persona_status CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'disabled'::character varying])::text[]))),
    CONSTRAINT agent_personas_pkey PRIMARY KEY (id)
);

CREATE TABLE public.agent_tokens (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    name character varying(120) NOT NULL,
    agent_type character varying(32) DEFAULT 'hermes'::character varying NOT NULL,
    token_hash character varying(128) NOT NULL,
    is_active boolean DEFAULT true NOT NULL,
    last_used_at timestamp with time zone,
    expires_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    token_secret_encrypted text,
    CONSTRAINT agent_tokens_pkey PRIMARY KEY (id)
);

CREATE TABLE public.ai_model_providers (
    id uuid NOT NULL,
    provider_key character varying(120) NOT NULL,
    display_name character varying(120) NOT NULL,
    base_url character varying(512) NOT NULL,
    api_key_encrypted text DEFAULT ''::text NOT NULL,
    api_protocol character varying(64) DEFAULT 'openai_chat'::character varying NOT NULL,
    model_id character varying(160) NOT NULL,
    model_name character varying(160) NOT NULL,
    capability_slot character varying(32) NOT NULL,
    is_local_private boolean DEFAULT false NOT NULL,
    is_default boolean DEFAULT false NOT NULL,
    last_test_status character varying(32) DEFAULT 'untested'::character varying NOT NULL,
    last_test_message text DEFAULT ''::text NOT NULL,
    last_tested_at timestamp with time zone,
    raw_config_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_by uuid,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    supports_vision boolean DEFAULT true NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT ai_model_providers_pkey PRIMARY KEY (id),
    CONSTRAINT uq_model_tenant_key UNIQUE (tenant_id, provider_key)
);

CREATE TABLE public.asset_nodes (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    collection_id uuid,
    origin_id uuid NOT NULL,
    parent_asset_id uuid,
    derivation_type character varying(32) DEFAULT 'original'::character varying NOT NULL,
    title character varying(255) NOT NULL,
    mime_type character varying(120) DEFAULT 'application/octet-stream'::character varying NOT NULL,
    current_version_id uuid,
    current_version_num integer DEFAULT 1 NOT NULL,
    tags_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    extracted_metadata_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    publish_status character varying(32) DEFAULT 'published'::character varying NOT NULL,
    created_by uuid NOT NULL,
    is_deleted boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT asset_nodes_pkey PRIMARY KEY (id)
);

CREATE TABLE public.asset_relays (
    id uuid NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    short_code character varying(12) NOT NULL,
    source_asset_id uuid NOT NULL,
    source_version_num integer DEFAULT 1 NOT NULL,
    origin_id uuid NOT NULL,
    source_drawer_id uuid NOT NULL,
    sender_user_id uuid NOT NULL,
    recipient_user_id uuid NOT NULL,
    target_drawer_id uuid,
    forwarded_asset_id uuid,
    relay_mode character varying(24) DEFAULT 'dept_handoff'::character varying NOT NULL,
    risk_level character varying(16) DEFAULT 'low'::character varying NOT NULL,
    recommendation_note text DEFAULT ''::text NOT NULL,
    status character varying(24) DEFAULT 'sent'::character varying NOT NULL,
    feedback_note text DEFAULT ''::text NOT NULL,
    share_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    responded_at timestamp with time zone,
    retracted_at timestamp with time zone,
    CONSTRAINT ck_asset_relay_mode CHECK (((relay_mode)::text = ANY ((ARRAY['temp_share'::character varying, 'public_promote'::character varying, 'dept_handoff'::character varying])::text[]))),
    CONSTRAINT ck_asset_relay_risk CHECK (((risk_level)::text = ANY ((ARRAY['low'::character varying, 'medium'::character varying, 'high'::character varying])::text[]))),
    CONSTRAINT ck_asset_relay_status CHECK (((status)::text = ANY ((ARRAY['sent'::character varying, 'adopted'::character varying, 'changes_requested'::character varying, 'forwarded'::character varying, 'retracted'::character varying])::text[]))),
    CONSTRAINT asset_relays_pkey PRIMARY KEY (id),
    CONSTRAINT uq_asset_relay_tenant_short_code UNIQUE (tenant_id, short_code)
);

CREATE TABLE public.asset_shares (
    id uuid NOT NULL,
    asset_id uuid NOT NULL,
    target_user_id uuid NOT NULL,
    allow_download boolean DEFAULT false NOT NULL,
    expires_at timestamp with time zone,
    shared_by uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    relay_id uuid,
    CONSTRAINT asset_shares_pkey PRIMARY KEY (id)
);

CREATE TABLE public.asset_versions (
    id uuid NOT NULL,
    asset_id uuid NOT NULL,
    version_num integer NOT NULL,
    parent_version_id uuid,
    blob_sha256 character varying(64) NOT NULL,
    minio_object_key character varying(512) NOT NULL,
    thumbnail_object_key character varying(512),
    size_bytes bigint NOT NULL,
    editor_user_id uuid NOT NULL,
    via_agent_id uuid,
    commit_message text DEFAULT 'Initial upload'::text NOT NULL,
    diff_summary text DEFAULT ''::text NOT NULL,
    diff_patch text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT asset_versions_pkey PRIMARY KEY (id),
    CONSTRAINT uq_asset_version_num UNIQUE (asset_id, version_num)
);

CREATE TABLE public.assistant_schedules (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    assistant_id uuid NOT NULL,
    binding_id uuid,
    cron_expr character varying(120) NOT NULL,
    timezone_name character varying(64) DEFAULT 'Asia/Shanghai'::character varying NOT NULL,
    target_session character varying(255),
    payload_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(16) DEFAULT 'active'::character varying NOT NULL,
    next_run_at timestamp with time zone,
    last_triggered_at timestamp with time zone,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_assistant_schedule_cron CHECK (((cron_expr)::text <> ''::text)),
    CONSTRAINT ck_assistant_schedule_status CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'paused'::character varying, 'deleted'::character varying])::text[]))),
    CONSTRAINT assistant_schedules_pkey PRIMARY KEY (id)
);

CREATE TABLE public.audit_logs (
    id uuid NOT NULL,
    occurred_at timestamp with time zone NOT NULL,
    actor_user_id uuid,
    auth_mode character varying(32) DEFAULT 'web_session'::character varying NOT NULL,
    agent_token_id uuid,
    delegation_grant_id uuid,
    action character varying(64) NOT NULL,
    target_type character varying(32) NOT NULL,
    target_id uuid,
    drawer_id uuid,
    origin_id uuid,
    result character varying(32) DEFAULT 'success'::character varying NOT NULL,
    detail_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    ip_address character varying(64) DEFAULT ''::character varying NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT audit_logs_pkey PRIMARY KEY (id)
);

CREATE TABLE public.audit_penetration_tickets (
    id uuid NOT NULL,
    requested_by_user_id uuid NOT NULL,
    target_user_id uuid,
    target_drawer_id uuid,
    ticket_type character varying(32) NOT NULL,
    reason text NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT audit_penetration_tickets_pkey PRIMARY KEY (id)
);

CREATE TABLE public.channel_bindings (
    id uuid NOT NULL,
    platform character varying(32) NOT NULL,
    external_chat_id character varying(255) NOT NULL,
    external_identity_link_id uuid,
    display_name character varying(120) NOT NULL,
    bound_drawer_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    owner_mode character varying(32) DEFAULT 'external_steward'::character varying NOT NULL,
    primary_broadcaster_mount_id uuid,
    responder_mount_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    max_agent_hops integer DEFAULT 2 NOT NULL,
    realtime_broadcast_enabled boolean DEFAULT false NOT NULL,
    allow_ingest_files boolean DEFAULT false NOT NULL,
    enabled boolean DEFAULT false NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    allow_proactive_broadcast boolean DEFAULT false NOT NULL,
    throttle_window_minutes integer DEFAULT 30 NOT NULL,
    overflow_policy character varying(24) DEFAULT 'coalesce_digest'::character varying NOT NULL,
    quiet_hours_json jsonb,
    urgent_bypass boolean DEFAULT true NOT NULL,
    CONSTRAINT ck_channel_broadcaster CHECK (((NOT realtime_broadcast_enabled) OR (primary_broadcaster_mount_id IS NOT NULL))),
    CONSTRAINT ck_channel_hops CHECK (((max_agent_hops >= 1) AND (max_agent_hops <= 8))),
    CONSTRAINT ck_channel_identity CHECK (((((platform)::text = ANY ((ARRAY['feishu_group'::character varying, 'wecom_group'::character varying])::text[])) AND (external_identity_link_id IS NULL)) OR (((platform)::text = ANY ((ARRAY['feishu_dm'::character varying, 'weixin_dm'::character varying, 'email'::character varying])::text[])) AND (external_identity_link_id IS NOT NULL)))),
    CONSTRAINT ck_channel_overflow_policy CHECK (((overflow_policy)::text = ANY ((ARRAY['coalesce_digest'::character varying, 'drop_silent'::character varying, 'allow_all'::character varying])::text[]))),
    CONSTRAINT ck_channel_owner CHECK (((owner_mode)::text = ANY ((ARRAY['external_steward'::character varying, 'self_runtime'::character varying])::text[]))),
    CONSTRAINT ck_channel_throttle_window CHECK (((throttle_window_minutes >= 0) AND (throttle_window_minutes <= 1440))),
    CONSTRAINT channel_bindings_pkey PRIMARY KEY (id),
    CONSTRAINT uq_channel_chat UNIQUE (tenant_id, platform, external_chat_id)
);

CREATE TABLE public.channel_delivery_logs (
    id uuid NOT NULL,
    binding_id uuid NOT NULL,
    mount_id uuid NOT NULL,
    platform character varying(32) NOT NULL,
    external_chat_id character varying(255) NOT NULL,
    kind character varying(16) NOT NULL,
    event_id character varying(128),
    dedupe_key character varying(255) NOT NULL,
    status character varying(16) DEFAULT 'claimed'::character varying NOT NULL,
    summary character varying(500) DEFAULT ''::character varying NOT NULL,
    error character varying(500),
    retry_payload_json jsonb,
    retry_text character varying(3200),
    retry_idempotency_key character varying(36),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    delivered_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT ck_delivery_kind CHECK (((kind)::text = ANY ((ARRAY['broadcast'::character varying, 'cron'::character varying, 'interaction'::character varying, 'ingest'::character varying])::text[]))),
    CONSTRAINT ck_delivery_status CHECK (((status)::text = ANY ((ARRAY['claimed'::character varying, 'sent'::character varying, 'failed'::character varying, 'skipped'::character varying])::text[]))),
    CONSTRAINT channel_delivery_logs_pkey PRIMARY KEY (id),
    CONSTRAINT uq_channel_delivery UNIQUE (binding_id, dedupe_key)
);

CREATE TABLE public.collection_grants (
    id uuid NOT NULL,
    collection_id uuid NOT NULL,
    subject_type character varying(24) NOT NULL,
    subject_id uuid NOT NULL,
    effect character varying(16) DEFAULT 'allow'::character varying NOT NULL,
    role character varying(32),
    atomic_overrides_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    expires_at timestamp with time zone,
    granted_by uuid,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT collection_grants_pkey PRIMARY KEY (id),
    CONSTRAINT uq_collection_subject UNIQUE (collection_id, subject_type, subject_id)
);

CREATE TABLE public.collections (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    parent_id uuid,
    name character varying(120) NOT NULL,
    collection_kind character varying(32) DEFAULT 'general'::character varying NOT NULL,
    custom_schema_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT collections_pkey PRIMARY KEY (id)
);

CREATE TABLE public.departments (
    id uuid NOT NULL,
    name character varying(120) NOT NULL,
    parent_id uuid,
    sort_order integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT departments_pkey PRIMARY KEY (id),
    CONSTRAINT uq_department_tenant_name UNIQUE (tenant_id, name)
);

CREATE TABLE public.document_chunks (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    collection_id uuid,
    asset_id uuid,
    asset_version_id uuid,
    wiki_page_id uuid,
    chunk_index integer DEFAULT 0 NOT NULL,
    content_text text NOT NULL,
    embedding public.vector,
    metadata_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT document_chunks_pkey PRIMARY KEY (id)
);

CREATE TABLE public.drawer_grants (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    subject_type character varying(24) NOT NULL,
    subject_id uuid NOT NULL,
    role character varying(32) NOT NULL,
    atomic_overrides_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    expires_at timestamp with time zone,
    granted_by uuid,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT drawer_grants_pkey PRIMARY KEY (id),
    CONSTRAINT uq_drawer_subject UNIQUE (drawer_id, subject_type, subject_id)
);

CREATE TABLE public.drawers (
    id uuid NOT NULL,
    name character varying(160) NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    drawer_type character varying(32) NOT NULL,
    owner_user_id uuid NOT NULL,
    quota_pool_id uuid NOT NULL,
    visibility_mode character varying(32) DEFAULT 'hidden'::character varying NOT NULL,
    join_policy character varying(32) DEFAULT 'private'::character varying NOT NULL,
    governance_mode character varying(32) DEFAULT 'none'::character varying NOT NULL,
    publish_policy character varying(32) DEFAULT 'auto_publish'::character varying NOT NULL,
    ai_privacy_mode character varying(32) DEFAULT 'cloud_allowed'::character varying NOT NULL,
    wiki_schema_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    acl_version integer DEFAULT 1 NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    auto_compile_wiki boolean DEFAULT false NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT drawers_pkey PRIMARY KEY (id)
);

CREATE TABLE public.event_deliveries (
    id uuid NOT NULL,
    event_id character varying(64) NOT NULL,
    event_type character varying(64) NOT NULL,
    recipient_user_id uuid NOT NULL,
    channel character varying(32) NOT NULL,
    payload_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    delivery_status character varying(32) DEFAULT 'pending'::character varying NOT NULL,
    retry_count integer DEFAULT 0 NOT NULL,
    delivered_at timestamp with time zone,
    created_at timestamp with time zone NOT NULL,
    is_read boolean DEFAULT false NOT NULL,
    read_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT event_deliveries_pkey PRIMARY KEY (id)
);

CREATE TABLE public.external_identity_auth_sessions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    platform character varying(32) NOT NULL,
    state_hash character varying(64) NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    consumed_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT external_identity_auth_sessions_pkey PRIMARY KEY (id),
    CONSTRAINT external_identity_auth_sessions_state_hash_key UNIQUE (state_hash)
);

CREATE TABLE public.external_identity_links (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    platform character varying(32) NOT NULL,
    external_user_id character varying(255) NOT NULL,
    verified_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT ck_identity_platform CHECK (((platform)::text = ANY ((ARRAY['feishu_group'::character varying, 'feishu_dm'::character varying, 'wecom_group'::character varying, 'weixin_dm'::character varying, 'email'::character varying])::text[]))),
    CONSTRAINT external_identity_links_pkey PRIMARY KEY (id),
    CONSTRAINT uq_external_identity UNIQUE (tenant_id, platform, external_user_id)
);

CREATE TABLE public.insight_rules (
    id uuid NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    mount_id uuid NOT NULL,
    name character varying(120) NOT NULL,
    trigger_type character varying(16) DEFAULT 'event'::character varying NOT NULL,
    event_types_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    cron_expr character varying(64),
    drawer_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    keywords_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    prompt_instruction text DEFAULT ''::text NOT NULL,
    skill_id character varying(120),
    severity_threshold character varying(16) DEFAULT 'warning'::character varying NOT NULL,
    skip_if_empty boolean DEFAULT true NOT NULL,
    notify_channels_json jsonb DEFAULT '["in_app"]'::jsonb NOT NULL,
    target_group_binding_id uuid,
    cooldown_minutes integer DEFAULT 30 NOT NULL,
    daily_max_runs integer DEFAULT 20 NOT NULL,
    is_enabled boolean DEFAULT false NOT NULL,
    last_run_at timestamp with time zone,
    last_finding_at timestamp with time zone,
    last_run_status character varying(24) DEFAULT 'never'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_insight_rule_last_status CHECK (((last_run_status)::text = ANY ((ARRAY['never'::character varying, 'silent'::character varying, 'alerted'::character varying, 'budget_capped'::character varying, 'error'::character varying])::text[]))),
    CONSTRAINT ck_insight_rule_severity CHECK (((severity_threshold)::text = ANY ((ARRAY['info'::character varying, 'warning'::character varying, 'high'::character varying])::text[]))),
    CONSTRAINT ck_insight_rule_trigger CHECK (((trigger_type)::text = ANY ((ARRAY['event'::character varying, 'cron'::character varying])::text[]))),
    CONSTRAINT insight_rules_pkey PRIMARY KEY (id)
);

CREATE TABLE public.insight_runs (
    id uuid NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    rule_id uuid NOT NULL,
    mount_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    trigger_source character varying(16) DEFAULT 'event'::character varying NOT NULL,
    asset_id uuid,
    drawer_id uuid,
    status character varying(24) DEFAULT 'silent'::character varying NOT NULL,
    severity character varying(16) DEFAULT 'none'::character varying NOT NULL,
    finding_summary text DEFAULT ''::text NOT NULL,
    estimated_tokens integer DEFAULT 0 NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_insight_run_severity CHECK (((severity)::text = ANY ((ARRAY['none'::character varying, 'info'::character varying, 'warning'::character varying, 'high'::character varying])::text[]))),
    CONSTRAINT ck_insight_run_source CHECK (((trigger_source)::text = ANY ((ARRAY['event'::character varying, 'cron'::character varying, 'manual_test'::character varying])::text[]))),
    CONSTRAINT ck_insight_run_status CHECK (((status)::text = ANY ((ARRAY['silent'::character varying, 'alerted'::character varying, 'budget_capped'::character varying, 'acl_denied'::character varying, 'skipped_privacy'::character varying, 'error'::character varying])::text[]))),
    CONSTRAINT insight_runs_pkey PRIMARY KEY (id)
);

CREATE TABLE public.notification_subscriptions (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    drawer_id uuid,
    collection_id uuid,
    keywords_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    urgency_threshold character varying(32) DEFAULT 'normal'::character varying NOT NULL,
    channels_json jsonb DEFAULT '["sse"]'::jsonb NOT NULL,
    digest_cron character varying(64),
    is_enabled boolean DEFAULT true NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT notification_subscriptions_pkey PRIMARY KEY (id)
);

CREATE TABLE public.origin_records (
    id uuid NOT NULL,
    origin_uploader_id uuid NOT NULL,
    origin_drawer_id uuid NOT NULL,
    origin_filename character varying(255) NOT NULL,
    origin_sha256 character varying(64) NOT NULL,
    origin_channel character varying(32) DEFAULT 'web'::character varying NOT NULL,
    origin_agent_id uuid,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT origin_records_pkey PRIMARY KEY (id)
);

CREATE TABLE public.promotion_requests (
    id uuid NOT NULL,
    source_asset_id uuid NOT NULL,
    source_version_num integer NOT NULL,
    target_drawer_id uuid NOT NULL,
    target_collection_id uuid,
    target_existing_asset_id uuid,
    submitted_by uuid NOT NULL,
    via_agent_id uuid,
    status character varying(32) DEFAULT 'pending_stage1'::character varying NOT NULL,
    review_note text DEFAULT ''::text NOT NULL,
    created_at timestamp with time zone NOT NULL,
    decided_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT promotion_requests_pkey PRIMARY KEY (id)
);

CREATE TABLE public.quota_pools (
    id uuid NOT NULL,
    pool_type character varying(32) NOT NULL,
    owner_user_id uuid,
    parent_pool_id uuid,
    quota_limit_bytes bigint NOT NULL,
    allocated_to_children_bytes bigint DEFAULT '0'::bigint NOT NULL,
    used_bytes bigint DEFAULT '0'::bigint NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT quota_pools_pkey PRIMARY KEY (id)
);

CREATE TABLE public.skill_packages (
    id uuid NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    slug character varying(120) NOT NULL,
    name character varying(120) NOT NULL,
    category character varying(40) DEFAULT 'general'::character varying NOT NULL,
    summary character varying(400) DEFAULT ''::character varying NOT NULL,
    source_mount_id uuid,
    author_user_id uuid NOT NULL,
    role_preset character varying(32) DEFAULT 'default'::character varying NOT NULL,
    role_md_template text DEFAULT ''::text NOT NULL,
    skills_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    quick_prompts_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    patrol_templates_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    recommended_model_slot character varying(32) DEFAULT 'text_llm'::character varying NOT NULL,
    redaction_report_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    status character varying(24) DEFAULT 'draft'::character varying NOT NULL,
    reviewer_user_id uuid,
    review_note text DEFAULT ''::text NOT NULL,
    version_num integer DEFAULT 1 NOT NULL,
    clone_count integer DEFAULT 0 NOT NULL,
    tags_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    published_at timestamp with time zone,
    CONSTRAINT ck_skill_package_status CHECK (((status)::text = ANY ((ARRAY['draft'::character varying, 'pending_review'::character varying, 'published'::character varying, 'rejected'::character varying, 'archived'::character varying])::text[]))),
    CONSTRAINT skill_packages_pkey PRIMARY KEY (id),
    CONSTRAINT uq_skill_package_tenant_slug UNIQUE (tenant_id, slug)
);

CREATE TABLE public.steward_mounts (
    id uuid NOT NULL,
    name character varying(120) NOT NULL,
    mount_scope character varying(32) NOT NULL,
    runtime_type character varying(32) NOT NULL,
    persona_id uuid NOT NULL,
    service_agent_token_id uuid NOT NULL,
    allowed_scopes_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    allowed_extension_slots_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    status character varying(16) DEFAULT 'disabled'::character varying NOT NULL,
    last_heartbeat_at timestamp with time zone,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    owner_user_id uuid,
    model_provider_id uuid,
    model_override_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    entry_modes_json jsonb DEFAULT '["dm", "group"]'::jsonb NOT NULL,
    deleted_at timestamp with time zone,
    CONSTRAINT ck_mount_runtime CHECK ((((runtime_type)::text = ANY ((ARRAY['hermes'::character varying, 'muse'::character varying, 'custom'::character varying, 'self_runtime'::character varying])::text[])) AND (((mount_scope)::text = 'org_group'::text) OR (((mount_scope)::text = 'user_personal_hosted'::text) = ((runtime_type)::text = 'self_runtime'::text))))),
    CONSTRAINT ck_mount_scope CHECK (((mount_scope)::text = ANY ((ARRAY['org_group'::character varying, 'user_personal_hosted'::character varying, 'user_personal_byo'::character varying])::text[]))),
    CONSTRAINT ck_mount_status CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'disabled'::character varying])::text[]))),
    CONSTRAINT steward_mounts_pkey PRIMARY KEY (id),
    CONSTRAINT steward_mounts_service_agent_token_id_key UNIQUE (service_agent_token_id)
);

CREATE TABLE public.sub_admin_scopes (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    scope_type character varying(32) NOT NULL,
    target_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT sub_admin_scopes_pkey PRIMARY KEY (id),
    CONSTRAINT uq_sub_admin_scope UNIQUE (user_id, scope_type, target_id)
);

CREATE TABLE public.tenants (
    id uuid NOT NULL,
    slug character varying(64) NOT NULL,
    name character varying(120) NOT NULL,
    status character varying(16) DEFAULT 'active'::character varying NOT NULL,
    max_agents integer DEFAULT 50 NOT NULL,
    max_channel_accounts integer DEFAULT 20 NOT NULL,
    allow_employee_create_agent boolean DEFAULT true NOT NULL,
    allow_private_model_key boolean DEFAULT true NOT NULL,
    settings_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_tenant_max_agents CHECK ((max_agents >= 0)),
    CONSTRAINT ck_tenant_max_channel_accounts CHECK ((max_channel_accounts >= 0)),
    CONSTRAINT ck_tenant_status CHECK (((status)::text = ANY ((ARRAY['active'::character varying, 'disabled'::character varying])::text[]))),
    CONSTRAINT tenants_pkey PRIMARY KEY (id),
    CONSTRAINT uq_tenants_slug UNIQUE (slug)
);

CREATE TABLE public.user_group_members (
    id uuid NOT NULL,
    group_id uuid NOT NULL,
    user_id uuid NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT uq_group_user UNIQUE (group_id, user_id),
    CONSTRAINT user_group_members_pkey PRIMARY KEY (id)
);

CREATE TABLE public.user_groups (
    id uuid NOT NULL,
    name character varying(120) NOT NULL,
    description text DEFAULT ''::text NOT NULL,
    created_by uuid,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT uq_group_tenant_name UNIQUE (tenant_id, name),
    CONSTRAINT user_groups_pkey PRIMARY KEY (id)
);

CREATE TABLE public.user_notification_endpoints (
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    channel_type character varying(32) NOT NULL,
    target_config_json jsonb DEFAULT '{}'::jsonb NOT NULL,
    is_verified boolean DEFAULT false NOT NULL,
    is_enabled boolean DEFAULT true NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT user_notification_endpoints_pkey PRIMARY KEY (id)
);

CREATE TABLE public.user_notification_preferences (
    id uuid NOT NULL,
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    receive_normal_events boolean DEFAULT true NOT NULL,
    forward_to_agent boolean DEFAULT false NOT NULL,
    forward_to_feishu_dm boolean DEFAULT false NOT NULL,
    muted_drawer_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    throttle_window_minutes integer DEFAULT 15 NOT NULL,
    quiet_hours_json jsonb,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_user_pref_throttle_window CHECK (((throttle_window_minutes >= 0) AND (throttle_window_minutes <= 1440))),
    CONSTRAINT uq_user_notif_pref UNIQUE (tenant_id, user_id),
    CONSTRAINT user_notification_preferences_pkey PRIMARY KEY (id)
);

CREATE TABLE public.users (
    id uuid NOT NULL,
    username character varying(64) NOT NULL,
    email character varying(255) NOT NULL,
    password_hash character varying(255) NOT NULL,
    display_name character varying(120) NOT NULL,
    department_id uuid,
    global_role character varying(32) DEFAULT 'employee'::character varying NOT NULL,
    status character varying(32) DEFAULT 'active'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT uq_user_tenant_email UNIQUE (tenant_id, email),
    CONSTRAINT uq_user_tenant_username UNIQUE (tenant_id, username),
    CONSTRAINT users_pkey PRIMARY KEY (id)
);

CREATE TABLE public.web_chat_messages (
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    id uuid NOT NULL,
    session_id uuid NOT NULL,
    role character varying(16) NOT NULL,
    content text DEFAULT ''::text NOT NULL,
    citations_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    tool_calls_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    audit_log_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT web_chat_messages_pkey PRIMARY KEY (id)
);

CREATE TABLE public.web_chat_sessions (
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    title character varying(200) DEFAULT '新对话'::character varying NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    drawer_ids_json jsonb DEFAULT '[]'::jsonb NOT NULL,
    CONSTRAINT web_chat_sessions_pkey PRIMARY KEY (id)
);

CREATE TABLE public.wiki_citations (
    id uuid NOT NULL,
    wiki_page_id uuid NOT NULL,
    wiki_revision_id uuid NOT NULL,
    asset_id uuid NOT NULL,
    asset_version_id uuid NOT NULL,
    origin_id uuid NOT NULL,
    excerpt text DEFAULT ''::text NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT wiki_citations_pkey PRIMARY KEY (id)
);

CREATE TABLE public.wiki_pages (
    id uuid NOT NULL,
    drawer_id uuid NOT NULL,
    collection_id uuid,
    slug character varying(160) NOT NULL,
    title character varying(255) NOT NULL,
    page_type character varying(32) DEFAULT 'entity'::character varying NOT NULL,
    current_revision_id uuid,
    content_md text DEFAULT ''::text NOT NULL,
    locked_by_human boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone NOT NULL,
    updated_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    CONSTRAINT uq_drawer_wiki_slug UNIQUE (drawer_id, slug),
    CONSTRAINT wiki_pages_pkey PRIMARY KEY (id)
);

CREATE TABLE public.wiki_revisions (
    id uuid NOT NULL,
    wiki_page_id uuid NOT NULL,
    revision_num integer NOT NULL,
    author_user_id uuid,
    via_agent_id uuid,
    is_ai_generated boolean DEFAULT false NOT NULL,
    content_md text NOT NULL,
    diff_patch text DEFAULT ''::text NOT NULL,
    change_summary text DEFAULT ''::text NOT NULL,
    status character varying(32) DEFAULT 'committed'::character varying NOT NULL,
    created_at timestamp with time zone NOT NULL,
    tenant_id uuid DEFAULT '00000000-0000-0000-0000-000000000001'::uuid NOT NULL,
    base_revision_id uuid,
    CONSTRAINT uq_wiki_revision_page_num UNIQUE (wiki_page_id, revision_num),
    CONSTRAINT wiki_revisions_pkey PRIMARY KEY (id)
);

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_applicant_user_id_fkey FOREIGN KEY (applicant_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_decided_by_user_id_fkey FOREIGN KEY (decided_by_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT access_requests_stage1_by_user_id_fkey FOREIGN KEY (stage1_by_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.agent_assignments
    ADD CONSTRAINT agent_assignments_assigned_by_fkey FOREIGN KEY (assigned_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.agent_assignments
    ADD CONSTRAINT agent_assignments_mount_id_fkey FOREIGN KEY (mount_id) REFERENCES public.steward_mounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_assignments
    ADD CONSTRAINT agent_assignments_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_channel_accounts
    ADD CONSTRAINT agent_channel_accounts_mount_id_fkey FOREIGN KEY (mount_id) REFERENCES public.steward_mounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_delegation_grants
    ADD CONSTRAINT agent_delegation_grants_agent_token_id_fkey FOREIGN KEY (agent_token_id) REFERENCES public.agent_tokens(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_delegation_grants
    ADD CONSTRAINT agent_delegation_grants_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.agent_personas
    ADD CONSTRAINT agent_personas_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.agent_personas
    ADD CONSTRAINT agent_personas_preferred_model_id_fkey FOREIGN KEY (preferred_model_id) REFERENCES public.ai_model_providers(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.agent_tokens
    ADD CONSTRAINT agent_tokens_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.ai_model_providers
    ADD CONSTRAINT ai_model_providers_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT asset_nodes_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT asset_nodes_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT asset_nodes_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT asset_nodes_origin_id_fkey FOREIGN KEY (origin_id) REFERENCES public.origin_records(id);

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT asset_nodes_parent_asset_id_fkey FOREIGN KEY (parent_asset_id) REFERENCES public.asset_nodes(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_forwarded_asset_id_fkey FOREIGN KEY (forwarded_asset_id) REFERENCES public.asset_nodes(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_origin_id_fkey FOREIGN KEY (origin_id) REFERENCES public.origin_records(id);

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_sender_user_id_fkey FOREIGN KEY (sender_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_share_id_fkey FOREIGN KEY (share_id) REFERENCES public.asset_shares(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_source_asset_id_fkey FOREIGN KEY (source_asset_id) REFERENCES public.asset_nodes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_source_drawer_id_fkey FOREIGN KEY (source_drawer_id) REFERENCES public.drawers(id);

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT asset_relays_target_drawer_id_fkey FOREIGN KEY (target_drawer_id) REFERENCES public.drawers(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.asset_shares
    ADD CONSTRAINT asset_shares_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.asset_nodes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.asset_shares
    ADD CONSTRAINT asset_shares_shared_by_fkey FOREIGN KEY (shared_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_shares
    ADD CONSTRAINT asset_shares_target_user_id_fkey FOREIGN KEY (target_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.asset_versions
    ADD CONSTRAINT asset_versions_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.asset_nodes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.asset_versions
    ADD CONSTRAINT asset_versions_editor_user_id_fkey FOREIGN KEY (editor_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.asset_versions
    ADD CONSTRAINT asset_versions_parent_version_id_fkey FOREIGN KEY (parent_version_id) REFERENCES public.asset_versions(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.assistant_schedules
    ADD CONSTRAINT assistant_schedules_assistant_id_fkey FOREIGN KEY (assistant_id) REFERENCES public.steward_mounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.assistant_schedules
    ADD CONSTRAINT assistant_schedules_binding_id_fkey FOREIGN KEY (binding_id) REFERENCES public.channel_bindings(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.assistant_schedules
    ADD CONSTRAINT assistant_schedules_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.assistant_schedules
    ADD CONSTRAINT assistant_schedules_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT audit_logs_actor_user_id_fkey FOREIGN KEY (actor_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.audit_penetration_tickets
    ADD CONSTRAINT audit_penetration_tickets_requested_by_user_id_fkey FOREIGN KEY (requested_by_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.audit_penetration_tickets
    ADD CONSTRAINT audit_penetration_tickets_target_user_id_fkey FOREIGN KEY (target_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.channel_bindings
    ADD CONSTRAINT channel_bindings_external_identity_link_id_fkey FOREIGN KEY (external_identity_link_id) REFERENCES public.external_identity_links(id);

ALTER TABLE ONLY public.channel_bindings
    ADD CONSTRAINT channel_bindings_primary_broadcaster_mount_id_fkey FOREIGN KEY (primary_broadcaster_mount_id) REFERENCES public.steward_mounts(id);

ALTER TABLE ONLY public.channel_delivery_logs
    ADD CONSTRAINT channel_delivery_logs_binding_id_fkey FOREIGN KEY (binding_id) REFERENCES public.channel_bindings(id);

ALTER TABLE ONLY public.channel_delivery_logs
    ADD CONSTRAINT channel_delivery_logs_mount_id_fkey FOREIGN KEY (mount_id) REFERENCES public.steward_mounts(id);

ALTER TABLE ONLY public.collection_grants
    ADD CONSTRAINT collection_grants_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collection_grants
    ADD CONSTRAINT collection_grants_granted_by_fkey FOREIGN KEY (granted_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT collections_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.collections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.departments
    ADD CONSTRAINT departments_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.departments(id);

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.asset_nodes(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT document_chunks_wiki_page_id_fkey FOREIGN KEY (wiki_page_id) REFERENCES public.wiki_pages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.drawer_grants
    ADD CONSTRAINT drawer_grants_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.drawer_grants
    ADD CONSTRAINT drawer_grants_granted_by_fkey FOREIGN KEY (granted_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.drawers
    ADD CONSTRAINT drawers_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.drawers
    ADD CONSTRAINT drawers_quota_pool_id_fkey FOREIGN KEY (quota_pool_id) REFERENCES public.quota_pools(id);

ALTER TABLE ONLY public.event_deliveries
    ADD CONSTRAINT event_deliveries_recipient_user_id_fkey FOREIGN KEY (recipient_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.external_identity_auth_sessions
    ADD CONSTRAINT external_identity_auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.external_identity_links
    ADD CONSTRAINT external_identity_links_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.access_requests
    ADD CONSTRAINT fk_access_requests_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_assignments
    ADD CONSTRAINT fk_agent_assignments_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_channel_accounts
    ADD CONSTRAINT fk_agent_channel_accounts_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_delegation_grants
    ADD CONSTRAINT fk_agent_delegation_grants_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_personas
    ADD CONSTRAINT fk_agent_personas_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.agent_tokens
    ADD CONSTRAINT fk_agent_tokens_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.ai_model_providers
    ADD CONSTRAINT fk_ai_model_providers_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.asset_nodes
    ADD CONSTRAINT fk_asset_nodes_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.asset_relays
    ADD CONSTRAINT fk_asset_relays_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.asset_shares
    ADD CONSTRAINT fk_asset_shares_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.asset_versions
    ADD CONSTRAINT fk_asset_versions_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.audit_logs
    ADD CONSTRAINT fk_audit_logs_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.audit_penetration_tickets
    ADD CONSTRAINT fk_audit_penetration_tickets_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.channel_bindings
    ADD CONSTRAINT fk_channel_bindings_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.channel_delivery_logs
    ADD CONSTRAINT fk_channel_delivery_logs_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.collection_grants
    ADD CONSTRAINT fk_collection_grants_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.collections
    ADD CONSTRAINT fk_collections_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.departments
    ADD CONSTRAINT fk_departments_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.document_chunks
    ADD CONSTRAINT fk_document_chunks_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.drawer_grants
    ADD CONSTRAINT fk_drawer_grants_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.drawers
    ADD CONSTRAINT fk_drawers_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.event_deliveries
    ADD CONSTRAINT fk_event_deliveries_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.external_identity_auth_sessions
    ADD CONSTRAINT fk_external_identity_auth_sessions_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.external_identity_links
    ADD CONSTRAINT fk_external_identity_links_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.insight_rules
    ADD CONSTRAINT fk_insight_rules_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT fk_insight_runs_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT fk_notification_subscriptions_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.origin_records
    ADD CONSTRAINT fk_origin_records_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT fk_promotion_requests_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.quota_pools
    ADD CONSTRAINT fk_quota_pools_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.skill_packages
    ADD CONSTRAINT fk_skill_packages_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.steward_mounts
    ADD CONSTRAINT fk_steward_mounts_model_provider_id FOREIGN KEY (model_provider_id) REFERENCES public.ai_model_providers(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.steward_mounts
    ADD CONSTRAINT fk_steward_mounts_owner_user_id FOREIGN KEY (owner_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.steward_mounts
    ADD CONSTRAINT fk_steward_mounts_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.sub_admin_scopes
    ADD CONSTRAINT fk_sub_admin_scopes_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_group_members
    ADD CONSTRAINT fk_user_group_members_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_groups
    ADD CONSTRAINT fk_user_groups_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_notification_endpoints
    ADD CONSTRAINT fk_user_notification_endpoints_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT fk_users_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.web_chat_messages
    ADD CONSTRAINT fk_web_chat_messages_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.web_chat_sessions
    ADD CONSTRAINT fk_web_chat_sessions_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT fk_wiki_citations_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.wiki_pages
    ADD CONSTRAINT fk_wiki_pages_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.wiki_revisions
    ADD CONSTRAINT fk_wiki_revisions_tenant_id FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.insight_rules
    ADD CONSTRAINT insight_rules_mount_id_fkey FOREIGN KEY (mount_id) REFERENCES public.steward_mounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.insight_rules
    ADD CONSTRAINT insight_rules_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.insight_rules
    ADD CONSTRAINT insight_rules_target_group_binding_id_fkey FOREIGN KEY (target_group_binding_id) REFERENCES public.channel_bindings(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT insight_runs_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.asset_nodes(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT insight_runs_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT insight_runs_mount_id_fkey FOREIGN KEY (mount_id) REFERENCES public.steward_mounts(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT insight_runs_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.insight_runs
    ADD CONSTRAINT insight_runs_rule_id_fkey FOREIGN KEY (rule_id) REFERENCES public.insight_rules(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.notification_subscriptions
    ADD CONSTRAINT notification_subscriptions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.origin_records
    ADD CONSTRAINT origin_records_origin_drawer_id_fkey FOREIGN KEY (origin_drawer_id) REFERENCES public.drawers(id);

ALTER TABLE ONLY public.origin_records
    ADD CONSTRAINT origin_records_origin_uploader_id_fkey FOREIGN KEY (origin_uploader_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT promotion_requests_source_asset_id_fkey FOREIGN KEY (source_asset_id) REFERENCES public.asset_nodes(id);

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT promotion_requests_submitted_by_fkey FOREIGN KEY (submitted_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT promotion_requests_target_collection_id_fkey FOREIGN KEY (target_collection_id) REFERENCES public.collections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT promotion_requests_target_drawer_id_fkey FOREIGN KEY (target_drawer_id) REFERENCES public.drawers(id);

ALTER TABLE ONLY public.promotion_requests
    ADD CONSTRAINT promotion_requests_target_existing_asset_id_fkey FOREIGN KEY (target_existing_asset_id) REFERENCES public.asset_nodes(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.quota_pools
    ADD CONSTRAINT quota_pools_owner_user_id_fkey FOREIGN KEY (owner_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.quota_pools
    ADD CONSTRAINT quota_pools_parent_pool_id_fkey FOREIGN KEY (parent_pool_id) REFERENCES public.quota_pools(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.skill_packages
    ADD CONSTRAINT skill_packages_author_user_id_fkey FOREIGN KEY (author_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.skill_packages
    ADD CONSTRAINT skill_packages_reviewer_user_id_fkey FOREIGN KEY (reviewer_user_id) REFERENCES public.users(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.skill_packages
    ADD CONSTRAINT skill_packages_source_mount_id_fkey FOREIGN KEY (source_mount_id) REFERENCES public.steward_mounts(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.steward_mounts
    ADD CONSTRAINT steward_mounts_persona_id_fkey FOREIGN KEY (persona_id) REFERENCES public.agent_personas(id);

ALTER TABLE ONLY public.steward_mounts
    ADD CONSTRAINT steward_mounts_service_agent_token_id_fkey FOREIGN KEY (service_agent_token_id) REFERENCES public.agent_tokens(id);

ALTER TABLE ONLY public.sub_admin_scopes
    ADD CONSTRAINT sub_admin_scopes_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_group_members
    ADD CONSTRAINT user_group_members_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.user_groups(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_group_members
    ADD CONSTRAINT user_group_members_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_groups
    ADD CONSTRAINT user_groups_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.users(id);

ALTER TABLE ONLY public.user_notification_endpoints
    ADD CONSTRAINT user_notification_endpoints_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.user_notification_preferences
    ADD CONSTRAINT user_notification_preferences_tenant_id_fkey FOREIGN KEY (tenant_id) REFERENCES public.tenants(id) ON DELETE RESTRICT;

ALTER TABLE ONLY public.user_notification_preferences
    ADD CONSTRAINT user_notification_preferences_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_department_id_fkey FOREIGN KEY (department_id) REFERENCES public.departments(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.web_chat_messages
    ADD CONSTRAINT web_chat_messages_session_id_fkey FOREIGN KEY (session_id) REFERENCES public.web_chat_sessions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.web_chat_sessions
    ADD CONSTRAINT web_chat_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT wiki_citations_asset_id_fkey FOREIGN KEY (asset_id) REFERENCES public.asset_nodes(id);

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT wiki_citations_asset_version_id_fkey FOREIGN KEY (asset_version_id) REFERENCES public.asset_versions(id);

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT wiki_citations_origin_id_fkey FOREIGN KEY (origin_id) REFERENCES public.origin_records(id);

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT wiki_citations_wiki_page_id_fkey FOREIGN KEY (wiki_page_id) REFERENCES public.wiki_pages(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.wiki_citations
    ADD CONSTRAINT wiki_citations_wiki_revision_id_fkey FOREIGN KEY (wiki_revision_id) REFERENCES public.wiki_revisions(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.wiki_pages
    ADD CONSTRAINT wiki_pages_collection_id_fkey FOREIGN KEY (collection_id) REFERENCES public.collections(id) ON DELETE SET NULL;

ALTER TABLE ONLY public.wiki_pages
    ADD CONSTRAINT wiki_pages_drawer_id_fkey FOREIGN KEY (drawer_id) REFERENCES public.drawers(id) ON DELETE CASCADE;

ALTER TABLE ONLY public.wiki_revisions
    ADD CONSTRAINT wiki_revisions_author_user_id_fkey FOREIGN KEY (author_user_id) REFERENCES public.users(id);

ALTER TABLE ONLY public.wiki_revisions
    ADD CONSTRAINT wiki_revisions_wiki_page_id_fkey FOREIGN KEY (wiki_page_id) REFERENCES public.wiki_pages(id) ON DELETE CASCADE;

CREATE INDEX ix_access_requests_applicant_user_id ON public.access_requests USING btree (applicant_user_id);

CREATE INDEX ix_access_requests_drawer_id ON public.access_requests USING btree (drawer_id);

CREATE INDEX ix_access_requests_status ON public.access_requests USING btree (status);

CREATE INDEX ix_access_requests_status_created ON public.access_requests USING btree (status, created_at);

CREATE INDEX ix_access_requests_tenant_id ON public.access_requests USING btree (tenant_id);

CREATE INDEX ix_agent_assignment_tenant_mount ON public.agent_assignments USING btree (tenant_id, mount_id);

CREATE INDEX ix_agent_assignments_mount_id ON public.agent_assignments USING btree (mount_id);

CREATE INDEX ix_agent_assignments_tenant_id ON public.agent_assignments USING btree (tenant_id);

CREATE INDEX ix_agent_assignments_user_id ON public.agent_assignments USING btree (user_id);

CREATE INDEX ix_agent_channel_accounts_mount_id ON public.agent_channel_accounts USING btree (mount_id);

CREATE INDEX ix_agent_channel_accounts_tenant_id ON public.agent_channel_accounts USING btree (tenant_id);

CREATE INDEX ix_agent_delegation_grants_agent_token_id ON public.agent_delegation_grants USING btree (agent_token_id);

CREATE INDEX ix_agent_delegation_grants_tenant_id ON public.agent_delegation_grants USING btree (tenant_id);

CREATE INDEX ix_agent_delegation_grants_user_id ON public.agent_delegation_grants USING btree (user_id);

CREATE INDEX ix_agent_personas_owner_user_id ON public.agent_personas USING btree (owner_user_id);

CREATE INDEX ix_agent_personas_tenant_id ON public.agent_personas USING btree (tenant_id);

CREATE INDEX ix_agent_tokens_tenant_id ON public.agent_tokens USING btree (tenant_id);

CREATE INDEX ix_agent_tokens_user_id ON public.agent_tokens USING btree (user_id);

CREATE INDEX ix_ai_model_providers_capability_slot ON public.ai_model_providers USING btree (capability_slot);

CREATE INDEX ix_ai_model_providers_tenant_id ON public.ai_model_providers USING btree (tenant_id);

CREATE INDEX ix_asset_nodes_collection_id ON public.asset_nodes USING btree (collection_id);

CREATE INDEX ix_asset_nodes_drawer_deleted_updated ON public.asset_nodes USING btree (drawer_id, is_deleted, updated_at);

CREATE INDEX ix_asset_nodes_drawer_id ON public.asset_nodes USING btree (drawer_id);

CREATE INDEX ix_asset_nodes_origin_id ON public.asset_nodes USING btree (origin_id);

CREATE INDEX ix_asset_nodes_parent_asset_id ON public.asset_nodes USING btree (parent_asset_id);

CREATE INDEX ix_asset_nodes_publish_status ON public.asset_nodes USING btree (publish_status);

CREATE INDEX ix_asset_nodes_tenant_id ON public.asset_nodes USING btree (tenant_id);

CREATE INDEX ix_asset_relays_origin_id ON public.asset_relays USING btree (origin_id);

CREATE INDEX ix_asset_relays_recipient_status ON public.asset_relays USING btree (recipient_user_id, status);

CREATE INDEX ix_asset_relays_recipient_user_id ON public.asset_relays USING btree (recipient_user_id);

CREATE INDEX ix_asset_relays_sender_status ON public.asset_relays USING btree (sender_user_id, status);

CREATE INDEX ix_asset_relays_sender_user_id ON public.asset_relays USING btree (sender_user_id);

CREATE INDEX ix_asset_relays_source_asset_id ON public.asset_relays USING btree (source_asset_id);

CREATE INDEX ix_asset_relays_tenant_id ON public.asset_relays USING btree (tenant_id);

CREATE INDEX ix_asset_shares_asset_id ON public.asset_shares USING btree (asset_id);

CREATE INDEX ix_asset_shares_relay_id ON public.asset_shares USING btree (relay_id);

CREATE INDEX ix_asset_shares_target_user_id ON public.asset_shares USING btree (target_user_id);

CREATE INDEX ix_asset_shares_tenant_id ON public.asset_shares USING btree (tenant_id);

CREATE INDEX ix_asset_versions_asset_id ON public.asset_versions USING btree (asset_id);

CREATE INDEX ix_asset_versions_blob_sha256 ON public.asset_versions USING btree (blob_sha256);

CREATE INDEX ix_asset_versions_tenant_id ON public.asset_versions USING btree (tenant_id);

CREATE INDEX ix_assistant_schedule_due ON public.assistant_schedules USING btree (tenant_id, status, next_run_at);

CREATE INDEX ix_assistant_schedules_assistant_id ON public.assistant_schedules USING btree (assistant_id);

CREATE INDEX ix_assistant_schedules_binding_id ON public.assistant_schedules USING btree (binding_id);

CREATE INDEX ix_assistant_schedules_next_run_at ON public.assistant_schedules USING btree (next_run_at);

CREATE INDEX ix_assistant_schedules_tenant_id ON public.assistant_schedules USING btree (tenant_id);

CREATE INDEX ix_audit_logs_action ON public.audit_logs USING btree (action);

CREATE INDEX ix_audit_logs_actor_user_id ON public.audit_logs USING btree (actor_user_id);

CREATE INDEX ix_audit_logs_agent_token_id ON public.audit_logs USING btree (agent_token_id);

CREATE INDEX ix_audit_logs_drawer_id ON public.audit_logs USING btree (drawer_id);

CREATE INDEX ix_audit_logs_occurred_at ON public.audit_logs USING btree (occurred_at);

CREATE INDEX ix_audit_logs_origin_id ON public.audit_logs USING btree (origin_id);

CREATE INDEX ix_audit_logs_target_id ON public.audit_logs USING btree (target_id);

CREATE INDEX ix_audit_logs_tenant_id ON public.audit_logs USING btree (tenant_id);

CREATE INDEX ix_audit_penetration_tickets_tenant_id ON public.audit_penetration_tickets USING btree (tenant_id);

CREATE INDEX ix_channel_bindings_tenant_id ON public.channel_bindings USING btree (tenant_id);

CREATE INDEX ix_channel_delivery_logs_tenant_id ON public.channel_delivery_logs USING btree (tenant_id);

CREATE INDEX ix_collection_grants_collection_id ON public.collection_grants USING btree (collection_id);

CREATE INDEX ix_collection_grants_subject_id ON public.collection_grants USING btree (subject_id);

CREATE INDEX ix_collection_grants_tenant_id ON public.collection_grants USING btree (tenant_id);

CREATE INDEX ix_collections_drawer_id ON public.collections USING btree (drawer_id);

CREATE INDEX ix_collections_parent_id ON public.collections USING btree (parent_id);

CREATE INDEX ix_collections_tenant_id ON public.collections USING btree (tenant_id);

CREATE INDEX ix_delivery_binding_created ON public.channel_delivery_logs USING btree (binding_id, created_at);

CREATE INDEX ix_departments_tenant_id ON public.departments USING btree (tenant_id);

CREATE INDEX ix_document_chunks_asset_id ON public.document_chunks USING btree (asset_id);

CREATE INDEX ix_document_chunks_collection_id ON public.document_chunks USING btree (collection_id);

CREATE INDEX ix_document_chunks_content_trgm ON public.document_chunks USING gin (content_text public.gin_trgm_ops);

CREATE INDEX ix_document_chunks_drawer_id ON public.document_chunks USING btree (drawer_id);

CREATE INDEX ix_document_chunks_tenant_id ON public.document_chunks USING btree (tenant_id);

CREATE INDEX ix_drawer_grants_drawer_id ON public.drawer_grants USING btree (drawer_id);

CREATE INDEX ix_drawer_grants_subject_id ON public.drawer_grants USING btree (subject_id);

CREATE INDEX ix_drawer_grants_tenant_id ON public.drawer_grants USING btree (tenant_id);

CREATE INDEX ix_drawers_drawer_type ON public.drawers USING btree (drawer_type);

CREATE INDEX ix_drawers_owner_user_id ON public.drawers USING btree (owner_user_id);

CREATE INDEX ix_drawers_quota_pool_id ON public.drawers USING btree (quota_pool_id);

CREATE INDEX ix_drawers_tenant_id ON public.drawers USING btree (tenant_id);

CREATE INDEX ix_event_deliveries_event_id ON public.event_deliveries USING btree (event_id);

CREATE INDEX ix_event_deliveries_event_type ON public.event_deliveries USING btree (event_type);

CREATE INDEX ix_event_deliveries_recipient_user_id ON public.event_deliveries USING btree (recipient_user_id);

CREATE INDEX ix_event_deliveries_tenant_id ON public.event_deliveries USING btree (tenant_id);

CREATE INDEX ix_event_deliveries_user_read_created ON public.event_deliveries USING btree (recipient_user_id, is_read, created_at);

CREATE INDEX ix_external_identity_auth_sessions_tenant_id ON public.external_identity_auth_sessions USING btree (tenant_id);

CREATE INDEX ix_external_identity_auth_sessions_user_id ON public.external_identity_auth_sessions USING btree (user_id);

CREATE INDEX ix_external_identity_links_tenant_id ON public.external_identity_links USING btree (tenant_id);

CREATE INDEX ix_external_identity_links_user_id ON public.external_identity_links USING btree (user_id);

CREATE INDEX ix_insight_rules_mount_id ON public.insight_rules USING btree (mount_id);

CREATE INDEX ix_insight_rules_owner_enabled ON public.insight_rules USING btree (owner_user_id, is_enabled);

CREATE INDEX ix_insight_rules_owner_user_id ON public.insight_rules USING btree (owner_user_id);

CREATE INDEX ix_insight_rules_tenant_id ON public.insight_rules USING btree (tenant_id);

CREATE INDEX ix_insight_rules_trigger_enabled ON public.insight_rules USING btree (trigger_type, is_enabled);

CREATE INDEX ix_insight_runs_mount_id ON public.insight_runs USING btree (mount_id);

CREATE INDEX ix_insight_runs_owner_user_id ON public.insight_runs USING btree (owner_user_id);

CREATE INDEX ix_insight_runs_rule_created ON public.insight_runs USING btree (rule_id, created_at);

CREATE INDEX ix_insight_runs_rule_id ON public.insight_runs USING btree (rule_id);

CREATE INDEX ix_insight_runs_tenant_id ON public.insight_runs USING btree (tenant_id);

CREATE INDEX ix_notification_subscriptions_tenant_id ON public.notification_subscriptions USING btree (tenant_id);

CREATE INDEX ix_notification_subscriptions_user_id ON public.notification_subscriptions USING btree (user_id);

CREATE INDEX ix_origin_records_origin_sha256 ON public.origin_records USING btree (origin_sha256);

CREATE INDEX ix_origin_records_tenant_id ON public.origin_records USING btree (tenant_id);

CREATE INDEX ix_promotion_requests_tenant_id ON public.promotion_requests USING btree (tenant_id);

CREATE INDEX ix_quota_pools_owner_user_id ON public.quota_pools USING btree (owner_user_id);

CREATE INDEX ix_quota_pools_parent_pool_id ON public.quota_pools USING btree (parent_pool_id);

CREATE INDEX ix_quota_pools_tenant_id ON public.quota_pools USING btree (tenant_id);

CREATE INDEX ix_skill_packages_author_user_id ON public.skill_packages USING btree (author_user_id);

CREATE INDEX ix_skill_packages_tenant_id ON public.skill_packages USING btree (tenant_id);

CREATE INDEX ix_skill_packages_tenant_status ON public.skill_packages USING btree (tenant_id, status);

CREATE INDEX ix_steward_mounts_model_provider_id ON public.steward_mounts USING btree (model_provider_id);

CREATE INDEX ix_steward_mounts_owner_user_id ON public.steward_mounts USING btree (owner_user_id);

CREATE INDEX ix_steward_mounts_persona_id ON public.steward_mounts USING btree (persona_id);

CREATE INDEX ix_steward_mounts_tenant_id ON public.steward_mounts USING btree (tenant_id);

CREATE INDEX ix_sub_admin_scopes_tenant_id ON public.sub_admin_scopes USING btree (tenant_id);

CREATE INDEX ix_sub_admin_scopes_user_id ON public.sub_admin_scopes USING btree (user_id);

CREATE INDEX ix_user_group_members_group_id ON public.user_group_members USING btree (group_id);

CREATE INDEX ix_user_group_members_tenant_id ON public.user_group_members USING btree (tenant_id);

CREATE INDEX ix_user_group_members_user_id ON public.user_group_members USING btree (user_id);

CREATE INDEX ix_user_groups_tenant_id ON public.user_groups USING btree (tenant_id);

CREATE INDEX ix_user_notification_endpoints_tenant_id ON public.user_notification_endpoints USING btree (tenant_id);

CREATE INDEX ix_user_notification_endpoints_user_id ON public.user_notification_endpoints USING btree (user_id);

CREATE INDEX ix_user_notification_preferences_tenant_id ON public.user_notification_preferences USING btree (tenant_id);

CREATE INDEX ix_user_notification_preferences_user_id ON public.user_notification_preferences USING btree (user_id);

CREATE INDEX ix_users_department_id ON public.users USING btree (department_id);

CREATE INDEX ix_users_email ON public.users USING btree (email);

CREATE INDEX ix_users_tenant_id ON public.users USING btree (tenant_id);

CREATE INDEX ix_users_username ON public.users USING btree (username);

CREATE INDEX ix_web_chat_messages_session_id ON public.web_chat_messages USING btree (session_id);

CREATE INDEX ix_web_chat_messages_tenant_id ON public.web_chat_messages USING btree (tenant_id);

CREATE INDEX ix_web_chat_sessions_tenant_id ON public.web_chat_sessions USING btree (tenant_id);

CREATE INDEX ix_web_chat_sessions_user_id ON public.web_chat_sessions USING btree (user_id);

CREATE INDEX ix_wiki_citations_tenant_id ON public.wiki_citations USING btree (tenant_id);

CREATE INDEX ix_wiki_citations_wiki_page_id ON public.wiki_citations USING btree (wiki_page_id);

CREATE INDEX ix_wiki_pages_collection_id ON public.wiki_pages USING btree (collection_id);

CREATE INDEX ix_wiki_pages_drawer_id ON public.wiki_pages USING btree (drawer_id);

CREATE INDEX ix_wiki_pages_tenant_id ON public.wiki_pages USING btree (tenant_id);

CREATE INDEX ix_wiki_revisions_tenant_id ON public.wiki_revisions USING btree (tenant_id);

CREATE INDEX ix_wiki_revisions_wiki_page_id ON public.wiki_revisions USING btree (wiki_page_id);

CREATE UNIQUE INDEX ix_agent_tokens_token_hash ON public.agent_tokens USING btree (token_hash);

CREATE UNIQUE INDEX uq_asset_share_relay ON public.asset_shares USING btree (relay_id) WHERE (relay_id IS NOT NULL);

CREATE UNIQUE INDEX uq_asset_share_user_manual ON public.asset_shares USING btree (asset_id, target_user_id) WHERE (relay_id IS NULL);

CREATE UNIQUE INDEX uq_document_chunk_asset_idx ON public.document_chunks USING btree (asset_version_id, chunk_index) WHERE ((asset_version_id IS NOT NULL) AND (wiki_page_id IS NULL));

CREATE UNIQUE INDEX uq_document_chunk_wiki_idx ON public.document_chunks USING btree (wiki_page_id, chunk_index) WHERE (wiki_page_id IS NOT NULL);

CREATE UNIQUE INDEX uq_quota_pool_org_public_active ON public.quota_pools USING btree (tenant_id, pool_type) WHERE (((pool_type)::text = 'org_public'::text) AND ((status)::text = 'active'::text));

CREATE FUNCTION public.reject_audit_mutation() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only';
        END;
        $$;

CREATE TRIGGER audit_append_only BEFORE DELETE OR UPDATE OR TRUNCATE ON public.audit_logs FOR EACH STATEMENT EXECUTE FUNCTION public.reject_audit_mutation();
