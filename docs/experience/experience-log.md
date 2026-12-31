# 经验流水账

> 用途：为后续制作可复用技能积累素材。每次需求 / 开发 / 返工结束后，按下面模板在文末追加一条。

## 条目模板

```markdown
## YYYY-MM-DD · <经验标题>

- 来源：<需求 / 开发 / 返工 / 踩坑>
- 场景：<在什么情况下遇到>
- 做法：<具体怎么做的>
- 可复用原则：<换到其他项目也成立的一句话做法>
- 边界 / 反例：<什么情况下不适用，或做错会怎样>
- 候选技能素材：触发词 / 步骤 / 检查清单
```

---

## 2026-12-31 · 开发前先问清、出计划、等确认

- 来源：需求讨论 / 文档治理
- 场景：AI 拿到模糊需求就直接写代码，容易做偏、返工，甚至破坏已有约定。
- 做法：先向用户问清目标、边界、验收标准；再写书面计划（改哪些文件、分几步、怎么验证、风险）；用户明确确认后才动手；讨论阶段只分析、画图、提方案。
- 可复用原则：把“问清 → 计划 → 确认 → 开发”设为任何开发任务的默认前置闸门。
- 边界 / 反例：用户明确说“直接做”时可跳过等待；但不能跳过读现有代码和规则。
- 候选技能素材：触发词「先讨论 / 先分析 / 帮我做」；检查清单：目标、边界、验收标准、计划、确认记录。

## 2026-12-31 · 白皮书与开发文档分家，白皮书不擅改

- 来源：文档治理 / 项目规则
- 场景：项目文档越攒越多、多个 md 各说各话，AI 容易把细节塞进最高依据文档或擅自改动方向。
- 做法：最高层白皮书只放项目大方向（定位、领域模型、架构、红线、路线、术语）；需求功能、契约、实现细节、交接放独立的开发文档目录；白皮书修改必须用户明确确认，AI 只能提修改提案；过期文档和无用图片直接删除，历史查 git。
- 可复用原则：文档按“稳定性”分层——越靠近方向越难改，越靠近实现越常更新；每层只维护自己那一份，别处链接不复述。
- 边界 / 反例：不能以“整理文档”为名顺手改白皮书；用户明确授权整理时也要保留原有拍板结论。
- 候选技能素材：目录约定 `docs/whitepaper/` + `docs/development/`；检查项：是否重复、是否过期、链接是否可解析、修改是否需要用户确认。

## 2026-12-31 · 三层仓库拆分：先锁边界测试，再搬目录与拆服务

- 来源：开发 / 架构迁移
- 场景：单仓库过渡期同时住着底座、Harness 与同进程业务插件，需要改成 kernel / harness / web-console / business-services 四个独立可部署体。
- 做法：先把边界测试改为读新目录（禁止 kernel 出现行业词 / import 业务或 Harness、前端禁止 @biz 与业务页），再物理搬迁与改路径；Kernel 用只读 `module.yaml` 注册表取代同进程 import；业务服务用本地 `kernel_client` HTTP 调内部受权桥（`X-Service-Token` + 用户 Bearer），独立 DB / Alembic；Harness 用 httpx 调 Kernel 拿身份、检索与模型配置；旧 Kernel Harness 路由保留为过渡兼容，不谎称已迁完。
- 可复用原则：拆分层服务时先确定「唯一真相源」和跨层协议，再删同进程耦合；独立服务之间用 HTTP 客户端 + 独立数据库/迁移表；最终报告必须列清已完成与未完成项。
- 边界 / 反例：不要为了目录看起来干净直接删旧路由/旧服务，否则 worker、旧测试和旧前端先崩；先迁调用方、再删被调方。数据库行登记（POST 注册）不要误认为 loader 已运行时生效。
- 候选技能素材：检查清单：新旧目录引用 grep、边界测试重写、compose config、独立副本删除验证、未完成项回填交接文档。

## 2026-12-31 · Windows ACL 空目录导致构建报 EPERM 的处理

- 来源：踩坑
- 场景：清理迁移后的旧空目录时 PowerShell `Remove-Item` / `rd` 报 Access denied，Next `next build` 扫描到不可读目录报 `EPERM: scandir`。
- 做法：先查 `icacls` 与 `whoami /priv`；若项目根有 `Everyone:(DENY)(DC)` 可移除并重置子树权限（`icacls <root> /reset /T /C`）；仍因低完整性/无特权无法删除的空目录不要反复重试，记录路径并在副本中验证构建，或在交接文档注明需管理员处理。
- 可复用原则：区分「代码/配置失败」与「文件系统权限失败」，后者用 ACL 证据与独立副本验证如实汇报，不把环境问题写成产品失败。
- 边界 / 反例：不要用 `git reset --hard` 或删除整个仓库来绕过权限；重置 ACL 只对项目目录进行，并保留文件内容。
- 候选技能素材：排查顺序：`icacls` → 根 DENY 检查 → `/reset /T` → 副本构建 → 记录需管理员清理项。

## 2026-12-31 · 编辑器（Trae CN）句柄阻塞目录删除：用 handle64 定位并关闭

- 来源：踩坑 / Windows 环境
- 场景：旧目录与 ACL 空壳 `icacls` 显示 Amireux/Administrators/SYSTEM 均有 Full，但 `Remove-Item` / `rd` / 提权仍 Access denied 或“目录不是空的”。
- 做法：下载 Sysinternals `handle64.exe`，管理员运行 `handle64 -a <路径片段>` 查持有者（本次是 Trae CN pid 42444 持有 272 个 File 句柄）；用 `handle64 -c <hex句柄> -p <pid> -y` 逐个关闭后，立即 `Remove-Item` 即成功。句柄多时不要逐条交互确认，脚本内批量解析 `pid: N type: File HEX:` 后关闭；完成务必删除 handle64.exe 与临时脚本。
- 可复用原则：ACL 正常但仍删不掉，优先查“谁在占用”而不是反复改权限；先关闭句柄再删目录。
- 边界 / 反例：不要杀用户编辑器进程；只关特定目录句柄，避免影响用户会话。关闭句柄时每关一个目录 Trae 可能重新索引新文件；已删旧目录不会再出现，但新生成缓存（如 `dist`）可能立刻被索引器锁住。

## 2026-12-31 · 回归脚本中 Python 与 Node 构建要分开 TEMP / 构建输出目录

- 来源：踩坑 / 测试脚本
- 场景：Windows 默认 TEMP 权限异常，pytest 把随机 `blat` 临时文件写进仓库根；把 TEMP 统一改到仓库 `.tmp` 后，同一脚本里 `next build` 长时间卡住；Vite 连续构建又因编辑器锁旧 `dist/assets` 报 `EPERM: mkdir`。
- 做法：只在 Python/pytest 调用期间把 `TEMP/TMP` 指向仓库内隔离目录，运行 Node/Next 构建前恢复系统原 `TEMP/TMP`；业务 Vite 构建支持 `VITE_OUT_DIR`，本地回归脚本每次输出到独立 `.tmp/verify/biz-web-dist-<guid>`，避开旧 `dist` 锁；`npm install` 只在 `node_modules` 不存在时执行。
- 可复用原则：一个回归脚本里多运行时共用环境变量时，按阶段保存/恢复；构建产物目录要允许隔离输出，不把环境锁当成产品失败。
- 边界 / 反例：不要为了绕过锁直接 `rm -rf` 整个工作区；容器/CI 构建仍默认输出 `dist/`，仅本地脚本覆盖输出目录。

## 2026-12-31 · 业务前端脱离旧 Web 壳：Vite + 本地类型与 fetch 客户端

- 来源：开发 / 前端拆分
- 场景：`business-services/<id>/web/` 原依赖 `web-console` 的 `@/lib/api`、`@/biz/types`、`react-proxy`，删掉旧业务壳后无法独立编译。
- 做法：新增本地 `types.ts`（`BizPageProps`）、`package.json`、`tsconfig.json`、`vite.config.ts`、`index.html`、`main.tsx`、`app.css`；`api.ts` 的通用 `request<T>` 保留，上传资产改为直接 `fetch('/api/v1/drawers/<id>/assets')`；`react-proxy` 改为直接 `import "react"`；开发环境用 Vite `server.proxy` 区分 `/api/v1/biz` → 业务服务、`/api/v1` → Kernel。
- 可复用原则：业务前端独立化先清掉宿主别名，再补自己的构建入口与代理规则；生产由前置网关按同路径转发，不要求业务前端直连不同端口。
- 边界 / 反例：不要复制整套 web-console 依赖；页面只用本地组件与最小 API 客户端即可独立构建。

## 2026-12-31 · 旧 Docker 容器与镜像清理：先预演白名单，再执行，默认保留命名卷

- 来源：运维 / 清理
- 场景：本机 Docker 混有本项目旧 `c-p` 栈、已退出的旧预览容器、大量历史候选镜像、其他正在运行的项目栈，以及 11GB+ 构建缓存。
- 做法：写 `scripts/cleanup-legacy-docker.ps1`：默认 dry-run，逐项列出 `would-remove`；只按精确名称/前缀处理白名单容器与镜像（`c-p-*`、`program-v2-*`、`massage-v2-*`、`flexiv_massage:candidate-*`），绝不 `docker system prune -a`；`-PruneDangling/-PruneBuildCache` 单独开关；命名卷默认保留，需显式 `-PurgeProjectVolumes` 才删；`-Json` 输出汇总与失败项，失败返回非零。执行前后用 `docker system df` 对比。
- 可复用原则：清理共享 Docker 主机时，先枚举并分类「本项目旧资源 / 其他项目运行中 / 数据卷」；清理脚本的默认模式必须是只读预演，破坏性动作显式开启；QA 测试库若仍被测试依赖要保留。
- 边界 / 反例：不要用宽泛 prune 或按镜像大小判断归属；`volume rm` 可能永久丢数据库；不要把密钥写进清理脚本或日志。

## 2026-12-31 · 模型测试：Key 有效不等于指定模型可用

- 来源：踩坑 / 模型联调
- 场景：用户提供 OpenAI 兼容端点、Key 与模型 ID；直接调 `/chat/completions` 返回 404。
- 做法：先用 GET `/models` 验证 Key 与端点并对比请求的模型 ID 是否在可用列表；若不在，脚本返回独立退出码 3 并输出可用列表摘要（只给模型名、不回显 Key），再用同一 Key 的可用模型验证 `/chat/completions` 与业务调用链，区分「端点/Key 问题」与「模型未开通」。Harness 的模型调用抽成 `chat_completions_url()` / `_request_completion()` 支持环境变量兜底，错误只记录类型与 HTTP 状态码。
- 可复用原则：模型配置诊断按 `/models` → 模型存在性 → `/chat/completions` → 业务实际调用分层验证；任何一层失败不要静默换成别的模型上线。
- 边界 / 反例：不要把测试密钥写进仓库、脚本默认值或聊天回复；不要因为某个模型不可用就删掉用户指定的模型 ID 配置。

## 2026-12-31 · 本机 pytest 收尾挂起：先试 `-p no:cacheprovider`

- 来源：踩坑 / Windows
- 场景：Harness 下 pytest 已打印 `100%` 与通过结果后进程不退出；同一环境下纯探测测试也复现，换 `-o asyncio_mode=strict` / `-c NUL` 均无效，加 `-p no:cacheprovider` 后立即退出并输出汇总。
- 做法：回归脚本对 Harness 测试加 `-p no:cacheprovider`，单测命令同步；测试仍真实运行，仅关闭 `.pytest_cache` 写盘。
- 可复用原则：先区分测试未跑完与收尾/缓存阶段挂起（看输出是否已到 `[100%]`），再用禁用单个插件做二分。
- 边界 / 反例：不要把 `no:cacheprovider` 当成修复业务代码的理由；若换环境仍挂起需查文件句柄/杀毒扫描。

## 2026-12-31 · `Remove-Item` 报“目录不是空的”时先试 .NET `Directory.Delete`
- 来源：踩坑 / Windows 文件清理
- 场景：`desktop/src-tauri/target/` 经 Trae CN 索引后残留 531 个空目录（`Files=0`），`Remove-Item -Recurse -Force` 报“目录不是空的”；未关闭 Trae CN。
- 做法：先对最深层目录逐个 `Remove-Item`，对仍报错的空壳改用 `[System.IO.Directory]::Delete($path, $true)`，再自底向上删除父目录，最终整个 `target/` 清理完毕且无需关闭编辑器或管理员权限。
- 可复用原则：Windows 删除目录优先用 `Remove-Item`；遇到“目录不是空的”但目录确为空时，先换 .NET API 自底向上删，再考虑句柄工具或关闭进程。
