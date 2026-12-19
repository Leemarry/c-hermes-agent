# 18. 竞品能力补齐源码级评估报告（RAGFlow / Dify / Notion AI / 飞书文档）

> 生成时间：2026-12-20  
> 评估基线：`v2-release` 分支提交 `7208a7b`（本夜模块 A/C/D/E/F 完成后的增量入口见文末「与今晚新增能力的交叉」）  
> 范围：**只做源码盘点与决策评估，不改业务代码**。本文用于明天拍板后按 Batch 拆任务。

---

## 1. 结论速览

| 维度 | 当前结论 | 自建 / 外接 |
| :--- | :--- | :--- |
| 复杂文档解析、PDF 表格、扫描件 OCR | 已有文本/Office/PDF 基础抽取与图片 VLM OCR，但**无页码/坐标级定位、无版面表格结构、无扫描 PDF OCR** | **外接适配器**（RAGFlow 解析接口或专用 OCR），不自研解析引擎 |
| 坐标级可点击溯源引用 | 已有 `origin_id` + `WikiCitation.excerpt` + 签名短链，但引用只有来源卡片/摘要，**无法跳到原文件页码/段落坐标** | **自建**（必须与 ACL + origin 血缘强绑定） |
| 可视化工作流 / 卡片式自动化 | 仅有固定流水线（上传→解析→归类→向量→可选 Wiki）与投票/审批流，**无可视化编排画布**；今晚模块 D 将交付「洞察规则」卡片式事件/定时双引擎 | **自建卡片式轻规则**，不抄 Dify 画布 |
| LLM Wiki 在线编辑 / 双链图谱 / 多视图 | 有 Markdown 编辑、人工锁、修订 Diff、回滚、`[[slug]]` 目录；缺块级编辑器、反向链接面板、表格/画廊/时间线统一视图 | **自建轻协同**（基于现有 WikiPage/WikiRevision） |
| 多人行内评论 / @同事 / @助手 | **完全缺失**（无 comment 表、无 API、无 UI、无通知分流） | **自建**（与 ACL、审计、助手触发打通） |
| 权限 / 血缘 / 审计 / IM 机器人 / MCP | 已是强项：SQL 层 ACL、最源头血缘、Append-Only 审计、多挂载飞书、Web 确认委托、MCP 工具集 | **保持护城河**，只补白盒可视化和引用定位 |

---

## 2. 源码级盘点表

### 2.1 复杂文档解析 / PDF 表格 / OCR / 坐标级引用

| 能力点 | RAGFlow | Dify | Notion AI | 飞书文档 | `c-p` 当前真实实现与证据 | 差距判断 |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| 纯文本 / Markdown / JSON / CSV 抽取 | 强 | 中 | 原生 | 原生 | `backend/app/services/pipeline_service.py:83-89` 直接 decode UTF-8 文本 | 达标 |
| PDF 文本抽取 | 强（版面/表格/坐标） | 中 | — | 强 | `pipeline_service.py:88-90` 仅 `pypdf.PdfReader.extract_text()`，截断 40 页；**无页码保留、无表格结构、无 bbox 坐标** | **核心差距**：只能拿连续文本，无法定位到页/框 |
| Word / Excel 抽取 | 强 | 中 | — | 强 | `pipeline_service.py:91-107`：docx 段落+表格拼成 ` | `；xlsx 前 10 表 × 300 行拼行文本 | 可用但无结构坐标；Excel 公式/合并单元格/大表有限 |
| 图片多模态识图 / OCR | 强（专用 OCR） | 可接模型 | 图片 OCR | 图片 OCR | `pipeline_service.py:253-283` 调 `call_vision_vlm`；`pipeline_service.py:37-40` 解析 `description/ocr_text/tags`；`backend/app/services/ai_client.py:76-91` 压缩后发 OpenAI 兼容 VLM | 能做「图片大意+OCR 文本」，但**无 OCR 词框坐标、无扫描 PDF 逐页 OCR** |
| 解析结果入向量/检索 | 强 | 中 | 原生 | 原生 | `pipeline_service.py:290-296` 删除旧 chunk 后 `chunk_text` 固定 900 字/120 重叠写 `DocumentChunk` 并调 embedding；`backend/app/services/search_service.py:86-146` pgvector + pg_trgm 混合检索 | 检索层达标，切块不感知版面结构 |
| 坐标级可点击溯源引用 | 强 | 中 | 部分 | 强 | `backend/app/services/wiki_service.py:51,67` 只存 `WikiCitation.excerpt` + `origin_id`；`backend/app/api/routes/wiki.py:59-67` 返回 `citations`（asset_id/title/excerpt/uploader）；`frontend/src/components/DrawerWorkspace.tsx:846-858` 显示来源卡与「追寻源头链」 | **缺口**：无 `page_num/bbox/anchor` 字段，前端无法高亮原文件 |
| 签署预览短链 | — | — | — | 原生 | `backend/app/api/routes/assets.py:221-227` 提供 `/assets/{id}/signed-preview`、`/signed-thumbnail`；`feishu_service.py:19-79` 审核卡片含预览按钮 | 已有安全底座，可复用为引用直达入口 |

### 2.2 可视化工作流 / 表单卡片式自动化编排

| 能力点 | RAGFlow | Dify | Notion AI | 飞书文档 | `c-p` 当前真实实现与证据 | 差距判断 |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| 拖拽式 Workflow 画布 | 基础模板 | **极强** | 弱 | 审批流/自动化 | **无**（无节点/边模型、无画布组件） | 不照抄 Dify；以卡片式轻规则替代 |
| 固定事件流水线 | 强 | 强 | 中 | 强 | `pipeline_service.py:243-371`：VLM OCR→自动归集→打标→切片/embedding→可选 LLM Wiki→发布事件；`pipeline_service.py:123-129` Redis `drawer:ingest_queue` 异步入队 | 达标；缺用户自定义「条件-动作」 |
| 触发-动作规则 | 中 | 强 | 中 | 强 | 现有 `NotificationSubscription` 仅文件变动汇总（无 AI 判定）；群绑定仅有 `cron_digest_expr` 固定播报；**今晚模块 D 新增 `insight_rules/insight_runs`**（事件即时洞察 + cron 巡检 + 预算熔断 + 关键词预筛） | 模块 D 上线后补齐「廉价卡片式规则」，仍不做完整可视化画布 |
| 审批状态机 | 模板 | 强 | 弱 | 极强 | `backend/app/services/governance_service.py:112-343` `decide_asset_locked` 两级审批锁与隔离；`governance_service.py:345-388` Wiki 候选审批；`backend/app/api/routes/governance.py` 提供 pending/history/decide | 强项，与 RBAC 菜单权限双层隔离 |
| 自定义表单/卡片 | 中 | 中 | 数据库属性 | 多维表格 | `frontend/src/components/AgentWizardModal.tsx` 是助手创建向导；无通用表单建模器 | 中期可补「洞察/接力规则模板」而非通用低代码 |

### 2.3 LLM Wiki 在线块编辑 / 双向链接图谱 / 表格·画廊·时间线视图

| 能力点 | RAGFlow | Dify | Notion AI | 飞书文档 | `c-p` 当前真实实现与证据 | 差距判断 |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| Markdown 内容模型与版本 | 中 | 弱 | 块模型 | 块模型 | `backend/app/models/wiki_and_ai.py:57-89`：`WikiPage.content_md` + `WikiRevision`（diff_patch/status/is_ai_generated）+ `WikiCitation`；`wiki_service.py:8-9` unified diff；`:59-86` 增量编译 | 数据模型完整；正文是整段 Markdown 而非块树 |
| 在线编辑器 | — | — | 极强块编辑 | 极强 | `DrawerWorkspace.tsx:829` 仅为 `<Textarea rows={14} value={wikiDraftMd}>`；`backend/app/api/routes/wiki.py:69-82` 保存整篇正文并生成修订 | **差距**：无块级编辑/斜杠命令/实时协同/光标批注 |
| 人工锁 + 回滚 + 候选对比 | 无 | 无 | 历史版本 | 历史版本 | `wiki_service.py:45-47,88-93` AI 遇人工锁或 pre_audit 转 candidate；`wiki.py:84-100` 回滚；`DrawerWorkspace.tsx:865-868` 修订历史列表 | 达标，可继续复用 |
| 双向链接 / 图谱 | 无 | 无 | 强（backlink/graph） | 强（@文档/引用） | `wiki_service.py:76-80` 在 index 页写 `[[slug]]` 目录链接；**无 WikiPageLink 表、无反向链接查询、无图谱可视化** | **缺口**：目前是单向目录文本，不是可查图谱 |
| 多视图（表格/画廊/时间线） | 无 | 无 | 强（Database） | 强（多维表格） | `DrawerWorkspace.tsx:31,502-554` 文件区仅「列表 / 图库瀑布流」两视图；`wiki_service.py:83-84` 有 `log` 变更时间线页但只是 Markdown 文本 | 已有图库瀑布流与列表；缺按资产元数据的表格列筛选、独立时间线视图 |
| 协作编辑与评论 | 无 | 无 | 强 | 极强 | 全仓库无 comment/annotation/mention 模型与路由；`wiki.py` 只有整页 PUT | **完全空白** |

### 2.4 多人行内评论 / @同事 / @助手

| 能力点 | RAGFlow | Dify | Notion AI | 飞书文档 | `c-p` 当前真实实现与证据 | 差距判断 |
| :--- | :---: | :---: | :---: | :---: | :--- | :--- |
| 文件/Wiki 评论数据模型 | 弱 | 无 | 强 | 极强 | 无 `comments` 表；`backend/app/models/__init__.py` 未登记任何 comment 模型 | 需新建表与迁移 |
| 行内选中锚点评论 | 无 | 无 | 强 | 强 | `WikiEditRequest`（`wiki.py:11-12`）只有 `content_md/locked_by_human/change_summary`，无 range/anchor | 需在 Markdown 中引入块/字符区间锚点 |
| @同事 通知与权限 | 无 | 无 | 强 | 强 | 已有通知底座：`backend/app/services/event_service.py` `publish_event` + SSE；`backend/app/services/push_throttle_service.py` 节流/合并/静默时段；但无 mention 解析 | 可复用通知与节流层，缺评论事件入口 |
| @助手 触发任务 | 部分 | 强 | 中 | 中（飞书机器人） | `backend/app/services/agent_chat_service.py:208-293` `run_agent_turn` 已有 ACL 约束工具循环；`feishu_service.py` 接收 IM 消息；但没有「评论 @ 助手」的入口和任务回写 | 建议 Batch 2 打通评论→助手会话→回帖 |
| 审核评论/审计 | 无 | 中 | 中 | 强 | `backend/app/services/audit_service.py:4-7` `record_audit` Append-Only；可复用 `audit_logs` 记录 comment CRUD | 需补双署名与抽屉 ACL 校验 |

### 2.5 权限 / 血缘 / 审计 / IM 机器人 / MCP（我方优势复核）

| 能力点 | `c-p` 当前真实实现与证据 | 竞品对比结论 |
| :--- | :--- | :--- |
| DB 层 Fail-Closed ACL | `backend/app/services/permission_service.py:51-141` `compute_user_acl_filters` 之外 `resolve_drawer_access/resolve_collection_access/resolve_asset_access` 统一能力合并与集合 Deny 覆盖；`backend/app/services/search_service.py:51-75,86-114` SQL 层带 `collection_acl_clause` 与抽屉白名单 | RAGFlow/Dify 开源版较弱；Notion/飞书云端强但不暴露源码级强绑定 |
| 最源头血缘 DAG | `backend/app/models/asset.py:19-47` `OriginRecord` + `AssetNode.origin_id/parent_asset_id`；`backend/app/api/routes/assets.py:368-466` promote-check/promote 同源升版；`:468-498` `trace_asset_lineage`；`DrawerWorkspace.tsx:1019-1069` 溯源弹窗 | 四家均无「跨抽屉流转仍保留最源头上传人」的 Git 式白盒血缘 |
| Append-Only 双署名审计 | `backend/app/services/audit_service.py:4-7`；`backend/app/api/routes/audit.py:7-35` 按角色/权限与 SubAdminScope 收窄查询；`backend/app/api/routes/mcp.py:20-103` 工具执行落双署名与 delegation_grant_id | 强于多数竞品；本轮模块 A 进一步用 RBAC 区分「能看审计」与「能改组织」 |
| Web 显式 AI 委托 | `backend/app/services/permission_service.py:160-183` `require_agent_delegation` 校验 `AgentDelegationGrant`；`backend/app/api/deps.py:105-109` `require_web_session` 禁止 Agent 自助授权 | 独特护城河，保持 |
| MCP 开放工具集 | `backend/app/api/routes/mcp.py:18-103`：drawer_list/create/manage、collection、file upload/download、kb search、wiki read/cite、asset trace、access submit/decide、governance decide、feed/audit summary；`backend/app/api/routes/steward_tools.py` digest/pending | 已覆盖核心读写审批；Batch 2 可补 comment/mention 工具 |
| 飞书多挂载与交互卡片 | `plugins/hermes-drawer-hub/feishu_service.py:19-79` `build_approval_card` 四按钮（通过/驳回/预览/AI 要点）；`:13` `CARD_CMD_MAP`；`:81-98` `send_interactive_card`；`:137-153` 按钮回调转编号回复 | 已有卡片底座；模块 E 扩展 `build_relay_card` 与 `relay_*` 按钮 |
| 来源脱敏与隐私模式 | `wiki.py:66`/`assets.py` 血缘中个人抽屉显示 `[私有空间-受隐私保护]`；`agent_chat_service.py:221-239` 按抽屉 `ai_privacy_mode` 阻断 disabled/local_only；`permission_service.py:174-179` 群聊模式仅白名单非个人抽屉 | 强隐私边界，评论/引用扩展必须沿用 |

---

## 3. 「自建 vs 外接插件」决策表

| 能力 | 决策 | 理由 | 接口边界 / 约束 |
| :--- | :---: | :--- | :--- |
| ACL 强绑定层、SQL 权限过滤 | **自建（保持）** | 护城河；任何外接服务都可能全量召回导致越权 | 外部检索/解析结果必须经 `resolve_asset_access` + `collection_acl_clause` 二次过滤，禁止外部服务直连 DB |
| 引用高亮 / 页码·段落定位展示 | **自建** | 与前端阅读器、`origin_id` 徽章、签名短链绑定紧密 | 解析器只产出结构；`WikiCitation` 增 `page_num/bbox_json/snippet_hash`，前端按抽屉权限决定是否展示原页 |
| 卡片式自动化规则（洞察/巡检） | **自建（模块 D）** | 普通员工会用；必须接入 `push_throttle_service`、每日预算、群聊排除个人抽屉 | 先做 event/cron 两种触发器 + 关键词预筛 + LLM JSON；不做通用图灵完备画布 |
| Wiki 轻协同（块编辑/评论/@/反链） | **自建渐进式** | 需要复用 `WikiPage/WikiRevision`、抽屉 ACL、SSE/飞书通知、Append-Only 审计 | Batch 2 先做「Markdown 块索引 + 评论锚点 + @通知」；不重做 Word/Excel 协同引擎 |
| 重型扫描件 PDF / 复杂表格版面解析 | **外接插件（适配器）** | 自研版面模型/OCR 投入大、迭代快；RAGFlow 解析引擎或专用 OCR 更成熟 | 定义 `DocumentParserAdapter.parse(bytes, mime) -> ParsedDocument(pages, blocks, tables, ocr_tokens, bbox)`；默认 `local_basic`（现 `extract_text_from_blob`），可选 `ragflow_http`/`paddleocr`；解析结果先落临时对象/任务表，不绕过租户配额与审计 |
| 向量/全文检索 | **自建（保持）** | 必须和 ACL 同库同事务、权限回收毫秒级失效 | pgvector + pg_trgm 已够用；不引入外部向量库作为唯一数据源 |
| IM 通道 / 飞书卡片发送 | **外接 Hermes 插件（已有）** | 飞书长连接、加密凭证、卡片投递由 `plugins/hermes-drawer-hub` 承担 | 保持「Hub 不发飞书直连」边界；新卡片只扩展 JSON + 内部 `/internal/push` 协议 |
| 多维表格 / 表单建模 | **外接（飞书/企微表格）+ 本地轻视图** | 不重做在线 Excel；本地只补资产元数据表格/画廊/时间线 | 本地视图只读 `AssetNode.tags_json/extracted_metadata_json`，权限沿用抽屉 ACL |
| 外部 Hermes 沙盒/技能文件穿透 | **适配器边界预留（P1）** | 本轮不做真实容器沙盒；避免误挂 `vendor/hermes-agent` 子模块 | 后续 `HarnessAdapter` v1 统一：`ROLE.md`/`SKILL.md`/`USER.md`/`MEMORY.md`/cron 映射；接口现已在技能库/工位预留 `adapter_status` |

---

## 4. ROI 排序路线图（供明天拍板）

评分口径：工作量（1 低–5 高）、用户感知（1 低–5 高）、安全性（1 低风险–5 需极高安全投入）、依赖关系。

| 优先级 | 批次 | 项目 | 工作量 | 用户感知 | 安全性要求 | 依赖 | ROI |
| :---: | :---: | :--- | :---: | :---: | :---: | :--- | :---: |
| 1 | **Batch 1** | Wiki/文件评论 + @同事/@助手（含抽屉 ACL + SSE/飞书通知 + 审计） | 3 | **5** | 4（ACL 必查） | 现有 `WikiPage/WikiRevision`、`event_service`、`push_throttle_service` | **最高**：直接补齐飞书/Notion 最常用协同缺口 |
| 2 | **Batch 1** | 引用定位增强：解析保留页/段落锚点 + 引用点击跳原页/高亮段落 | 3 | **4** | 4（引用不绕过权限） | `pipeline_service.extract_text_from_blob`、`WikiCitation`、`/signed-preview` | **高**：显著提升 RAGFlow 对标体验，无需换解析器 |
| 3 | **Batch 1** | Wiki 轻协同增强：标题/块锚点、反向链接列表（`[[slug]]` 解析）、资产表格/时间线视图 | 2 | 4 | 2 | 现有 `WikiPage`、`AssetNode` | **高**：低成本補 Notion 感 |
| 4 | **Batch 2** | 外部解析适配器：扫描件 PDF OCR + 复杂表格（RAGFlow/专用 OCR 插件化） | 4 | 4 | 4（数据出域需租户开关） | 需先拍板隐私与部署成本；适配器接口与任务队列 | 中高：按客户/场景启用，不拖慢默认部署 |
| 5 | **Batch 2** | 评论驱动的助手任务闭环：`@助手` 生成摘要/改写并回帖，支持一键采纳 | 3 | 4 | 4（防提示注入/防越权） | Batch 1 评论、`agent_chat_service.run_agent_turn`、Web 显式委托 | 中高：差异化卖点 |
| 6 | **Batch 3** | 卡片式流程模板扩展：多步线性动作（条件→查抽屉→调技能→审批/推送） | 4 | 3 | 4 | 模块 D `insight_rules` 抽象升级 | 中：做常用模板而非完整 Dify 画布 |
| 7 | **Batch 3** | 资产元数据表格视图增强（筛选/分组/批量操作）与外部表格同步 | 3 | 3 | 3 | 飞书多维表格连接器、配额/审计 | 中：优先用飞书连接器 |

### Batch 1（明天首选，最小高回报）

**目标**：评论/@ + 引用定位 + Wiki 反链/时间线视图。

- 预计后端改动：
  - 新模型/迁移 `0012_collab_comments_and_citations.py`：`comments`（`tenant_id`, `target_type: asset|wiki_page`, `target_id`, `drawer_id`, `anchor_json`（block_id/char_start/char_end/page_num/bbox）, `parent_id`, `author_user_id`, `content_md`, `mentions_json`, `status`, `created_at`, `resolved_at`, `resolved_by`）、`comment_events` 可选审计外键；`wiki_citations` 增 `page_num`, `anchor_json`（JSONB）。
  - `backend/app/api/routes/comments.py`：列表/创建/回复/解决/删除；每个入口先 `resolve_asset_access` / `resolve_collection_access`，再写 `audit_logs`（`comment.create/reply/resolve/delete`）；`@助手` 走 Web 委托 scope（如 `collab:assistant_task`，不可自动越权）。
  - `backend/app/services/comment_service.py`：解析 `@username`/`@助手名` → 收敛为站内 SSE + 合法用户飞书私聊；群播报仅非 `personal` 且已授权群绑定，继续走 `push_throttle_service`。
  - `backend/app/services/pipeline_service.py`：`extract_text_from_blob` 升级返回页/块结构（先仅文本/Markdown/PDF 页码）；`WikiCitation` 写 `page_num/anchor_json`。
  - `backend/app/api/routes/wiki.py`：详情返回 backlinks（同抽屉内解析 `[[slug]]` 反向引用）与 citations 坐标字段。
  - `backend/app/api/routes/mcp.py`：新增 `comment_list/comment_create`（按现有 delegation scope 模型）。
- 预计前端改动：
  - `frontend/src/components/DrawerWorkspace.tsx`：文件详情/Wiki 页右侧评论抽屉、选中文字浮层「评论/@」、引用卡点击跳转并高亮页码/段落、列表/画廊之外增加只读表格与时间线视图。
  - 新建 `frontend/src/components/CollaborationComments.tsx`、`frontend/src/components/WikiBacklinksPanel.tsx`。
  - `frontend/src/lib/types.ts` / `api.ts` 增加 comment 与 citation anchor 类型。
- 验收安全门禁：非抽屉可见成员拿不到评论；跨抽屉引用正文不泄露；`@助手` 不能借评论绕过 Web 委托；所有写操作审计；群聊/个人抽屉边界不变。

### Batch 2（需要需求确认后启动）

**目标**：可插拔解析适配器 + 评论驱动助手任务。

- 数据表草案：
  - `document_parse_jobs`（`id`, `tenant_id`, `asset_version_id`, `parser_key`, `status`, `result_json`, `error`, `created_at`, `finished_at`）
  - `assistant_tasks`（`id`, `tenant_id`, `mount_id`, `source_comment_id`, `requested_by`, `skill_id`, `status`, `result_comment_id`, `created_at`）
- 预计文件：
  - `backend/app/services/document_parser/`（`base.py` 定义 `DocumentParserAdapter`、`local_basic.py` 包装现逻辑、`ragflow.py`/`ocr_http.py` 插件 HTTP 客户端）、`backend/app/services/insight_service.py`/`agent_chat_service.py`（任务执行复用 `run_agent_turn`）。
  - `plugins/` 或 `services/` 外接适配器配置；`Tenant.settings_json['document_parser']` 开关与租户出域白名单。
  - 前端评论弹窗「交给助手处理」与回帖采纳 UI。
- 安全门禁：外接解析只接收当前授权版本字节流或签名短链；不允许服务端持有长期 DB 凭据；解析结果仍走现有 ACL 检索过滤。

### Batch 3（待定位清晰再做）

**目标**：卡片式多步流程模板、资产表格增强/外部表格同步。

- 数据表草案：
  - `workflow_templates`（`id`, `tenant_id`, `name`, `trigger_type`, `steps_json`（严格白名单动作：search/skill/approve/notify）, `is_enabled`, `created_by`）
  - `workflow_runs`（复用 `insight_runs` 思路记录每步输入摘要/耗时/token/结果）
  - `asset_view_prefs`（`tenant_id`, `drawer_id`, `user_id`, `columns_json`, `filters_json`）
- 预计文件：
  - 在模块 D `insight_rules` 基础上抽 `backend/app/services/workflow_service.py` + `/api/v1/workflows` + 前端 `WorkflowCardsPanel.tsx`；不引入画布库。
  - `backend/app/api/routes/assets.py`/`search_service.py` 增加元数据筛选参数；`plugins` 侧补飞书多维表格连接器接口（如立项）。

---

## 5. 与今晚新增能力的交叉（避免重复建设）

- **模块 D（`insight_rules/insight_runs`）** 已覆盖「卡片式触发→条件→助手核查→节流推送」，Batch 3 不另起一套规则模型，只需在 `trigger_type` 与 `steps_json` 上扩展。
- **模块 E（`asset_relays` + 飞书接力卡片 + 向下血缘）** 已补跨部门受控流转与回传闭环；竞品对标中的「跨部门接力」不再单列 Batch。
- **模块 F（白盒助手工位）** 已提供 `identity/skills/schedules/memories/duty_logs` 五板块与 `HarnessAdapter v1` 预留；Batch 2 的「@助手任务」结果可直接回写工位 `duty_logs`。
- **模块 C（技能库）** 已打通技能模板审核与克隆；Batch 2 中助手执行固定技能只需引用 `SkillPackage` 已发布版本，不新增技能存储。

---

## 6. 明确不做（防跑偏）

1. 本轮及后续 Batch 1 之前**不编写任何 RAGFlow/Dify/Wiki 富文本编辑器代码**（见 `docs/17` 第 2 节硬约束）。
2. 不自研 PDF 版面模型、不训练 OCR；重解析走适配器外接。
3. 不做 Dify 式无限画布/自定义代码节点；卡片式白名单动作优先。
4. 不引入「AI 预审自动放行」；AI 在评论/流程中只建议与执行显式授权动作。
5. 不挂 `vendor/hermes-agent` 子模块、不接入真实容器沙盒（P1 适配器边界后再说）。
