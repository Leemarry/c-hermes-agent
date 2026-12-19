# 19. 架构 / 产品 / 安全审计修复与性能说明（2026-12-20）

> 基线：`v2-release` `d93eeee`；本轮修复 20 项审计发现 + 6 项遗漏问题，并补齐只读工位、Wiki 反向链接与签名短链体验。
> 新增迁移：`backend/alembic/versions/0012_enterprise_audit_fixes.py`。

## 1. 架构与安全修复对照

| # | 问题 | 修复要点 | 主要文件 |
| :--- | :--- | :--- | :--- |
| 1 | 检索 `wiki_clause` 未赋值导致 500 | 先构造 ACL 子句再分支；ACL 解析改为常数次批量查询，移除逐命中 `resolve_asset_access` N+1 | `services/search_service.py` |
| 2 | 删除草稿缺少 ACL / 委托 / 穿透票据校验 | 统一走 `resolve_drawer_access` + `resolve_asset_access`，要求管理员/上传人合法条件，补 `file:delete` 委托与双署名审计 | `api/routes/assets.py` |
| 3 | 个人抽屉可被改为 `org_open + auto_join` 全员可见 | `resolve_drawer_access` / `list_drawers` 禁止个人抽屉 auto_join；PATCH 抽屉仅允许 Web 会话且禁止修改个人抽屉可见性/加入/审批/发布策略 | `services/permission_service.py`、`api/routes/drawers.py` |
| 4 | 审批并发竞态、两级审批越级、拒绝/撤回遗留授权 | 申请行与抽屉行 `FOR UPDATE` 加锁；状态机仅允许 `pending/stage1_approved`；终审仅总监管/抽屉主；409 提示刷新 | `api/routes/drawers.py` |
| 5 | 管理员可自授 owner / 子分类 `allow+owner` 提权 | 校验主体类型、禁止自授权、owner 仅创建者/总监管可授、override 键白名单、目标能力必须为操作者能力子集；子分类 deny 禁带 role | `api/routes/drawers.py` |
| 6 | Agent 委托绕过、SSE 零范围订阅、URL 查询串长期 Token | 补齐 wiki 编辑/回滚/编译、资产元数据/预览/缩略图/血缘/分享、通知 SSE 的委托校验；SSE 默认拒绝未开启 `forward_to_agent`；移除 `get_current_principal` 的 `?token=` 兜底，改短时 HMAC 签名 URL | `api/deps.py`、`api/routes/{wiki,assets,notifications}.py`、`services/signed_link_service.py` |
| 7 | 接力复用/误删手工 `AssetShare` | `AssetShare` 增加 `relay_id`，接力每次独立分享（temp_share/public_promote 仅预览，dept_handoff 可下载）；撤回只删归属该 relay 的分享 | `models/asset.py`、`services/relay_service.py`、迁移 0012 |
| 8 | 版本升级/删除/转发并发超卖、唯一键 500 | 资产行锁串行化；目标抽屉与目标资产加锁；配额池行锁；删除归还配额 | `api/routes/assets.py`、`services/relay_service.py` |
| 9 | 旧版本/已删除任务回写污染分块、元数据、Wiki | 抽取后在写库前重新锁定资产并校验 `is_deleted/current_version_id`，过期任务返回 `stale_skipped`；分块唯一索引防重复 | `services/pipeline_service.py`、迁移 0012 |
| 10 | Wiki 页面/修订并发覆盖与过期候选回滚新内容 | 页面行锁 + 修订号唯一约束；候选记录 `base_revision_id`，审批时发现页面已前进则 409；修订号冲突安全重读 | `services/wiki_service.py`、`services/governance_service.py`、迁移 0012 |
| 11 | 事件 Redis/SSE/队列副作用先于事务提交、吞异常 | 副作用延迟到 Session `after_commit` 执行，回滚自动清理；失败记录日志（HTTP 通知仍由持久化队列重试） | `services/event_service.py` |
| 12 | Worker `BLPOP` 丢任务、长 LLM 阻塞定时巡检 | 每队列独立消费协程 + `BLMOVE` 处理中列表，成功确认；异常退避重试 3 次后进 dead-letter；启动回收 processing；调度器独立协程 | `worker.py` |
| 13 | 洞察每日预算并发超发、冷却键失败不清理 | 预算判定前对租户行加事务锁原子串行；冷却键 `SET NX` 预占，模型异常时删除，支持 FakeRedis 回退 | `services/insight_service.py` |
| 14 | 通知投递无幂等、权限/端点回收后仍投递 | 投递行 `FOR UPDATE` + `delivered` 幂等跳过；投递前复核接收人状态、抽屉/资产 ACL；禁用端点或失权标记 skipped | `services/event_service.py` |
| 15 | SSRF：仅字面量 IP、可跟随环境代理、SMTP 任意端口 | 新增 `net_guard` 做 DNS 解析与私网/回环/链路本地拦截；请求 URL 固定到解析出的公网 IP 并保留 SNI/Host，禁用代理与重定向；SMTP 仅允许 25/465/587 并解析校验主机 | `core/net_guard.py`、`services/event_service.py`、`api/routes/notifications.py` |
| 16 | 单文件分享列表绕过资产权限、血缘泄露隐私 | `shared-with-me` 逐资产校验 `resolve_asset_access` 并去重；血缘按目标抽屉可见性脱敏来源文件名/哈希/通道/操作人；保留最源头上传人契约 | `api/routes/assets.py` |
| 17 | 接力状态回退、转发后重复收费、源未发布可采纳 | 采纳/反馈仅允许 `sent/changes_requested`；转发前校验源已发布且未删除，已有 `forwarded_asset_id` 直接 409；目标抽屉加锁 | `services/relay_service.py` |
| 18 | `public_promote` 无分享导致卡片预览/转发 403 | 三种接力模式统一创建专属短期分享（按模式区分下载能力） | `services/relay_service.py` |
| 19 | 推送缓冲 LRANGE+DELETE 丢消息、多 Worker 重复 | Lua 原子弹出缓冲并清理目标/冷却判断；投递异常或失败回滚缓冲并短暂退避；失败仍保留重试 | `services/push_throttle_service.py` |
| 20 | 定时简报 Redis 抢占异常 fail-open、失败不释放槽位 | 抢占异常 fail-closed 跳过该用户；零可访问范围/异常释放槽位；单用户 savepoint 隔离，一人失败不影响其余用户 | `services/digest_service.py` |

### 6 项遗漏问题

- 推送去重指纹纳入 `asset_id`，急件在去重/静默/合并前直接放行。
- `org_public` 配额池创建加部分唯一索引 + savepoint 冲突重读，防并发双建池。
- 协同子配额缩容不再 `max(0, ...)` 掩盖账本漂移，检测到负值直接 500 中止并提示核对。
- 非助手主人查看洞察规则改为只读视图（隐藏新建/启停/试跑/删除入口）。
- 技能模板中的 `cooldown_minutes/daily_max_runs` 使用安全整数解析，脏数据回退默认值。
- 移除 `main.py` 重复挂载的 `mcp.router`。

## 2. 产品与体验调整

- **短时签名媒体链接**：文件预览/缩略图/下载改为随列表返回的短时签名地址（预览 1h、下载 15m），前端不再把长期 JWT 拼进图片/iframe URL；签名下载强制 `attachment` 并写审计。
- **Wiki 反向链接**：知识页详情返回同抽屉内引用 `[[slug]]` 的其他知识页（受 ACL 约束），页面可直接点击跳转；同时批量查询来源上传人，消除逐条来源 N+1。
- **Wiki 列表性能**：列表页由每页 2 次权限/待审查询改为 1 次 ACL 子句查询 + 1 次聚合待审数。
- **文案真实性**：移除“站内对话待接入”误导提示，改为引导到已存在的站内对话入口。
- **竞品对标**：维持 `docs/18-competitor-gap-assessment.md` 结论；本轮先落地低风险的 Wiki 反链与引用体验，评论/@ 与解析适配器仍按原 Batch 计划推进，未做 #6 预审自动放行。

## 3. 性能说明（诚实口径）

- 检索热路径原先每个命中重复执行抽屉/分类/分享权限查询（约 6–10 次 SQL/命中），本轮合并为固定次数批量查询（抽屉、分类、授权、子分类覆盖、穿透票据）并批量水合版本/来源/上传人；命中 50 条时 SQL 往返从数百次降到约 10 次量级，规模越大收益越接近数十至百倍。
- Wiki 列表/详情移除逐页/逐引用 N+1；通知与 SSE 外部副作用移出请求提交路径。
- “性能提高 100 倍”仅在上述批量化的高命中检索场景可成立为数量级收益，不能泛化为所有接口的实测结论；需在生产同数据量下用真实基准压测确认。

## 4. 已执行验证

- 后端 `compileall` 全量通过；`import app.main` 通过（`SKIP_STARTUP_BOOTSTRAP=1`）。
- 纯单元测试：32 项全部通过（`test_audit_fixes_unit.py` 6 项 + 洞察/简报纯逻辑 3 项 + 推送节流/合并/静默 8 项 + 技能库脱敏/巡检降级 4 项 + Steward 契约 1 项 + Hermes 插件桥接 10 项）。
- 前端 `npx tsc --noEmit` 通过；`node --test src/components/__tests__/*.test.mjs` 69 项通过（含新增 3 项审计修复契约测试）。
- Ruff 关键错误检查：修改文件无未定义名称；已清理 `ag_grant` 未使用问题。

## 5. 未执行与残留风险

- 本机无运行中的 Docker/PostgreSQL，**未在本地执行依赖数据库的 pytest 集成套件**；迁移 `0012` 已在测试服克隆临时库（从当前 0011 真实数据复制）实测 `upgrade head` 成功并生成 5 个目标唯一索引，临时库已清理；整机业务集成回归仍留待测试服重建后验证。
- 历史重复数据的迁移清理（Wiki 修订去重、分块去重、重复 org_public 池归档）在极端脏数据下可能留下被抽屉引用的重复池导致唯一索引创建失败，需在部署前备份并在失败时人工核对。
- 后台副作用在 `after_commit` 以协程派发；若进程在事务提交后、协程执行前崩溃，已提交的站内 EventDelivery 仍在库中，但 Redis SSE/外部队列推送不会自动恢复，后续可演进为持久化 Outbox Worker。
- 未进行明天的手工端到端验收（审批并发、接力、洞察、技能库、飞书卡片）。
