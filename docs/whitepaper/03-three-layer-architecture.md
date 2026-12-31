# 第 03 章 · 三层架构（独立生命体，只走公开协议）

> 状态：现行规范 ｜ 权威依据：[白皮书目录](./README.md) ｜ 最后对齐：2026-12-31
> 相关：[第 04 章 安全与隐私](./04-security-and-privacy.md)、[开发 01 · 目录与命名](../development/01-directory-and-naming.md)

## 3.1 架构图

```text
┌──────────────────────┐   MCP / REST（Agent Token + Web 委托）   ┌──────────────────────┐
│ ① Agent Harness      │ ─────────────────────────────────────▶ │ ② 企业底座 Kernel    │
│   平台自带一套先行    │ ◀───────────────────────────────────── │   唯一数据与权限真相源 │
│   （协议可换）        │              SSE / Webhook 事件         │                      │
└──────────────────────┘                                         └──────────────────────┘
                                                                    ▲          │
                                      REST / MCP（用户身份 / 服务凭证）│          │ SSE / Webhook 事件
                                                                    │          ▼
                                                       ┌──────────────────────────────┐
                                                       │ ③ 独立企业业务服务（每行业一个） │
                                                       │   自己的库 / 页面 / 规则 / Agent 资产 │
                                                       └──────────────────────────────┘

业务 Agent 的 prompt / skills 定义在业务服务里，运行时交给 Harness（虚线：注册 / 调用）
```

## 3.2 三个部署单元的职责

| 部署单元 | 负责 | 不负责（绝对不碰） |
| --- | --- | --- |
| **① Agent Harness**（独立服务） | 模型调用循环、推理、工具编排；Skill、记忆、定时、子任务、隔离沙箱；飞书 / 微信 / 桌面 / Web 对话等通道接入；**快问**（内置只读助手预设：零记忆、零技能、零写权限）与**我的助手**（员工的个人助手实例）；对话记录 | 不存权威资料、不判 ACL、不写授权 / 配额 / 审计账本、不直连底座数据库 |
| **② 企业底座 Kernel**（独立服务） | 租户、企业大云盘、空间、个人小盘、部门 / 小组；文件 / 图库 / Wiki、版本 Diff、回滚、`origin_id` 血缘；ACL 与 Web 显式委托授权、配额、只增双署名审计；全文 + 向量检索、LLM Wiki；REST API、MCP 工具端点、事件总线、待办通知 | 不承载特定 LLM 会话循环 / 通道机器人；不写任何行业业务规则；不把业务页面打包进自己的前端；**不做“模型型 Agent 的推理”** |
| **③ 企业业务服务**（每行业独立服务） | 行业数据模型、业务规则、自己的数据库、自己的页面与独立部署版本、业务 Agent 的 prompt / skills / 业务工具声明 | 不直接写底座表、不改底座迁移；不重造文件存储 / 权限 / 审计；不再以同进程插件 / 同前端构建形式塞进底座 |

> **归属口诀**：第二个行业也一定要用的 → 底座；只有某个行业才用的 → 业务服务；跟模型、技能、记忆、定时、沙箱、聊天软件有关的 → Harness。

## 3.3 落地方式（2026-12-31 拍板）

**同一个仓库里先做三个可独立部署的服务**（底座、Harness、业务服务，各自进程 / 各自数据库 / 各自端口，只走 REST / MCP / SSE / Webhook），接口稳定后再考虑拆仓库。业务服务先拿 **按摩门店** 做第一个样板迁移到独立服务。

- 过渡期不推倒重写，按「先抽 Harness → 再抽业务服务 → 再补新机制」的顺序分阶段迁移（见 [第 06 章 路线图](./06-roadmap.md)）；
- 迁移期间旧的边界测试、安全测试、集成测试基线必须继续通过；
- 任何两层之间**禁止**共享数据库连接、禁止直接 import 对方内部模块、禁止跨层外键 / Join。

## 3.4 模型与后台 AI 任务的归属

- **目标态**：所有模型调用（对话 / 快问 / 我的助手 / 业务 Agent，以及入库分类、识图 OCR、LLM Wiki 编译、向量化、查询改写等）都由 **Harness** 执行；底座只负责“派任务、把数据出口闸门、收结果并落库、写审计”。
- **迁移期例外**：现有 `backend/app/services/ai_client.py` 及解析流水线可先保留做后台富化，但必须继续走同一套 `ai_privacy_mode` 检查，且**不得**承担任何对话 / Agent 循环；后续按阶段迁往 Harness 的 Worker 能力。

## 3.5 现状资产归属对照（改造起点）

| 现有资产 | 现在是什么 | 目标归属 | 动作 |
| --- | --- | --- | --- |
| `backend/app/{api,services,models}` 中抽屉 / 文件 / ACL / 配额 / 血缘 / 审计 / Wiki / 搜索 / MCP 网关 | 底座本体 | Kernel | 保留，继续加固 |
| `backend/app/biz_host/` + `biz/massage_store/` | 同进程插件：`loader.py` 用 importlib 把 router 挂进同一个 FastAPI；独立迁移表但共享一个数据库实例 | 业务服务 | 升级为独立服务；底座改为「服务注册 + 凭证 + 事件契约 + 薄导航」 |
| `frontend/scripts/sync-biz-registry.mjs` + `frontend/src/app/biz/[module]/[page]` | 构建前扫 `biz/*/module.yaml`，把业务页面编进同一个 Next 构建 | 业务服务（前端） | 随业务服务独立部署；底座前端只留入口跳转 |
| `backend/app/services/{ask_ai_service,steward_runtime_service,assistant_jobs,runtime_layers}.py` | Agent 能力长在底座进程里：快问问答、模型代理与工具校验、定时提醒、bwrap 沙盒 / StateStore | Harness | 搬迁为独立服务；底座只留 MCP 工具端点与校验 |
| `plugins/hermes-drawer-hub/`、`services/harness-agent/engine.py` | Hermes + 飞书接线插件；`engine.py` 仅是 13 行 `Engine` Protocol 空壳 | Harness | 平台自带 Harness 第一个实现；Hermes 作为后续适配器；Protocol 扩成真正服务契约 |
| 统一对话 `/chat/assistants` + `ChatPanel.tsx` | 一个下拉里混着快问（`mount_id=null`）、我的助手（`StewardMount`）、业务模块企业 Agent（`biz chat_agent`） | Harness 客户端 | 对话与快问 / 我的助手归 Harness；业务 Agent 归业务服务；底座不承载 |
| `agent-kit/`、`plugins/workbuddy-connector/`、`packages/drawer-git-sync/`、`agent-kit/doubao-sync/` | 外部接入雏形：MCP + SSE、Git 同步、外部客户端连接器 | 接口契约（保留） | 作为三层解耦后的现成接入面继续演进 |

> 过渡期目录名（`backend/`、`frontend/`、`biz/`、`packages/`、`plugins/`）与目标名（`kernel/`、`web-console/`、`business-services/`、`shared-libs/`、`integrations/`）的映射见 [开发 01 · 工程目录与命名](../development/01-directory-and-naming.md)。
