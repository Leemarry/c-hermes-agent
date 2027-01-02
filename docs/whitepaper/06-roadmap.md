# 第 06 章 · 迁移路线与待办

> 状态：现行规范 ｜ 权威依据：[白皮书目录](./README.md) ｜ 最后对齐：2026-12-31

## 6.1 分阶段迁移路线（strangler，不推倒重写）

| 阶段 | 内容 | 验收 |
| --- | --- | --- |
| **P0 文档定稿（已完成）** | 白皮书收为 `docs/whitepaper/`（01–07 只写大方向 + 08 理解图）；开发文档收为 `docs/development/`（01–08 细节 + 09 交接）；清理过期历史文档与无用图片 | 白皮书 / 开发文档 / 交接分家，目录页 / AGENTS / 理解图一致，无断链 |
| **P1 Harness 独立化（待确认开工）** | 建 `harness/` 独立服务；先吸收快问、我的助手、模型代理、定时与沙盒；底座只留检索 / 读取 MCP 与数据出口闸门；Web 对话变 Harness 客户端；`backend/` 改名 `kernel/`、对话 UI 迁去 `harness/web-chat/` | 底座不调模型可跑通快问；隐私出口闸门测试全过；换 Harness 不影响资料与授权 |
| **P2 业务服务独立化** | 按摩门店迁为第一个独立服务（`business-services/massage_store/`，独立进程 / 库 / 页面 / 迁移）；`kernel/app/biz_registry/` 取代 `biz_host` 同进程 loader；删 `@biz/*`、`sync-biz-registry.mjs`、`frontend/src/app/biz/[module]`；`frontend/` 改名 `web-console/`；`packages/`→`shared-libs/`、`plugins/`→`integrations/` | 删除业务服务后底座照常启动且测试全过；契约测试通过；空 `business-services/` 底座全过 |
| **P3 领域补齐** | 空间级 Fork 派生、外部业务服务事件订阅（Webhook / SSE + 签名）、员工离职交接全流程、部门 / 小组群体入口显式化 | 六机制全部可用；离职后毫秒级无权、个人盘可交接 |
| **P4 生态开放** | Hermes 适配器（`harness/adapters/hermes/`）、BYO 客户端接入、本地模型 Harness 登记（`local_only` 接入） | BYO 只能拿到被允许级别；`local_only` / `disabled` 红线测试通过 |
| **协作闭环分批** | 第一批（已落地）：`collab` 单空间目标 / 多负责人任务 / DAG 看板与连线图（坐标落库）/ 计划变更对比确认卡 / `LangGraph` + Checkpointer / 站内轻群聊 / `/进度汇报` 只读汇总 / IDE 式右侧多标签预览工作台；第二批（待建）：拖拽式 AI 流程图编辑器、桌面端「本地电脑」授权模式、悬浮语音胶囊、跨空间 Fork | 第一批全量实库测试、前端 E2E 与测试服验收通过；第二批确认后另行排期 |

## 6.2 P1 开工前必须先补的设计

1. `harness/` 服务设计（属于开发文档，写到 `docs/development/`，例如 `10-agent-harness.md`；不改白皮书）：模型循环、快问 / 我的助手 / 业务 Agent 运行、定时、沙箱、通道、如何经 REST / MCP / SSE 调底座、模型信任级别（`is_local_private`）与隐私出口闸门握手。
2. 业务服务契约落地物：`contracts/biz-module.schema.json`（校验 `module.yaml`）、`contracts/mcp-tools.yaml`、`contracts/events.schema.json`；契约文字见 [开发 07 · 业务服务契约](../development/07-business-service-contract.md)。
3. `business-services/_template/` 脚手架（P2 搬迁时与按摩门店样板同时建）。

## 6.3 未来功能池（原 backlog，2026-12-30 拍板保留）

| 编号 | 功能 | 状态 | 说明 |
| --- | --- | --- | --- |
| F-1 | 员工零配置体验 | 待开发 | 管理员统一配置租户模型池与飞书通道；普通员工不接触 API Key、模型参数与命令行 |
| F-2 | 离职 / 转岗知识交接包 | 待开发（P3 一并做） | 基于 `origin_id` 血缘、空间归属与审计日志，一键生成交接清单并原子转移权限 |
| F-3 | 知识缺口闭环 | 待开发 | 快问 `no_hits` 自动沉淀缺口 → 指派领域负责人补充 → 月度缺口报表 |
| F-4 | 制度时效与冲突巡检 | 待开发 | 检测制度过期、版本冲突、引用作废文件并主动推送负责人 |
| F-5 | IM 转发即归档 & 每日晨报 | 待开发 | 飞书 / 企微转发消息、图片自动归档；每天推送「今天与你有关的 3 件事」 |
| F-6 | 前端巨石页面拆路由 | 待开发 | 将 `frontend/src/app/page.tsx` 按 Next.js App Router 拆为独立页面路由并引入 TanStack Query |
| F-7 | Tauri 桌面端 Rust 免依赖同步 | 待开发 | 用 Rust 替代 Python / Tk + 本机 Git 依赖，单安装包 + 系统托盘 |
| F-8 | 通用结构化记录抽象评估 | 观察中 | 等第 2 个业务服务（餐饮 / 银行）出现 ≥3 处同构 CRUD 时，再评估是否抽公共 SDK（不是塞回 kernel） |
| F-9 | 按摩门店二期 | 待开发 | 技师手册自动出题考核、顾客反馈只读接入、机器人 IoT 异常只读接入 |
| L-1 | AI 预审助手（管理员独立窗口） | 延后 | 风险等级预判 + 敏感词提醒 + 回 `1` 拍板；显式低风险辅助免审默认关闭且全审计 |
| L-2 | 在线 Word / Excel 协同编辑 | 延后 | 不自研；按需外接 OnlyOffice / Collabora（保存生成新 `AssetVersion`） |
| L-3 | 在线绘图白板 & AI 绘图 | 延后 | 按需集成 Excalidraw / tldraw 或 OpenAI 兼容 Images API，结果存回图库保留 `parent_asset_id` |
| L-4 | RAGFlow / PaddleOCR 重型解析插件 | 延后 | 仅做可插拔 `DocumentParserAdapter`，受 `local_only` 出域开关控制 |
| L-5 | 员工数据透明化范围 | 待定 | 员工日常使用数据对主管可见边界暂缓决策 |

## 6.4 永久禁做

- 不得重新引入 `workspace_mode` / 个人版界面 / 价格规划页 / 三端架构页（员工私有空间 `drawer_type="personal"` 保留）；
- 不得把业务词或业务实现写回底座；
- 不得把业务页面重新打包进底座前端；
- 不得在无确认下开启下一阶段或重写现有安全红线与边界测试。
