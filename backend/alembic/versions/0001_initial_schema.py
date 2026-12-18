"""Initial enterprise drawer hub schema v0.2

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-18 00:00:00
"""
from typing import Sequence, Union

import pgvector.sqlalchemy
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "departments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, unique=True),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id"), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("username", sa.String(64), nullable=False, unique=True),
        sa.Column("email", sa.String(255), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True),
        sa.Column("global_role", sa.String(32), nullable=False, server_default="employee"),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_users_username", "users", ["username"])
    op.create_index("ix_users_email", "users", ["email"])
    op.create_index("ix_users_department_id", "users", ["department_id"])

    op.create_table(
        "user_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False, unique=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "user_group_members",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("user_groups.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("group_id", "user_id", name="uq_group_user"),
    )
    op.create_index("ix_user_group_members_group_id", "user_group_members", ["group_id"])
    op.create_index("ix_user_group_members_user_id", "user_group_members", ["user_id"])

    op.create_table(
        "sub_admin_scopes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope_type", sa.String(32), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "scope_type", "target_id", name="uq_sub_admin_scope"),
    )
    op.create_index("ix_sub_admin_scopes_user_id", "sub_admin_scopes", ["user_id"])

    op.create_table(
        "audit_penetration_tickets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("target_drawer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("ticket_type", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "quota_pools",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("pool_type", sa.String(32), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("parent_pool_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("quota_pools.id", ondelete="SET NULL"), nullable=True),
        sa.Column("quota_limit_bytes", sa.BigInteger(), nullable=False),
        sa.Column("allocated_to_children_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("used_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_quota_pools_owner_user_id", "quota_pools", ["owner_user_id"])
    op.create_index("ix_quota_pools_parent_pool_id", "quota_pools", ["parent_pool_id"])

    op.create_table(
        "drawers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("drawer_type", sa.String(32), nullable=False),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("quota_pool_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("quota_pools.id"), nullable=False),
        sa.Column("visibility_mode", sa.String(32), nullable=False, server_default="hidden"),
        sa.Column("join_policy", sa.String(32), nullable=False, server_default="private"),
        sa.Column("governance_mode", sa.String(32), nullable=False, server_default="none"),
        sa.Column("publish_policy", sa.String(32), nullable=False, server_default="auto_publish"),
        sa.Column("ai_privacy_mode", sa.String(32), nullable=False, server_default="cloud_allowed"),
        sa.Column("wiki_schema_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("acl_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_drawers_drawer_type", "drawers", ["drawer_type"])
    op.create_index("ix_drawers_owner_user_id", "drawers", ["owner_user_id"])
    op.create_index("ix_drawers_quota_pool_id", "drawers", ["quota_pool_id"])

    op.create_table(
        "drawer_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject_type", sa.String(24), nullable=False),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(32), nullable=False),
        sa.Column("atomic_overrides_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("drawer_id", "subject_type", "subject_id", name="uq_drawer_subject"),
    )
    op.create_index("ix_drawer_grants_drawer_id", "drawer_grants", ["drawer_id"])
    op.create_index("ix_drawer_grants_subject_id", "drawer_grants", ["subject_id"])

    op.create_table(
        "collections",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("collection_kind", sa.String(32), nullable=False, server_default="general"),
        sa.Column("custom_schema_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_collections_drawer_id", "collections", ["drawer_id"])
    op.create_index("ix_collections_parent_id", "collections", ["parent_id"])

    op.create_table(
        "collection_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject_type", sa.String(24), nullable=False),
        sa.Column("subject_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("effect", sa.String(16), nullable=False, server_default="allow"),
        sa.Column("role", sa.String(32), nullable=True),
        sa.Column("atomic_overrides_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("granted_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("collection_id", "subject_type", "subject_id", name="uq_collection_subject"),
    )
    op.create_index("ix_collection_grants_collection_id", "collection_grants", ["collection_id"])
    op.create_index("ix_collection_grants_subject_id", "collection_grants", ["subject_id"])

    op.create_table(
        "access_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("applicant_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("requested_role", sa.String(32), nullable=False, server_default="viewer_download"),
        sa.Column("requested_expires_days", sa.Integer(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("stage1_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_by_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("decided_via_agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_access_requests_drawer_id", "access_requests", ["drawer_id"])
    op.create_index("ix_access_requests_applicant_user_id", "access_requests", ["applicant_user_id"])
    op.create_index("ix_access_requests_status", "access_requests", ["status"])

    op.create_table(
        "origin_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("origin_uploader_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("origin_drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id"), nullable=False),
        sa.Column("origin_filename", sa.String(255), nullable=False),
        sa.Column("origin_sha256", sa.String(64), nullable=False),
        sa.Column("origin_channel", sa.String(32), nullable=False, server_default="web"),
        sa.Column("origin_agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_origin_records_origin_sha256", "origin_records", ["origin_sha256"])

    op.create_table(
        "asset_nodes",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("origin_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("origin_records.id"), nullable=False),
        sa.Column("parent_asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("derivation_type", sa.String(32), nullable=False, server_default="original"),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(120), nullable=False, server_default="application/octet-stream"),
        sa.Column("current_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("current_version_num", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tags_json", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("extracted_metadata_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("publish_status", sa.String(32), nullable=False, server_default="published"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_asset_nodes_drawer_id", "asset_nodes", ["drawer_id"])
    op.create_index("ix_asset_nodes_collection_id", "asset_nodes", ["collection_id"])
    op.create_index("ix_asset_nodes_origin_id", "asset_nodes", ["origin_id"])
    op.create_index("ix_asset_nodes_parent_asset_id", "asset_nodes", ["parent_asset_id"])
    op.create_index("ix_asset_nodes_publish_status", "asset_nodes", ["publish_status"])

    op.create_table(
        "asset_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_num", sa.Integer(), nullable=False),
        sa.Column("parent_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_versions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("blob_sha256", sa.String(64), nullable=False),
        sa.Column("minio_object_key", sa.String(512), nullable=False),
        sa.Column("thumbnail_object_key", sa.String(512), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("editor_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("via_agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("commit_message", sa.Text(), nullable=False, server_default="Initial upload"),
        sa.Column("diff_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("diff_patch", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("asset_id", "version_num", name="uq_asset_version_num"),
    )
    op.create_index("ix_asset_versions_asset_id", "asset_versions", ["asset_id"])
    op.create_index("ix_asset_versions_blob_sha256", "asset_versions", ["blob_sha256"])

    op.create_table(
        "asset_shares",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("allow_download", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shared_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("asset_id", "target_user_id", name="uq_asset_share_user"),
    )
    op.create_index("ix_asset_shares_asset_id", "asset_shares", ["asset_id"])
    op.create_index("ix_asset_shares_target_user_id", "asset_shares", ["target_user_id"])

    op.create_table(
        "promotion_requests",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id"), nullable=False),
        sa.Column("source_version_num", sa.Integer(), nullable=False),
        sa.Column("target_drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id"), nullable=False),
        sa.Column("target_collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("target_existing_asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id", ondelete="SET NULL"), nullable=True),
        sa.Column("submitted_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("via_agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(32), nullable=False, server_default="pending_stage1"),
        sa.Column("review_note", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "ai_model_providers",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("provider_key", sa.String(120), nullable=False, unique=True),
        sa.Column("display_name", sa.String(120), nullable=False),
        sa.Column("base_url", sa.String(512), nullable=False),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False, server_default=""),
        sa.Column("api_protocol", sa.String(64), nullable=False, server_default="openai_chat"),
        sa.Column("model_id", sa.String(160), nullable=False),
        sa.Column("model_name", sa.String(160), nullable=False),
        sa.Column("capability_slot", sa.String(32), nullable=False),
        sa.Column("is_local_private", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("last_test_status", sa.String(32), nullable=False, server_default="untested"),
        sa.Column("last_test_message", sa.Text(), nullable=False, server_default=""),
        sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_config_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ai_model_providers_capability_slot", "ai_model_providers", ["capability_slot"])

    op.create_table(
        "agent_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("agent_type", sa.String(32), nullable=False, server_default="hermes"),
        sa.Column("token_hash", sa.String(128), nullable=False, unique=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_agent_tokens_user_id", "agent_tokens", ["user_id"])
    op.create_index("ix_agent_tokens_token_hash", "agent_tokens", ["token_hash"])

    op.create_table(
        "agent_delegation_grants",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("agent_token_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_tokens.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope_key", sa.String(64), nullable=False),
        sa.Column("constraint_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("require_passphrase", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("confirmed_in_web_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("agent_token_id", "scope_key", name="uq_token_scope"),
    )
    op.create_index("ix_agent_delegation_grants_agent_token_id", "agent_delegation_grants", ["agent_token_id"])
    op.create_index("ix_agent_delegation_grants_user_id", "agent_delegation_grants", ["user_id"])

    op.create_table(
        "wiki_pages",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("slug", sa.String(160), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("page_type", sa.String(32), nullable=False, server_default="entity"),
        sa.Column("current_revision_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("content_md", sa.Text(), nullable=False, server_default=""),
        sa.Column("locked_by_human", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("drawer_id", "slug", name="uq_drawer_wiki_slug"),
    )
    op.create_index("ix_wiki_pages_drawer_id", "wiki_pages", ["drawer_id"])
    op.create_index("ix_wiki_pages_collection_id", "wiki_pages", ["collection_id"])

    op.create_table(
        "wiki_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("wiki_page_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wiki_pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision_num", sa.Integer(), nullable=False),
        sa.Column("author_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("via_agent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("is_ai_generated", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("diff_patch", sa.Text(), nullable=False, server_default=""),
        sa.Column("change_summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(32), nullable=False, server_default="committed"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_wiki_revisions_wiki_page_id", "wiki_revisions", ["wiki_page_id"])

    op.create_table(
        "wiki_citations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("wiki_page_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wiki_pages.id", ondelete="CASCADE"), nullable=False),
        sa.Column("wiki_revision_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wiki_revisions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id"), nullable=False),
        sa.Column("asset_version_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_versions.id"), nullable=False),
        sa.Column("origin_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("origin_records.id"), nullable=False),
        sa.Column("excerpt", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("ix_wiki_citations_wiki_page_id", "wiki_citations", ["wiki_page_id"])

    op.create_table(
        "document_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=False),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("asset_nodes.id", ondelete="CASCADE"), nullable=True),
        sa.Column("asset_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("wiki_page_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("wiki_pages.id", ondelete="CASCADE"), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("content_text", sa.Text(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.Vector(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_document_chunks_drawer_id", "document_chunks", ["drawer_id"])
    op.create_index("ix_document_chunks_collection_id", "document_chunks", ["collection_id"])
    op.create_index("ix_document_chunks_asset_id", "document_chunks", ["asset_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("auth_mode", sa.String(32), nullable=False, server_default="web_session"),
        sa.Column("agent_token_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("delegation_grant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("origin_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("result", sa.String(32), nullable=False, server_default="success"),
        sa.Column("detail_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("ip_address", sa.String(64), nullable=False, server_default=""),
    )
    op.create_index("ix_audit_logs_occurred_at", "audit_logs", ["occurred_at"])
    op.create_index("ix_audit_logs_actor_user_id", "audit_logs", ["actor_user_id"])
    op.create_index("ix_audit_logs_agent_token_id", "audit_logs", ["agent_token_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_target_id", "audit_logs", ["target_id"])
    op.create_index("ix_audit_logs_drawer_id", "audit_logs", ["drawer_id"])
    op.create_index("ix_audit_logs_origin_id", "audit_logs", ["origin_id"])

    op.create_table(
        "notification_subscriptions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("drawer_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("drawers.id", ondelete="CASCADE"), nullable=True),
        sa.Column("collection_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("collections.id", ondelete="CASCADE"), nullable=True),
        sa.Column("keywords_json", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("urgency_threshold", sa.String(32), nullable=False, server_default="normal"),
        sa.Column("channels_json", postgresql.JSONB(), nullable=False, server_default='["sse"]'),
        sa.Column("digest_cron", sa.String(64), nullable=True),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.create_index("ix_notification_subscriptions_user_id", "notification_subscriptions", ["user_id"])

    op.create_table(
        "user_notification_endpoints",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel_type", sa.String(32), nullable=False),
        sa.Column("target_config_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("is_verified", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.create_index("ix_user_notification_endpoints_user_id", "user_notification_endpoints", ["user_id"])

    op.create_table(
        "event_deliveries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("event_id", sa.String(64), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("recipient_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("channel", sa.String(32), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("delivery_status", sa.String(32), nullable=False, server_default="pending"),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_event_deliveries_event_id", "event_deliveries", ["event_id"])
    op.create_index("ix_event_deliveries_event_type", "event_deliveries", ["event_type"])
    op.create_index("ix_event_deliveries_recipient_user_id", "event_deliveries", ["recipient_user_id"])


def downgrade() -> None:
    for table in [
        "event_deliveries",
        "user_notification_endpoints",
        "notification_subscriptions",
        "audit_logs",
        "document_chunks",
        "wiki_citations",
        "wiki_revisions",
        "wiki_pages",
        "agent_delegation_grants",
        "agent_tokens",
        "ai_model_providers",
        "promotion_requests",
        "asset_shares",
        "asset_versions",
        "asset_nodes",
        "origin_records",
        "access_requests",
        "collection_grants",
        "collections",
        "drawer_grants",
        "drawers",
        "quota_pools",
        "audit_penetration_tickets",
        "sub_admin_scopes",
        "user_group_members",
        "user_groups",
        "users",
        "departments",
    ]:
        op.drop_table(table)
