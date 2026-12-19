# 13. Harness 统一转换器、节流播报与主动推送开发计划（优先执行 P0–P2）

> 本文档是**拍板后的优先开发文档**，覆盖近期必须优先落地的 3 件核心工程：**阶段一（定时收口 + 双向推送 + 节流摘要 + 飞书私聊主动推送 + 跨部门友好提示）**、**阶段二（`HarnessAdapter` 统一转换器 + 第三方 Hermes 定时任务与 Skills 穿透）**、**阶段三（多助手独立工作目录克隆 + `ROLE.md` 模板 + 技能库克隆 + 可选容器沙盒）**。
> 后期待开发的竞品对标与 4 项产品玩法见 [14-enterprise-roadmap-benchmark-and-backlog.md](./14-enterprise-roadmap-benchmark-and-backlog.md)。
> **安全约定**：本文不包含任何密码、API Key、Token 明文；所有改造严格遵守仓库根目录 `AGENTS.md` 第 3 节 6 条安全红线。

---

## 1. 四项核心架构拍板结论（大白话版）

### 1.1 新建助手要不要克隆一个完整独立的 Hermes 容器沙盒？
**结论：默认「逻辑独立目录」，不默认「一助手一容器」；物理容器沙盒作为按需升级档。**

- **为什么不默认一助手一容器**：一个完整 Hermes 容器通常占用数百 MB 内存。如果 10 个员工每人建 3 个助手，单机测试服务器和中小企业服务器直接内存炸掉，升级和维护也成倍变难。
- **默认怎么隔离（已经足够满足克隆与独立人设）**：
  - 共享一份容器镜像，按助手分配独立目录：`HERMES_HOME/assistants/<mount_id>/`；
  - 目录内放该助手自己专属的文件（绝不互相串扰）：
    - `ROLE.md`（或兼容 Hermes 原生的 `SOUL.md`）：助手角色、说话风格、工作边界；
    - `memories/USER.md` & `memories/MEMORY.md`：长期记忆；
    - `skills/<skill-name>/SKILL.md`：该助手挂载/自学的技能；
    - `schedules.json`：定时规则镜像（运行态由对应适配器同步）；
  - **严格区分**：仓库根目录的 `AGENTS.md` **只给开发编码 AI 看**，永远不当成任何助手的 `ROLE.md`，也绝不写入 `HERMES_HOME`。
  - **硬安全底线（只分目录不等于安全隔离）**：
    - 所有文件操作与适配器读写必须严格锁定在当前 `<mount_id>` 对应根目录内（`realpath` 后校验前缀边界，拦截 `../`、绝对路径、符号链接逃逸与空字节）；
    - 每个对外及内部接口都必须校验 `mount_id` 格式、租户归属与当前操作者权属（Fail-Closed）；
    - 严禁任何助手通过路径拼接、符号链接或参数篡改读取其他助手的 `memories/`、`skills/`、`ROLE.md` / `SOUL.md` 或 `schedules.json`。
- **什么时候开物理容器沙盒**：只有该岗位助手需要执行代码、操作浏览器、跑命令或高隔离客户私有部署时，在后台切换为 `isolation_mode='container_sandbox'`，按需拉起独立容器。

### 1.2 第三方 Hermes 穿透定时任务/Skills + 升级兼容 + 未来平替自研
**结论：必须加一层统一转换器 `HarnessAdapter`，Web 页面永远只认我们自己的标准契约。**

```text
Web 工作台（ChatPanel 右侧栏 / 助手配置）
        │  只调标准内部接口（不认 Hermes 私有字段）
        ▼
backend/app/services/harness_adapter.py  （统一契约 HarnessAdapter v1）
   ├── HermesAgentAdapter     ← 今天：对接 vendor/hermes-agent（锁版本 + 契约测试）
   └── SelfHarnessAdapter     ← 未来：对接自研 services/harness-agent/
```

- **上游 Hermes 升级怎么办**：
  - `vendor/hermes-agent` 子模块锁具体 commit；
  - 只有 `HermesAgentAdapter` 一个文件/模块接触 Hermes 的原生 API 或 `HERMES_HOME` 文件格式；
  - 升级时跑 `HarnessAdapter` 契约测试，失败直接拦住，修改只限适配器内部，**Web 前端零改动**；
  - 写入/修改 `SKILL.md` 或定时任务前自动留快照备份，支持一键回滚。
- **未来切换自研企业版 Harness 怎么办**：
  - 实现 `SelfHarnessAdapter` 并切换配置项即可，**抽屉权限、血缘、审计、Web UI 全部复用，不用重做**。

### 1.3 能不能管住「群里每 3 分钟刷屏」？怎么做节流防抖与合并摘要？
**结论：走我们中枢出口的消息 100% 管得住；绕开中枢直发飞书的管不住（必须靠制度+群权限收口）。**

- **群安全闸门开关（取代原表单里没接通的裸 Cron 框）**：
  - 群绑定弹窗上的开关语义明确为：**「允许 AI 在本群主动播报」**。
  - 关掉 = 永远只在群里被 `@` 时才答话；打开 = 才允许主动发，但**必须经过节流合并器**。
- **节流防抖 + 合并摘要（Digest Coalescing）**：
  - 不做“要么不说话、要么狂刷屏”的一刀切；
  - 在中枢出口新增群/个人统一的播报节流器（基于 Redis 计数 + 缓冲队列）：
    - `cooldown_minutes`（冷却窗口，默认 `30` 分钟，可选 `5/15/30/60/即时`）；
    - `overflow_policy`：`coalesce_digest`（默认：**窗口内攒到一起，到点自动合成 1 条摘要发出去**）/ `drop_silent`（丢弃非紧急）/ `allow_all`；
    - `urgent_bypass`：`urgency='high'` 的紧急事件（如安全告警/待审批超时）可穿透直发；
    - `quiet_hours`：静音时段（如 `22:00-08:00`），期间非紧急事件攒到次日早上合并发 1 条；
    - `dedup_window_seconds`：相同来源+事件指纹去重。
  - 举例：半小时内某群触发了 4 条文件更新或定时提醒 → 不会连发 4 条，而是在冷却窗口结束时合成 **1 条带来源链接的精简摘要**发出。
- **诚实边界（绕开中枢的外接机器人）**：
  - 若第三方 Hermes 持有**自己的独立飞书 Bot Token**、完全不经过 `c-p-hermes-feishu-1` 或中枢发送 API，技术上我们拦不住它的 HTTP 包；
  - 应对方式：① 在 `plugins/hermes-drawer-hub/SKILL.md` 规范里强制约定“主动发群必须调中枢节流发送接口”；② 群内只保留 `primary_broadcaster_mount_id` 唯一主播报者。

### 1.4 不打开 Web 也能推给员工自己的 Agent（飞书/微信）+ 跨部门友好风险提示
**结论：打通 `SSE -> 托管飞书私聊` 主动转发 + 统一收/发双向开关 + 友好风险提醒。**

- **通道现实**：
  - 外接 Hermes / Muse（带 `dh_ag_...` Token）已可直接连 `GET /api/v1/events/stream`（`plugins/hermes-drawer-hub/event_bridge.py`）；
  - 托管飞书机器人（`c-p-hermes-feishu-1`）目前只收不发，本阶段补齐：订阅 SSE 并按用户开关**主动推送到已配对的飞书私聊（DM）**；
  - 个人微信暂不在本阶段承诺落地，先在通道接口预留 `weixin_dm` 适配器位，避免混杂未验证代码。
- **防刷屏**：个人推送同样复用第 1.3 节的节流合并器 + 单抽屉静音 + “允许转推给我的助手/飞书”显式授权开关。
- **跨部门友好风险提示**：助手严禁冷冰冰报 `403` 或直接泄密正文，必须用大白话说明风险并给出 3 条安全出路（投递公共池 / 单文件临时分享 / 跨抽屉引用）。

---

## 2. 阶段一（P0，立刻开发）：定时收口 + 双向推送 + 节流摘要 + 主动飞书 DM

### 2.1 目标与范围
1. **定时任务入口收口**：
   - 在 `StewardEditors.tsx` / `StewardCenterView.tsx` 中，将未接通的 `cron_digest_expr` 输入框弱化/替换为清晰的「允许 AI 在本群主动播报」开关 + 节流合并策略配置（冷却窗口 `30` 分钟、半小时合并 1 条摘要、静音时段、紧急直发）；
   - 保留 `NotificationPreferencesCard.tsx` 的「我的个人定时简报」（注明“只发给我自己，不进群”）；
   - `ChatPanel.tsx` 明确标注定时任务将在阶段二通过 `HarnessAdapter` 穿透真实引擎。
2. **双向推送缺口补全**：
   - **修复接收端反直觉逻辑**（`backend/app/services/event_service.py`）：当前“0 条订阅默认收全部 normal 事件”改为明确的接收偏好策略（支持「允许接收普通变更」「按抽屉静音」「允许转推给我的助手/飞书私聊」）。
   - **补全公共大抽屉（`company_public` + `org_open`）策略**：支持员工自主订阅或默认接收“发布方主动勾选公开播报”的动态，而不是静默跳过普通员工。
   - **新增发布方开关**：上传/发布文件与 Wiki 时可选 `静默归档` / `通知相关成员` / `通知已授权群`（默认 `通知相关成员`，公共池默认需勾选，防骚扰）。
   - **保持安全红线**：每次投递前重新执行 `resolve_asset_access` / `resolve_collection_access`，被踢成员毫秒级不再收到任何消息。
3. **群与个人统一节流合并器（Digest Coalescer）**：
   - 新增模块：`backend/app/services/push_throttle_service.py`；
   - Redis 键：
     - `push:cooldown:{scope}:{target_id}`（窗口 TTL）
     - `push:buffer:{scope}:{target_id}`（待合并消息列表）
     - `push:dedup:{scope}:{target_id}:{fingerprint}`（短时去重）
   - Worker 定时（如每 60 秒）扫描到期缓冲队列，合并为 1 条结构化摘要发出（不丢事件、不刷屏）；`audit_logs` 记录 `push.coalesced` / `push.delivered` / `push.suppressed`。
4. **托管飞书机器人主动私聊推送（DM）**：
   - `backend/app/api/routes/agents_hub.py`：记录/返回用户已配对的飞书 DM `chat_id` 与允许主动推送开关状态（仅限内部 `X-FEISHU-SERVICE-KEY` 或本人查询）；
   - `plugins/hermes-drawer-hub/feishu_service.py`：每个已启动的 `GroupBot` 增加轻量的 `/api/v1/events/stream` 后台监听任务（或由 Hub 队列触发内部 `POST /internal/push-dm`），仅向**已完成 `/bind` 配对且开启「允许转推飞书私聊」的拥有者**发送摘要卡片；断线自动退避重连，绝不串号。
5. **跨部门友好风险提示**：
   - 更新 `backend/app/services/agent_chat_service.py` 系统提示词与 `drawer/asset` 权限拒绝返回结构：
     - 当用户意图把私有/部门抽屉资料发给无权访问的同事或部门时，禁止直接输出正文，返回友好提示 + 3 条可执行路径（① 投递到公司公共池 / ② 生成单文件临时分享 / ③ 跨抽屉引用并保留 `origin_id` 血缘）。

### 2.2 涉及数据库变更（Alembic `0010_push_throttle_and_preferences`）
- `channel_bindings` 新增：`allow_proactive_broadcast: bool = False`、`throttle_window_minutes: int = 30`、`overflow_policy: str = 'coalesce_digest'`、`quiet_hours_json: dict | None = None`、`urgent_bypass: bool = True`；
- `notification_subscriptions`（或新表 `user_notification_preferences`）新增：`forward_to_agent: bool = False`、`forward_to_feishu_dm: bool = False`、`muted_drawer_ids_json: list`、`throttle_window_minutes: int = 15`、`quiet_hours_json: dict | None = None`；
- 保留原 `cron_digest_expr` 字段避免破坏历史数据，标注为旧兼容字段（不再在主表单暴露）。

### 2.3 阶段一测试与验收门禁
- 单元测试：节流合并器（30 分钟内 4 条事件只发出 1 条合并摘要、`urgency='high'` 穿透直发、静音时段延迟合并、去重指纹生效）；
- 权限测试：成员被踢出抽屉后，缓冲队列里的待发摘要在真正发出前必须二次校验 ACL 并剔除无权条目；
- 权限测试：未配对或未开启 `forward_to_feishu_dm` 时，绝不主动发私聊；
- 前端测试：`tsc --noEmit` 0 错误 + `StewardCenter` / `Phase4Notifications` / 新增节流配置测试全绿；
- 实机验收：在 `82.157.113.188` 上传文件 → 关掉浏览器 → 手机飞书收到经过节流的提醒（或半小时合并摘要）。

---

## 3. 阶段二（P1）：`HarnessAdapter` 统一转换器 + 第三方 Hermes 定时任务与 Skills 穿透

### 3.1 目标与范围
1. **拉取并核实 `vendor/hermes-agent`**：
   - 初始化子模块（固定 commit），确认 `boss-hermes:v0.19.0` 官方 Dashboard/API 对 `cron`、`skills`、`memories` 的真实接口与目录结构；
   - 将核实结果补录进 [11-boss-hermes-deployment.md](./11-boss-hermes-deployment.md)。
2. **定义统一契约 `HarnessAdapter` v1**（`backend/app/services/harness_adapter.py`）：
   - `capabilities() -> {cron, skills, memory, sandbox}`（前端按能力显隐，不报红字）；
   - `list_tasks(mount)` / `upsert_task(mount, task)` / `toggle_task(mount, task_id, enabled)` / `delete_task(mount, task_id)`；
   - `list_skills(mount)` / `get_skill(mount, skill_id)` / `save_skill(mount, skill)` / `import_skill(mount, payload)`；
   - `get_memory_summary(mount)`（只读摘要，严禁泄露跨用户记忆）；
   - 所有接口携带 `schema_version: "v1"`，异常统一映射为标准错误码（`not_supported` / `unreachable` / `conflict` / `invalid_schema`）。
3. **实现 `HermesAgentAdapter`（第一版驱动）**：
   - 通过受保护的内部接口/只读挂载优先读取官方 API；无官方 API 时通过 `plugins/hermes-drawer-hub` 小适配端点安全读写对应实例的 `HERMES_HOME/skills/*/SKILL.md` 与 cron 配置；
   - **安全校验（锁定 `<mount_id>`，禁止只分目录不隔离）**：所有读写强制锁定在当前 `mount_id` 根目录内，`realpath` 后校验边界，拦截 `../`、绝对路径、符号链接逃逸与空字节；接口层先校验 `mount_id` 归属与权限；`SKILL.md` 限制大小上限，写入前自动备份 `.bak.<ts>`，写操作必记 `audit_logs`；严禁助手读取其他助手的 `memories/`、`skills/`、`ROLE.md` / `SOUL.md`；
   - 严禁把仓库 `AGENTS.md` 或 `.env` 暴露进适配器。
4. **打通 `ChatPanel.tsx` 右侧栏「定时」与「技能」**：
   - 从占位符升级为真实数据：**先只读查看（状态、下次运行时间、关联群/私聊、已挂 Skill 清单）→ 再开放启停/编辑/导入**；
   - 同步显示提示：“本定时任务若要发往群聊，仍受中枢节流合并器管控”。

### 3.2 阶段二验收门禁
- `HarnessAdapter` 契约测试（用 Mock 适配器 + `HermesAgentAdapter` 双跑同一套测试，确保未来替换 `SelfHarnessAdapter` 时契约不变）；
- 路径穿越、`mount_id` 越权、符号链接逃逸、跨助手读取记忆/`skills`/`ROLE.md` 与非法 `SKILL.md` 注入拦截测试；
- 升级演练文档：说明如何升级 `vendor/hermes-agent` 子模块并跑回归。

---

## 4. 阶段三（P2）：多助手独立工作目录克隆 + `ROLE.md` 模板 + 技能库克隆

### 4.1 目标与范围
1. **每助手独立工作目录（逻辑隔离）**：
   - 创建助手时，自动初始化 `HERMES_HOME/assistants/<mount_id>/`：`ROLE.md`（人设规则，可同时同步给 Hermes `SOUL.md` 槽位）、`memories/`、`skills/`、`schedules.json`；
   - 依然保留 DB `agent_personas` 作为真源与 Web 编辑入口，落盘文件做单向同步或通过 `HarnessAdapter` 双向受控同步（注明冲突以最新版本为准并留版本备份）；
   - 严格执行 `<mount_id>` 目录锁：每次读写先在接口层校验 `mount_id` 格式与归属，再校验规范化真实路径仍位于 `HERMES_HOME/assistants/<mount_id>/` 内，严禁符号链接逃逸与跨助手互读 `memories/`、`skills/`、`ROLE.md`。
2. **助手与技能一键克隆（基础版）**：
   - 复制一个助手时，可勾选复制项：`ROLE.md` 人设 / 已选 `SKILL.md` / 定时规则模板（默认**停用状态**克隆，防止复制完立刻双倍刷屏）；
   - **安全铁律**：**绝不复制**原助手的抽屉权限、Agent Token、飞书机器人 AppID 或个人记忆（`USER.md` / `MEMORY.md`），新克隆助手必须重新绑定克隆者自己的权限与通道。
3. **可选物理容器沙盒升级路径**：
   - `steward_mounts` 新增 `isolation_mode`（默认 `shared_dir`；高隔离/跑代码岗位可选 `container_sandbox`）；
   - 仅当平台开启沙盒池配置时才展示“升级为独立容器沙盒”，并提供资源配额限制（内存/CPU/磁盘）。

### 4.2 阶段三验收门禁
- 克隆隔离测试：员工 A 克隆员工 B 分享的模板助手后，新助手**只**携带人设与技能，无法读取 B 的任何私有抽屉、记忆或 Token；
- 跨助手隔离测试：使用助手 A 的 `mount_id` 尝试通过 `../`、绝对路径、符号链接或参数替换读取助手 B 的 `memories/`、`skills/`、`ROLE.md` 或接口数据，必须全部拒绝（Fail-Closed）；
- 定时模板默认停用测试：克隆后所有任务初始 `enabled=false`；
- 软删除清理测试：删除助手时保留审计与血缘，归档而非硬删目录，Token 立即失效。

---

## 5. 执行顺序总览

| 顺序 | 阶段 | 核心产出 | 预计依赖 |
| :--- | :--- | :--- | :--- |
| **1** | 阶段一（P0） | 定时收口 + 节流合并摘要 + 双向推送开关 + 飞书 DM 主动推送 + 跨部门友好提示 | 可直接开工 |
| **2** | 阶段二（P1） | `vendor/hermes-agent` 核实 + `HarnessAdapter` v1 + 定时/Skills 穿透到 `ChatPanel` | 需先初始化拉取 `vendor/hermes-agent` |
| **3** | 阶段三（P2） | 每助手独立 `ROLE.md` / `skills/` 目录 + 安全克隆 + 可选物理沙盒预留 | 复用阶段二 `HarnessAdapter` |

> 后续 5 项产品演进（竞品对标评估 + 技能蒸馏市场 + 即时洞察活巡检 + 跨部门受控接力 + 白盒助手工位）统一维护在 [14-enterprise-roadmap-benchmark-and-backlog.md](./14-enterprise-roadmap-benchmark-and-backlog.md)。
