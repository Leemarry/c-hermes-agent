# 30 · 第二轮施工计划与执行日志（W11 企业治理四项 + W12 Harness 独立收口与 P4 生态）

> **立项日期**：2027-01-02（用户两小时定时触发授权启动）
> **上位总纲**：[`docs/development/28-ai-agency-progress-and-template-discussion.md`](./28-ai-agency-progress-and-template-discussion.md) 第 4 节「第二轮」
> **配套门禁台账**：[`docs/development/25-feature-locks.md`](./25-feature-locks.md)
> **范围红线**：本轮只做 **第二轮（W11 + W12）**，绝不混做第三阶段 **W9（桌面端 + 本机 Harness）**；严禁修改或提交 `docs/whitepaper/**`、禁提目录、`git push`、云端测试服及用户本机 `c-p-db-1` 现有测试数据。

---

## 1. 分波次施工清单

### Wave A · W11 企业治理四项（白皮书 P3）

- [x] **A0 · 迁移与基线同步**：新增 Kernel 迁移 `20270109_p3_fork_events.py`（`drawers.forked_from_drawer_id`、`external_event_subscriptions`、`external_event_deliveries`，全部 `tenant_id` 带 `ON DELETE RESTRICT`），同步 `kernel/tests/test_v3_database_baseline.py`。
- [x] **A1 · W11-1 空间级 Fork**：`kernel/app/services/drawer_fork_service.py` + `POST /api/v1/drawers/{drawer_id}/fork`（实时 SQL ACL、禁非主人 Fork 个人盘、禁非总监管放宽隐私档位、独立划拨配额池、克隆可访问目录/已发布文件与分块且**严格保留不可变 `origin_id` 并写 `parent_asset_id` / `derivation_type='fork'`**、可选克隆 Wiki、写 `drawer.fork` 只增审计）+ 前端 `DrawerWorkspace.tsx` 派生入口与弹窗。
- [x] **A2 · W11-2 外部业务服务事件订阅（Webhook / SSE）**：`kernel/app/services/external_event_service.py`（HMAC-SHA256 签名与验签、SSRF 防护、个人盘硬禁发外部事件、`disabled` 空间自动脱敏仅发元数据、失败指数退避重试与投递日志）+ `worker.py` 定时投递 + `event_service.py` 自动接入 + `/api/v1/biz-registry/event-subscriptions` CRUD/测试/SSE 流 + 前端 `AdminBizModulesPanel.tsx` 外部事件订阅管理卡片。
- [x] **A3 · W11-3 员工离职 / 转岗交接全流程**：`kernel/app/services/offboarding_service.py` + `POST /api/v1/org/users/{user_id}/offboard` + `PATCH /api/v1/org/users/{user_id}/department`（单事务原子封号、立即吊销全部 `AgentToken` / `AgentDelegationGrant` / `StewardMount` / 外部身份绑定 / 穿透票据、移出小组与直授权限、协同空间 owner 移交或解散回收配额、个人盘归档禁 AI 或交接保 `origin_id`、全程只增审计）+ 前端 `TenantOrgPanel.tsx` 调部门与离职交接弹窗。
- [x] **A4 · W11-4 部门 / 小组群体管理与空间授权显式化**：`DELETE /api/v1/org/groups/{group_id}`（同步清理关联 `DrawerGrant`/`CollectionGrant` 与审计）+ 前端 `TenantOrgPanel.tsx` 小组新建/成员编辑/删除 + 核对 `DrawerWorkspace.tsx` 空间授权显式支持个人/部门/小组。
- [x] **A5 · Wave A 行为锁与本地提交**：`kernel/tests/test_w11_p3_governance.py`（4 条真 PG 集成锁）+ `web-console/src/components/__tests__/Round2Governance.test.mjs`；跑通 ruff + 真 PG + `web-console` 测试并做本地 commit。

### Wave B · W12 Harness 独立收口（P1 残留）+ P4 生态开放

- [x] **B1 · W12-1 8 个老 AI/运行时服务迁入 Harness + HTTP 代理桥 + 强化边界锁**：
  - 在 `harness/app/runtime_services/` 落成 8 个独立模块（避开静态边界保留词 `app.services`）与 `/api/harness/internal/*` 内部受权接口；
  - Kernel 新增 `kernel/app/services/harness_bridge.py`：在配置 `KERNEL_DELEGATE_LLM_TO_HARNESS=true` 与 `HARNESS_BASE_URL` 时将实时模型推理统一经 HTTP + `X-Service-Token` 委派给独立 `harness/`，同时保持删去 `harness/` 与 `business-services/` 后 Kernel 单测与构建 100% 通过；
  - 加强 `kernel/tests/test_biz_boundary.py`（新增 R5/R6 边界测试，零厂商 SDK 硬编码与无跨层导入）。
- [x] **B2 · W12-2 P4 生态开放（本地私有模型 Harness 登记 + Hermes 独立适配器 + BYO 接入）**：
  - 新增 Kernel 迁移 `20270110_p4_harness_reg.py`（`harness_registrations` 表）与 `/api/v1/harness-registry` 管理接口；
  - `internal_harness.py` 接入 `X-Harness-Key` 权威判定：BYO 硬封顶 `cloud_allowed`，已登记 `local_private` 节点且匹配租户私有模型才放行 `local_only`，停用节点或变更 URL 后的旧密钥 Fail-Closed 403；
  - 新增 `harness/adapters/hermes/` 独立适配器与 `harness/app/routes/byo.py`（OpenAI 兼容 BYO 入口，强制 `model_source='external'`）；
  - 前端 `AdminBizModulesPanel.tsx` 新增「Harness 节点与生态接入」管理卡片。
- [x] **B3 · 全量验证、容器重建、台账更新与本地提交**：
  - 新增 `kernel/tests/test_w12_harness_registry_and_bridge.py`、`harness/tests/test_w12_runtime_and_ecosystem.py`，同步 `test_v3_database_baseline.py`、`25-feature-locks.md`、`28-ai-agency-progress-and-template-discussion.md` 与本文档；
  - 运行全量 13 档 `scripts/verify-all.ps1`（真 PG + Redis 7）至 **`PASS=13 FAIL=0 SKIP=0`, exit `0`**；
  - 重建本机 Docker 全栈容器验证健康（**保留用户本机现有测试数据**），完成本地 commit。

---

## 2. 执行回执（随波次实测实时回填）

| 波次 / 项目 | 状态 | 实测证据 | 备注 |
| --- | --- | --- | --- |
| Wave A · W11（空间 Fork / 外部事件订阅 / 离职交接 / 部门小组） | 已完成 | Kernel ruff 0 errors；真 PG `test_v3_database_baseline` + `test_biz_boundary` + `test_w11_p3_governance` `15 passed`；`web-console` `tsc` + `256 passed` | 本地 commit `d0864e2` |
| Wave B · W12（8 服务迁入 Harness + 边界锁 + P4 生态） | 已完成 | Kernel `test_biz_boundary` `8 passed` + `test_w12_harness_registry_and_bridge` `2 passed`；Harness `test_w12_runtime_and_ecosystem` `2 passed`；`web-console` `Round2Governance` `4 passed` | 本地 commit 已落盘 |
| 全量 13 档 `scripts/verify-all.ps1` | 已完成 | **`PASS=13 FAIL=0 SKIP=0`, exit `0`**（Kernel `294 passed` / Harness `59 passed` / 业务服务 `10 passed` / `web-console` `257 passed` / 单 Router 校验通过） | 真 PG `cplead1218-db-1:15433` + Redis 7 `16380/15` |
| 本机 Docker 全栈重建与健康校验 | 已完成 | `api=200`、`harness=200`、`web=200`；`c-p-db-1` 迁移头 `20270110_p4_harness_reg`；已有空间 `Q2增长专项协作组`、`1` 完好保留 | `docker compose up -d --build api harness web worker` |
