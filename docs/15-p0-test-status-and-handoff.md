# P0 测试进度、缺陷记录与新会话交接

> 更新时间：2026-12-19  
> 当前仓库/分支/提交：本地 + GitHub (`v2-release`) + 测试服务器均对齐 **`5d3c600`**  
> 状态：**测试 ① 已完成测试（暴露 5 项设计/代码缺陷，待先定设计后修复）；测试 ②–⑥ 待测试。**

---

## 一、P0 测试总表

| 编号 | 测试项 | 状态 | 说明 |
| :--- | :--- | :---: | :--- |
| 测试 ① | 即时推飞书私聊 & 受控公共抽屉上传审核闭环 | **已测试（已完成测试）** | 私聊推送链路已通（窗口 B 上传选「通知相关成员」，窗口 A 飞书私聊收到消息）；同步测出 **5 项审批/编译/检索/文案缺陷**（见第二节） |
| 测试 ② | 节流合并（4 条变 1 条摘要，防刷屏） | **待测试** | 测个人 `5 分钟` 合并窗口与 `300s` 同指纹去重 |
| 测试 ③ | 静默上传 / 按抽屉静音 / 关闭飞书转推 | **待测试** | 测发送端静默与接收端关闭/静音两道闸门 |
| 测试 ④ | 飞书群主动播报（群节流 + 隐私锁） | **待测试** | 测群白名单、唯一主播报者、防刷屏与个人抽屉硬排除 |
| 测试 ⑤ | 中途被踢出抽屉，到期不漏推（ACL 二次校验） | **待测试** | 测缓冲期内踢人，到期 flush 阶段重新校验权限 |
| 测试 ⑥ | 跨部门友好风险提醒 | **待测试** | 测无权访问时的友好中文提示与 3 条安全路径 |

---

## 二、测试 ① 实测结论与暴露的 5 项缺陷

- **已验证通过**：窗口 B（`zhangsan`）上传文件并选择「通知相关成员」后，已配对飞书私聊的窗口 A（`admin`）确实收到了消息（符合 `exclude_actor=True`，自己传不会推给自己）。
- **已核实为真实代码/设计缺陷（本次不急着打补丁，先与 [16-upload-and-notification-design.md](16-upload-and-notification-design.md) 对齐上传与通知设计再开发）**：
  1. **并发审批无锁、无状态校验（高危）**：`backend/app/api/routes/governance.py` 中 Web 端审批未加 `with_for_update()`，也未校验当前是否处于待审态；`permission_service.py` 的 `require_approval_stage` 在 `mount_id is None` 时直接跳过。若 `admin` 先驳回为 `rejected`，`subadmin` 未刷新页面再点同意，会直接覆盖成 `published`，不会提示“已被驳回”。Wiki 候选修订审核同样缺锁与状态机校验。
  2. **审批中心看不到已处理记录**：`ApprovalsAndAuditPanel.tsx` 只拉取 `pending` 待办，通过/驳回后条目立刻消失；历史记录藏在 `管理后台 → 审计与血缘`，且为英文 action（如 `governance.asset_rejected`）+ JSON，普通用户找不到、看不懂。
  3. **UI 状态徽标写死误导**：`DrawerWorkspace.tsx` 只要 `publish_status !== "published"` 就显示黄色 `待监管审核 ({status})`，导致被驳回文件显示成 `待监管审核 (rejected)`。
  4. **被驳回文件仍可重复点「编译 Wiki」+ 无幂等去重**：
     - `backend/app/api/routes/wiki.py` 的单文件 `/assets/{asset_id}/ingest` 未拦截 `rejected`/`retracted`，前端按钮也未禁用；
     - 批量一键编译会跳过已引用版本，但单文件按钮每点一次就重新跑 AI，往 `图库视觉索引与素材档案` 叠加新修订（v1→v2→v3）和重复 `WikiCitation`（同一 `origin_id` 出现 3 次），同时往待审塞多条候选；
     - `wiki_service.py` 的 `index`/`log` 页直接以 `force_candidate=False` 正式写入；网页端 Wiki 详情未过滤 `status == 'committed'`。
  5. **检索防污染漏洞（高危）**：群聊模式（`group_mode`）已设 `published_only=True`；但**网页搜索**（`backend/app/api/routes/search.py`）和**私聊/网页对话**（`dm_mode`）默认 `published_only=False`。上传时已写入 `DocumentChunk` 的识图/OCR/标签，即使文件被驳回，仍可能被网页搜索和私聊 AI 召回。

---

## 三、待测试项执行手册（②–⑥）

> **通用前提（只需 1 台测试服务器 `http://82.157.113.188/`）**：
> - 用 **普通窗口 + 无痕窗口** 各登录一个账号；密码一律不写入文档或群聊。
> - 预置账号（见 `backend/app/services/bootstrap_service.py`）：
>   - `admin`（总监管，已在飞书绑定「测试李凯」私聊；密码在服务器 `.env`，权限 `600`）
>   - `subadmin`（李分管，分监管，产品与设计部）
>   - `zhangsan`（张三，员工，市场与销售部）
> - **重要**：后台 `exclude_actor=True`，自己上传不会推给自己，必须 **A 收、B 传**。不要用个人抽屉测群推送或跨账号推送。

### 测试 ②：节流合并（4 条变 1 条摘要）【待测试】
- **要测什么**：窗口期内连续多条变更不刷屏，到期合并成 1 条摘要发到飞书私聊。
- **步骤**：
  1. 窗口 A（`admin`）：`我的助手 → 分配与通知 → 接收与转推偏好`，勾选 `允许主动推送到我已配对的飞书私聊`，`合并窗口` 选 **`5 分钟`** → 点 `保存偏好`。
  2. 窗口 B（`zhangsan`）：在公共/协同抽屉 **1 分钟内连续上传 3～4 个不同名字/内容的小文件**（相同指纹 300s 内会自动去重），均选 `通知相关成员`。
- **预期**：前 5 分钟内手机安静；第 **5～6 分钟**（`worker` 每 60s 扫一次）收到 **1 条合并摘要**，列出这 3～4 个文件。

### 测试 ③：静默上传 / 按抽屉静音 / 关闭飞书转推【待测试】
- **要测什么**：发送端静默选项与接收端静音/总开关都生效。
- **步骤与预期**：
  1. **静默上传**：窗口 B 上传选 `静默归档（不打扰）` → 窗口 A 网页小铃铛与飞书私聊都收不到。
  2. **按抽屉静音**：窗口 A 在 `按抽屉静音` 勾选目标抽屉并保存 → 窗口 B 传普通文件 → 窗口 A 收不到普通提醒。
  3. **关闭飞书转推**：窗口 A 取消勾选 `允许主动推送到我已配对的飞书私聊` 并保存 → 网页小铃铛仍有通知，飞书私聊不再收到。

### 测试 ④：飞书群主动播报（群节流 + 隐私锁）【待测试】
- **要测什么**：群白名单、防刷屏合并摘要、群播报绝不泄露个人抽屉。
- **步骤**：
  1. 窗口 A 进 `管理后台 → 通道与日志`，编辑或新增已有测试群 `李凯`（`oc_68155b45c37cdff2ff332dcb10162dca`，无需新建飞书群），必改/必勾 4 项：
     - `允许群里查阅的抽屉`：勾至少 1 个公共/部门抽屉（如 `公司公共图库与制度库`）
     - `唯一主播报者`：选 `公司 Hermes 主助手`
     - `允许 AI 在本群主动播报`：勾选
     - `启用该群绑定（新增默认停用）`：勾选
     -（可选省时间：先将 `冷却合并窗口` 设为 `0 分钟` 测即时通，再改 `5 分钟` + `合并成 1 条摘要` 测合并；`开启实时变更播报` 与 `允许向白名单抽屉归档文件` 保持不勾。）
  2. 点 `保存群绑定`。
  3. 窗口 B 在已勾选白名单的抽屉上传，下拉选 `通知已授权群` 或 `同时通知成员与已授权群（公共抽屉全员可达）`。
- **预期**：群先能收到即时播报；改 `5 分钟` 后连传 3～4 个不同文件，5～6 分钟收到 1 条群摘要。切到个人抽屉时上传下拉不出现群推送选项。

### 测试 ⑤：中途被踢人，到期不漏推（ACL 二次校验）【待测试】
- **要测什么**：事件进入 Redis 缓冲队列后、到期发送前成员被移出抽屉，不能收到消息。
- **步骤**：
  1. 准备协同抽屉（含 `admin`、`zhangsan`、`subadmin`），接收方将 `合并窗口` 设为 `5 分钟`。
  2. 窗口 B 上传 1 个文件进缓冲后，**在 5 分钟内**把 `subadmin` 移出该抽屉。
- **预期**：第 5～6 分钟 flush 时被踢出的账号收不到消息，审计日志记 `push.suppressed`。

### 测试 ⑥：跨部门友好风险提醒【待测试】
- **要测什么**：员工问及无权访问的资料时，不报错 403、不漏内容，且给出友好风险提示与安全路径。
- **步骤**：用窗口 B（`zhangsan`）在网页对话或飞书里询问一个其无权访问的抽屉/文件。
- **预期**：助手回复大白话风险提示 + 3 条安全路径（脱敏投递公共池 / 单文件临时分享 / 发起跨抽屉引用保留血缘）。

---

## 四、新会话压缩交接摘要

### 1. 项目与环境现状
- **项目**：企业抽屉式知识协同中枢（`e:\Amireux\Music\c-p`），GitHub `https://github.com/Leemarry/c-hermes-agent.git`（分支 `v2-release`），Ubuntu 测试服 `ubuntu@82.157.113.188:/home/ubuntu/projects/c-p`（nginx `:80` → web `:3000`，api `127.0.0.1:8100`，Alembic `0010_push_throttle_prefs (head)`）。
- **已上线提交 `5d3c600`（Phase 1 / P0）**：
  - `channel_bindings` 主动播报与节流字段 + `user_notification_preferences` 表；
  - `push_throttle_service.py`（Redis 合并窗口、300s 去重、上海时区静音时段、紧急穿透、flush 前二次 ACL 校验）；
  - `plugins/hermes-drawer-hub/feishu_service.py` 新增 `POST /internal/push`（Bearer 鉴权 + 严格锁 `mount_id`）；已修复 `reply(200, status='sent')` 重复参数 Bug（`5d3c600`）；
  - 前端：`NotificationPreferencesCard.tsx`（位于 `我的助手 → 分配与通知 → 接收与转推偏好`）、`StewardEditors.tsx` 群防刷屏表单、`DrawerWorkspace.tsx` 上传通知下拉；
  - `agent_chat_service.py` 跨部门友好风险提醒。
- **已验证结果**：后端 P0 单测 8/8 通过；`tsc --noEmit` 0 错；前端相关单测 32/32 通过；容器内 `test_feishu_service.py` 13/13 OK；线上 7 容器全 `Up`，飞书 WS 已连。

### 2. 不可违背的安全红线与协作规范
- **安全红线**（详见 `AGENTS.md` §3 及 `docs/13`）：
  1. 检索/推送/读取 DB 层 Fail-Closed ACL（到期 flush 前再次重算权限）；
  2. `group_mode` 永久排除所有 `personal` 抽屉（含超管），群聊禁审批；
  3. Agent 动作必须经 Web 显式委托确认；
  4. `origin_id` 不可变、`audit_logs` Append-Only；
  5. **只分目录不等于安全隔离**：所有文件与适配器操作锁定 `<mount_id>` 根目录，拦截 `../`/绝对路径/软链/空字节，禁止跨助手读写记忆/技能/`ROLE.md`。
- **开发/部署约定**：
  - 禁止在聊天、文档、日志、提交中输出任何 `.env` 密码、API Key、Token；
  - GitHub 推送经本地代理 `127.0.0.1:7990`，测试服 SSH 用 `id_ed25519_cp_test`（不让用户手敲命令）；
  - 严禁在生产库跑 `pytest`，严禁动 TDengine 容器，本地 Windows 不起 Docker；
  - 可按需把独立、不重叠的前端/单测切片交给 `tools/dsh-headless.cmd`（保持 `workspace-write --approval-policy never`，改完必须 `git diff` + 测试验收）；
  - 遵循 `ponytail` 原则：最小改动解决问题，不削减校验与安全测试。

### 3. 已知未解决的历史/环境项（与 P0 无关）
- 本地 Windows 无 Postgres：`test_steward_contracts.py` 的 2 个 DB 集成测试报 `socket.gaierror`；
- 本地 `services/channel-agent-runtime` 缺 `croniter`；
- `agent-kit/sse_bridge.py:24` Ruff `BLE001`；
- 前端全量测试另有 2 个无关旧断言差异（`IdentityLinkCard` / `ApprovalsAndAuditPanel`）；
- `test_feishu_service.py` 需在 `c-p-hermes-feishu-1` 容器内运行。

### 4. 接下来要做的事（严格按顺序）
1. **先拍板设计**：讨论并定稿 [16-upload-and-notification-design.md](16-upload-and-notification-design.md)（上传审核状态机、Wiki 防重编译、检索防污染、通知路由与开关简化）；
2. **修复测试 ① 缺陷**：按拍板后的设计一次性修完上述 5 项缺陷 + 补单测 + 部署到 `82.157.113.188`；
3. **续测测试 ②–⑥**：用户按本文第三节验证并更新状态；
4. **Phase 2（P1）**：挂载 `vendor/hermes-agent` + `HarnessAdapter` v1 + `ChatPanel.tsx` 右侧栏穿透真实定时任务与技能（严格 `<mount_id>` 隔离）；
5. **Phase 3（P2）**：每助手独立 `<mount_id>` 目录 + `ROLE.md` 同步 + 安全克隆 + 可选容器沙盒。

---

## 五、新会话可直接粘贴的开场提示

```text
请先阅读 docs/15-p0-test-status-and-handoff.md 和 docs/16-upload-and-notification-design.md。
当前进度：仓库 v2-release 与测试服 82.157.113.188 已对齐 5d3c600；P0 测试 ① 已完成并发现 5 项审批/编译/检索/文案缺陷，测试 ②–⑥ 待测。
不要急着改代码：先按 docs/16 和我确认「上传与通知」设计决策，定稿后再修复测试 ① 的缺陷并部署续测。
```
