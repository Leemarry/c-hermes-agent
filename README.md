# 企业抽屉式知识协同中枢（Enterprise Drawer & LLM Wiki Hub）

一句话理解本项目：

> **左边是公司/个人的“知识抽屉中枢”（文件、图库、LLM Wiki、权限、审批、血缘、审计和网页端）；右边是可以按 `Ctrl+C / Ctrl+V` 复制多份的 `Hermes Agent` 助手。**
> **老板和每个员工用的都是同一套 Hermes 模板，差别只有三个：各自独立的 Token 身份证、各自的记忆目录、以及网页里勾选开放的权限范围（老板权限最大）。**

---

## 1. 角色与运行流程图（老板 vs 员工 vs 群聊）

```text
[ 知识抽屉中枢：存储 / 分享 / 审批 / 权限 / 审计 / Web 网页 ]
          ▲
          ├── 标准插件 / MCP ── 老板的 Hermes（1 份，权限最大）
          │                        • 老板私聊：公司公共抽屉 + 老板自己的私有抽屉
          │                        • 飞书群聊：仅读群白名单授权的公共抽屉（绝不露任何私人抽屉）
          │
          ├── 标准插件 / MCP ── 员工张三自建的 Hermes（可单独安装副本）
          │                        • 独立 Token + 独立记忆目录
          │                        • 只看张三有权限且在网页显式勾选开放的抽屉
          │
          ├── 标准 MCP ─────── 员工李四的 Muse AI（别家公司产品，非 Hermes 复制）
          │                        • 只需粘贴 MCP 地址 + 李四独立 Token
          │                        • 同样受网页勾选权限与审计日志约束
          │
          └── 标准插件 / MCP ── 后期：自研企业版 Harness / 文档助手 / 整理助手
                                   （同一套 MCP 接口无缝平替，底座零返工）
```

**哪些东西能 `Ctrl+C / Ctrl+V` 复制克隆？哪些不能？**

| 类别 | 能否直接复制克隆 | 说明 |
| :--- | :---: | :--- |
| Hermes 运行程序、镜像 | 可以 | 大家都用同一个 `boss-hermes:v0.19.0` 镜像或 `vendor/hermes-agent` |
| 技能（Skills）、人设模板、MCP 格式 | 可以 | 如“项目经理”“文档助手”“整理助手”模板，复制一份改名即可 |
| **Token 身份证** | **不能共用** | 每个人/每个角色单独签发一把，否则会越权并记错审计责任人 |
| **记忆与会话目录（`HERMES_HOME`）** | **不能共用** | 每个人独立目录，避免私人聊天记录和记忆互串 |
| **飞书机器人凭证** | **按需单独扫码** | 除非本来就要共用同一个群机器人 |

---

## 2. 完整仓库目录结构

```text
c-p/
├── README.md                        # 本文件：项目总览、目录结构、克隆思路与上手指南
├── AGENTS.md                        # AI 开发规范与 6 条不可违背的安全红线
├── compose.yaml                     # 全栈 Docker Compose 编排（DB/Redis/MinIO/API/Worker/Web/Feishu）
├── .env.example                     # 环境变量模板（真实 .env 绝不入库）
├── .gitmodules                      # Git 子模块配置（指向 NousResearch/hermes-agent）
│
├── backend/                         # 核心中枢后端（Python 3.12 + FastAPI + FastMCP + SQLAlchemy）
│   ├── app/
│   │   ├── api/routes/              # HTTP 接口（抽屉、资产、搜索、Wiki、审批、管理后台、agents_hub、chat 等）
│   │   ├── mcp/                     # 对外标准 MCP Server（/api/v1/mcp，共 13 个工具，权限强校验）
│   │   ├── models/                  # PostgreSQL 表模型（租户、用户、抽屉、配额、血缘、审计、Agent 挂载与授权）
│   │   ├── schemas/                 # 请求/响应契约校验
│   │   ├── services/                # 权限解析、配额、Wiki 编译、向量检索、审计、通知等核心业务
│   │   └── worker.py                # 异步任务 Worker（解析、OCR、Wiki 编译、简报推送）
│   ├── alembic/versions/            # 数据库迁移脚本
│   └── tests/                       # 后端单元与集成测试（隔离测试库执行，禁止连生产库）
│
├── frontend/                        # 白盒 Web 工作台（Next.js 15 App Router + TypeScript + Tailwind）
│   └── src/
│       ├── app/                     # 页面入口与同源 API 代理 (/api/v1/[...path])
│       ├── components/              # 业务组件
│       │   ├── AgentHubPanel.tsx    # 「我的助手」主页面（4 个紧凑标签页：模型与通道 / 权限 / 外部接入 / 分配与通知）
│       │   ├── AgentsConsole.tsx    # 复用的细粒度权限矩阵、独立 Token 签发、身份绑定、通知与代操作日志
│       │   ├── AgentWizardModal.tsx # 「新建助手」三步向导（选人设 → 选模型 → 显式勾选授权）
│       │   ├── AgentFeishuModal.tsx # 飞书机器人扫码创建 / 关联已有机器人 / 已接入群列表弹窗
│       │   ├── ChatPanel.tsx        # 站内对话页
│       │   ├── DrawerWorkspace.tsx  # 抽屉工作台（文件、图库、Wiki、分享、版本历史与血缘）
│       │   ├── ApprovalsAndAuditPanel.tsx # 待办审批与审计日志
│       │   ├── ModelsAdminPanel.tsx # 管理后台 → 模型池配置（OpenAI 兼容多厂商）
│       │   ├── StewardCenter*.tsx   # 管理后台 → 通道与日志（群↔抽屉白名单、唯一主播报者）
│       │   └── TenantOrgPanel.tsx   # 管理后台 → 租户与组织
│       └── lib/                     # API 封装、SSE 流、类型定义与中文显示映射
│
├── vendor/
│   └── hermes-agent/                # [Git 子模块] 上游 NousResearch/hermes-agent（独立维护，随时更新）
│
├── plugins/
│   └── hermes-drawer-hub/           # 对外标准插件包：给 Hermes 挂载的抽屉中枢插件 & 飞书扫码服务
│       ├── SKILL.md                 # 插件技能说明
│       ├── feishu_service.py        # 飞书机器人扫码绑定与事件接收服务
│       ├── event_bridge.py          # 事件桥接
│       ├── mcp-config.template.yaml # Hermes MCP 连接模板
│       └── Dockerfile
│
├── services/                        # 可独立启停的扩展服务
│   ├── harness-agent/               # [后续自研平替] 公司自研企业级 Harness 骨架
│   └── channel-agent-runtime/       # 多通道运行时（企微 / 邮箱 / 个人微信等，按开关启停）
│
├── agent-kit/                       # 员工侧轻量接入套件（SKILL.md、Hermes/Muse 对接指南、SSE 桥接脚本）
├── scripts/                         # 维护脚本（如一键更新上游 vendor/hermes-agent 子模块）
│   ├── update-hermes.ps1
│   └── update-hermes.sh
└── docs/                            # 架构设计文档（00–11，含口径说明、部署说明与真实截图流程图）
    ├── 10-hermes-muse-mcp-and-migration.md  # Hermes/自研Harness/Muse/MCP 全口径 + 真实截图流程图
    ├── 11-boss-hermes-deployment.md         # 当前公司 Hermes 与官方 Dashboard 部署运维说明
    └── assets/mcp-flow/                     # 文档配图（真实项目截图）
```

> 注：本地目录 `docs/v1-retrospective/`（截图与录屏素材）、`tools/`、`*.bundle`、`.env` 均已在 [.gitignore](./.gitignore) 中忽略，不会推送到 GitHub。

---

## 3. 页面里「新建助手」「新建 Agent 接入凭证」「高级设置」到底什么关系？

这是大家最容易看混的地方，用三句话讲清楚：

1. **「新建助手」（右上角按钮）**：在网页里创建一个**完整的助手档案**（名字 + 人设 + 模型 + 通道 + 默认绑好一把专用 Token + 网页权限）。老板的 `公司 Hermes 主助手` 就是这样一份档案。
2. **「权限」标签页（以前叫「它能做什么」）**：管的是**当前选中助手的那把 Token** 允许替你做哪些事。里面的 4 张白话卡片和折叠起来的「全部细粒度权限」控制的是**同一份数据库权限**，保存后自动同步。
3. **「外部接入 / 克隆 (MCP)」里的「签发外部独立 Token」（以前叫「高级设置 → 新建 Agent 接入凭证」）**：**不是让你再建一遍上面那个助手！** 它只用来给**员工自己电脑/小服务器上的 Hermes / Muse，或者按 `Ctrl+C / Ctrl+V` 复制出来的新助手**发一把独立的身份证钥匙（Bearer Token）。

---

## 4. 怎么更新上游开源 `Hermes Agent`？

上游开源仓库挂载在 `vendor/hermes-agent`（Git 子模块），和我们自己的业务代码物理隔离，后续不用手工到处覆盖文件：

- **首次克隆本项目后拉取子模块**：
  ```bash
  git clone --recurse-submodules https://github.com/Leemarry/c-hermes-agent.git
  # 若已克隆但 vendor/hermes-agent 为空：
  git submodule update --init --depth 1 vendor/hermes-agent
  ```
- **定期跟进上游最新代码**：
  - Windows（PowerShell）：
    ```powershell
    .\scripts\update-hermes.ps1
    # 如需走本地代理：
    .\scripts\update-hermes.ps1 -Proxy http://127.0.0.1:7990
    ```
  - Linux / macOS：
    ```bash
    ./scripts/update-hermes.sh
    ```
  - 更新完成后按提示提交新的子模块版本号即可：`git add vendor/hermes-agent && git commit -m "chore: bump hermes-agent"`。

---

## 5. 快速启动（本地 / 服务器）

```bash
cp .env.example .env   # 填入强随机密钥与模型配置，绝不要提交 .env
docker compose up -d --build
# 如需同时开启飞书机器人扫码服务：
docker compose --profile hermes-feishu up -d --build
```

- 后端健康检查：`http://127.0.0.1:8100/api/v1/healthz`
- 前端 Web 工作台：`http://127.0.0.1:3000`（生产/测试服务器通过 `compose.yaml` 暴露到 `80`）
- 老板侧 `Hermes Agent` 运行时官方自带蓝绿 Web 控制台（`hermes dashboard --skip-build --no-open`），公网访问必须启用密码认证或仅绑定 `127.0.0.1` + SSH 隧道访问，禁止无鉴权裸奔公网。

---

## 6. 核心安全红线（摘要）

1. **权限与检索原子强绑定（Fail-Closed）**：数据库查询层显式带入 `tenant_id` 与有权限的 `drawer_id`，被踢出立即失效。
2. **AI 权限三重校验**：用户本人权能 + Web 显式勾选确认 + 高危操作保护。
3. **最源头血缘不可断链**：`origin_id` 初次上传即固定，转发/派生永不抹除原始上传人。
4. **审计账本只增不删**：`audit_logs` 禁止 `UPDATE` / `DELETE`，AI 代操作双署名记录。
5. **原始文件不可变与版本可回溯**：修改产生新 `AssetVersion` 与 Diff。
6. **白盒优先（UI Parity）**：凡 AI/MCP 能执行的核心操作，Web 端必须可见、可追、可人工覆盖。

完整架构与设计细节见 [`AGENTS.md`](./AGENTS.md) 与 [`docs/`](./docs/)（`00`–`08`）。
