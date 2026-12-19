# 06. 技术栈选型、核心数据库设计与开发路线图

## 1. 推荐技术栈与 Docker Compose 拓扑

设计原则：**单机 Docker Compose 即可一键完整拉起运行，模块边界清晰，未来可无痛拆分扩展。**

| 组件 / 服务 | 选型 | 职责 |
| :--- | :--- | :--- |
| **`db`** | `postgres:17`（镜像带 `pgvector` 插件，如 `pgvector/pgvector:pg17`） | 核心关系数据、树形配额、RBAC/ReBAC 权限、血缘 DAG、只增审计账本、Wiki 内容、混合向量检索（`pgvector`）与全文检索（`pg_trgm`） |
| **`minio`** | `minio/minio` | S3 兼容对象存储，按 SHA-256 去重存放原文件块、历史版本快照、图片缩略图；签发临时安全直传/直下 URL |
| **`redis`** | `redis:7-alpine` | 任务队列（ARQ / Celery）、事件发布订阅（Pub/Sub + Stream）、配额扣减分布式锁、权限缓存失效 |
| **`api`** | Python 3.12 + `FastAPI` + `SQLAlchemy 2 (async)` + `Alembic` | 核心业务 REST API、SSE 实时事件流、WebSocket 通知、身份认证与 AI 委托授权网关 |
| **`mcp`** | Python + `FastMCP`（可与 API 同进程挂载或独立容器） | 对外暴露标准 Streamable HTTP / SSE MCP Server 给员工的 Hermes / Muse / 各类 Agent 接入 |
| **`worker`** | Python 异步 Worker | Git 监听任务消费、PDF/Office/Excel 提取、视觉多模态识图与 OCR、Embedding 向量化、LLM Wiki 增量编译、冲突检测、定时早报与多通道推送 |
| **`web`** | `Next.js` (App Router + TypeScript) + `Tailwind CSS` + `shadcn/ui` | 完整白盒 Web 工作台（抽屉文件柜、图库、Wiki 读写、血缘图谱、Diff 查看、监管台、AI 授权台） |

### 模型能力解耦（Hermes 风格 Provider Adapter）
后台 `worker` 通过数据库动态读取**后台模型管理台**配置的多路 OpenAI 兼容模型（支持在线热切换与连通性检测）：
* **文本推理/LLM Wiki 编译槽位（`text_llm`）**：兼容 DeepSeek、腾讯混元（Hy3）、Qwen 等；
* **视觉多模态槽位（`vision_vlm`）**：兼容通义千问 VL（Qwen-VL）、混元 Vision、GPT-4o 等；
* **Embedding 向量槽位（`embedding`）**：兼容 `bge-m3`、`text-embedding-v3` 等，同时支持标记 `is_local_private=true` 以承接设为 `local_only` 的机密抽屉。

---

## 2. 核心数据库实体设计（ER 蓝图 v0.2）

以下是正式开发时 Alembic 建表的核心结构蓝图：

### 2.1 身份、部门、用户组与合规穿透
* `departments`: `id`, `name`, `parent_id`, `sort_order`, `created_at`
* `users`: `id`, `username`, `email`, `password_hash`, `display_name`, `department_id`, `global_role` (`super_admin` | `sub_admin` | `auditor` | `employee`), `status` (`active` | `offboarded` | `disabled`), `created_at`
* `user_groups` & `user_group_members`: 支持自定义标签组批量授权
* `sub_admin_scopes`: `id`, `user_id`, `scope_type` (`drawer` | `department`), `target_id`
* `audit_penetration_tickets`: `id`, `requested_by_user_id`, `target_user_id`, `target_drawer_id`, `ticket_type` (`offboarding_handover` | `compliance_audit`), `reason`, `status`, `expires_at`, `created_at`（保障总监管对员工私有抽屉的“默认隔离 + 留痕穿透”）

### 2.2 抽屉、动态配额池与多主体动态授权
* `quota_pools`: `id`, `pool_type` (`org_public` | `user_master` | `collab_sub`), `owner_user_id`, `parent_pool_id`, `quota_limit_bytes`, `allocated_to_children_bytes`, `used_bytes`, `status`, `created_at`
* `drawers`: `id`, `name`, `description`, `drawer_type` (`personal` | `collab` | `department` | `company_public`), `owner_user_id`, `quota_pool_id`, `visibility_mode` (`hidden` | `discoverable` | `org_open`), `join_policy` (`private` | `invite_only` | `approval_required` | `auto_join`), `governance_mode` (`none` | `single_tier` | `two_tier`), `publish_policy` (`auto_publish` | `post_audit` | `pre_audit`), `ai_privacy_mode` (`cloud_allowed` | `local_only` | `disabled`), `auto_compile_wiki` (`bool`, 默认 `false` 省流按需), `wiki_schema_json`, `acl_version`, `status` (`active` | `dissolved`), `created_at`
* `drawer_grants`（支持人/部门/组 + 原子权限位覆盖）: `id`, `drawer_id`, `subject_type` (`user` | `department` | `group`), `subject_id`, `role` (`owner` | `maintainer` | `editor` | `viewer_download` | `viewer_preview`), `atomic_overrides_json`, `expires_at`, `granted_by`, `created_at`
* `collection_grants`（子分类级 Allow/Deny 覆盖）: `id`, `collection_id`, `subject_type`, `subject_id`, `effect` (`allow` | `deny`), `role`, `atomic_overrides_json`, `expires_at`
* `asset_shares`（单文件点对点临时分享）: `id`, `asset_id`, `target_user_id`, `allow_download`, `expires_at`, `shared_by`, `created_at`
* `access_requests`: `id`, `drawer_id`, `applicant_user_id`, `requested_role`, `requested_expires_days`, `reason`, `status` (`pending` | `stage1_approved` | `approved` | `rejected` | `retracted` | `cancelled`), `stage1_by_user_id`, `decided_by_user_id`, `decided_via_agent_id`, `decision_note`, `decided_at`, `created_at`

### 2.3 Hermes 风格后台模型配置与 Web 显式 AI 委托授权
* `ai_model_providers`: `id`, `provider_key` (自定义自动加 `custom_` 前缀), `display_name`, `base_url`, `api_key_encrypted`, `api_protocol` (`openai_chat` | `openai_responses`), `model_id`, `model_name`, `capability_slot` (`text_llm` | `vision_vlm` | `embedding`), `is_local_private`, `is_default`, `last_test_status`, `last_tested_at`, `raw_config_json`, `created_by`, `updated_at`
* `agent_tokens`: `id`, `user_id`, `name` (如 `Hermes-微信`), `agent_type` (`hermes` | `muse` | `custom`), `token_hash`, `is_active`, `last_used_at`, `expires_at`, `created_at`
* `agent_delegation_grants`: `id`, `agent_token_id`, `user_id`, `scope_key`, `constraint_json`, `require_passphrase`, `confirmed_in_web_at`, `is_enabled`, `revoked_at`

### 2.4 资产、分类、最源头血缘、分支流转与版本
* `collections`: `id`, `drawer_id`, `parent_id`, `name`, `collection_kind` (`general` | `gallery` | `customer` | `worklog`), `custom_schema_json`, `sort_order`
* `origin_records`: `id` (`origin_id`), `origin_uploader_id`, `origin_drawer_id`, `origin_filename`, `origin_sha256`, `origin_channel`, `origin_agent_id`, `created_at` *(不可变)*
* `asset_nodes`: `id` (`asset_id`), `drawer_id`, `collection_id`, `origin_id`, `parent_asset_id`, `derivation_type`, `title`, `mime_type`, `current_version_id`, `current_version_num`, `tags_json`, `extracted_metadata_json`, `publish_status` (`published` | `pending_stage1` | `pending_stage2` | `rejected` | `retracted`), `created_by`, `is_deleted`, `updated_at`
* `asset_versions`: `id`, `asset_id`, `version_num`, `parent_version_id`, `blob_sha256`, `minio_object_key`, `size_bytes`, `editor_user_id`, `via_agent_id`, `commit_message`, `diff_summary`, `diff_patch`, `created_at`
* `promotion_requests`（Git 分支快照推送新版 PR 单）: `id`, `source_asset_id`, `source_version_num`, `target_drawer_id`, `target_collection_id`, `target_existing_asset_id`, `submitted_by`, `via_agent_id`, `status` (`pending_stage1` | `pending_stage2` | `approved` | `rejected` | `retracted`), `review_note`, `created_at`, `decided_at`

### 2.5 企业级 LLM Wiki 与混合索引
* `wiki_pages`: `id`, `drawer_id`, `collection_id`, `slug`, `title`, `page_type` (`index` | `entity` | `summary` | `gallery_index` | `log`), `current_revision_id`, `content_md`, `locked_by_human`, `updated_at`
* `wiki_revisions`: `id`, `wiki_page_id`, `revision_num`, `author_user_id`, `via_agent_id`, `is_ai_generated`, `content_md`, `diff_patch`, `change_summary`, `status` (`committed` | `candidate_pending` | `rejected`), `created_at`
* `wiki_citations`: `id`, `wiki_page_id`, `wiki_revision_id`, `asset_id`, `asset_version_id`, `origin_id`, `excerpt`
* `document_chunks`: `id`, `drawer_id`, `collection_id`, `asset_id`, `asset_version_id`, `wiki_page_id`, `chunk_index`, `content_text`, `embedding` (`vector`), `metadata_json`, `created_at` *(所有检索强制在 SQL 层绑定抽屉及子分类 ACL)*

### 2.6 审计账本、事件与订阅通知
* `audit_logs`: `id`, `occurred_at`, `actor_user_id`, `auth_mode`, `agent_token_id`, `delegation_grant_id`, `action`, `target_type`, `target_id`, `drawer_id`, `origin_id`, `result`, `detail_json`, `ip_address` *(Append-Only)*
* `notification_subscriptions`: `id`, `user_id`, `drawer_id`, `collection_id`, `keywords_json`, `urgency_threshold`, `channels_json` (`sse`, `webhook`, `feishu`, `email`), `digest_cron`, `is_enabled`
* `user_notification_endpoints`: `id`, `user_id`, `channel_type` (`webhook` | `feishu_bot` | `email`), `target_config_json`, `is_verified`, `is_enabled`
* `event_deliveries`: `id`, `event_id`, `event_type`, `recipient_user_id`, `channel`, `payload_json`, `delivery_status`, `retry_count`, `is_read`, `read_at`, `delivered_at`, `created_at` *(复合索引支持毫秒级未读计数与消息中心分页)*

---

## 3. 分阶段开发实施路线图（Roadmap）

为了确保稳步推进、每一步都可在 Web 端可视化验证，建议分 **5 个 Milestone** 交付：

* **Phase 1：基础设施与“白盒文件柜”骨架**
  - 搭建 `compose.yaml`（Postgres 17 + pgvector, MinIO, Redis, FastAPI, Next.js）与 Alembic 数据库迁移。
  - 实现用户账号、基础个人抽屉与多个公共大抽屉、文件上传/预览/下载、自定义分类树与图库基础瀑布流预览。
  - **验收标准**：能登录 Web 创建分类、上传文档与图片、在线看缩略图和下载原文件。

* **Phase 2：高灵活协同抽屉、配额切分、申请审批与双账本溯源**
  - 实现 `10G -> 1G` 配额划拨与回收、3 人协同邀请与**瞬时踢除**、访问申请与分监管/总监管审批流。
  - 实现 `OriginRecord -> AssetNode -> AssetVersion` 全链路血缘追踪、Git Diff 对比、一键回滚与只增审计账本。
  - **验收标准**：Web 端可划出 1G 空间建协同抽屉、踢人后权限毫秒失效、任意流转文件可一键溯源到最原始上传人与版本 Diff。

* **Phase 3：Git 式监听流水线、企业版 LLM Wiki 与混合联邦检索**
  - 搭建异步 Worker：自动抽取文档/表格、视觉模型识图打标、pgvector + 全文关键词索引构建。
  - 实现 LLM Wiki 增量编译引擎（含人工编辑锁定与公共大抽屉 Candidate PR 审核合入）及跨抽屉联邦检索。
  - **验收标准**：上传图片或文档后自动生成/更新结构化 Wiki 页，搜索一句话可跨“私有+公共”秒级命中文段与原图且带溯源链接。

* **Phase 4：AI 授权网关、MCP/Skill 开放套件与对话式主动审批**
  - 开发 Web 端**【AI Agent 管理与授权台】**，实现 Token 管理、Capability Scope 勾选确认、三重校验中间件与实时防越权账单。
  - 发布公司 `MCP Server` + `agent-kit/SKILL.md` + `SSE/Webhook` 主动事件总线 + 飞书/邮箱兜底通知。
  - **验收标准**：将 Hermes 或 Muse 接入公司项目后，在微信/飞书通过 AI 上传归档、跨抽屉检索、接收主动变更提醒；且超管/1G 空间主在 Web 勾选授权后，直接在微信通过 Hermes 一句话完成审批。

* **Phase 5：企业级打磨与主动智能强化**
  - 完善冲突检测预警、缺项自动追问提示、跨抽屉素材匹配推荐、定时早报/周报摘要与审计报表导出。
  - 补充全套权限越权、并发配额防超卖与血缘完整性的自动化集成测试。

## V2 租户数据契约（2026-12-19）

迁移 0008_multitenant_agents 从 0007_persona_lifecycle 升级。默认租户承接存量数据，新增表和索引见 [SOP 第 2.1 节](09-v2-redesign-and-integration-sop.md)。迁移不得改变历史审计内容，回填后恢复只追加约束。

普通 ORM 操作使用请求或任务的租户上下文。新增对象未指定租户时自动补齐，显式异租户写入以及切换上下文后对之前加载的异租户对象更新或删除都必须拒绝。已持久化记录不得更改租户。批量 SQL 仍须显式限定租户。
