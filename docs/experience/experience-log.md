# 经验库（已按主题压缩精炼）

> 只留跨项目可复用的「遇到 X → 做 Y → 查 Z」干货，按主题合并维护；单文件控制在 ~200 行内，已升进测试/Lint/Skill 的不再重复写长文。

---

## 一、架构拆分与重构纪律

### 1. 三层服务拆解与“拔插头再拆房”
- **场景**：单仓多服务拆分或淘汰过渡期旧服务。
- **做法**：先锁跨层边界测试（禁静态 import / 禁行业词 / 删掉邻层仍能测绿）→ 新建独立服务与 HTTP 内部桥（统一单一服务凭证 `X-Service-Token` + 常量时间比对，请求级鉴权不加 TTL 缓存以保即时撤权）→ **先把所有调用方与测试切到新接口，确认 0 引用后再删旧服务并补边界防回流断言**。
- **反例**：不要只为目录干净直接删旧文件；数据库行登记不等于运行时已加载。

### 2. 安全门禁收口与不可变凭证分类
- **场景**：多套登录轨、多套内部密钥、靠函数名白名单防提权导致安全洞。
- **做法**：凭证类型（如 `user_agent` vs `mount_runtime`）落成 DB 不可变枚举列，路由默认 Fail-Closed 拒绝机器凭证；全链路收口为单一服务凭证且从 CORS 放行头移除；删旧轨时同步清模型、迁移、前端回调与散落 token 读取。
- **反例**：绝不在绑定接口静默改写凭证类型；绝不靠 `endpoint.__name__` 白名单做鉴权。

### 3. 隐私出口闸门与隔离沙盒“通公网、禁内网”
- **场景**：多通道/外部 Agent 接入可能绕过隐私分级，或沙盒打穿内网元数据/DB。
- **做法**：隐私模式由数据底座在返回正文前查库权威判定（SQL 层直接过滤，不信上游自报）；沙盒保留 `bwrap --unshare-net` + 专属 Unix Socket 经公网专用代理（DNS 单次解析校验全 IP `is_global`、直连校验后 IP 防 DNS Rebinding + cgroup 私网黑名单）；大产物走短时 HMAC 签名下载，不塞 Redis/stdout。
- **反例**：绝不开 `--privileged` 或关 AppArmor；AppArmor 宿主内避开读 `/etc/mime.types`（用 `MimeTypes(filenames=())`）；模型口头声称抓取成功不算通过，必须验真实返回与内网攻击对照。

### 4. 配置单源化、功能台账防丢失与胖文件拆分
- **场景**：多轮迭代后限额数字散落多处打架、组件漏挂载、改 A 误伤 B、全量回归太慢。
- **做法**：非敏感业务上限统一收口 `config/platform-defaults.json`（单测禁密钥）+ 后台热覆写；生产启动强拦截弱口令；文件上传分块流式防 OOM；全站核心功能写入 `config/feature-catalog.json` 并由 5 秒测试核验路由/挂载/测试锁；单文件破 800 行按职责拆小；日常走 0/1/2 档精准快检，合主干/发版/大重构才跑全量。
- **反例**：新增根目录配置务必同步检查各服务 `.dockerignore` 白名单；清死代码前先区分“真死代码”与“漏挂成品”。

---

## 二、测试、模型联调与 Windows 环境排坑

### 5. 模型 API 联调四步分层诊断
- **场景**：OpenAI 兼容端点 Key 有效但指定模型 404。
- **做法**：按 `GET /models` → 核对目标模型 ID 存在性 → `/chat/completions` → 真实业务链分层验证；仅记录错误类型与 HTTP 状态码，绝不把真实密钥写进代码/日志/回复，也绝不静默替换用户指定的模型 ID。

### 6. Windows 文件锁、ACL 与多运行时 TEMP 冲突
- **场景**：Windows 下目录删不掉（`EPERM` / “目录不是空的”）、pytest 挂起、Next/Vite 构建卡死或 Cargo 测试拒写 `%TEMP%`。
- **做法**：
  1. 删目录依次尝试：`Remove-Item` → `.NET [System.IO.Directory]::Delete($p, $true)` 自底向上 → `icacls` 查 `DENY` → 查进程句柄（不杀编辑器）；
  2. 回归脚本里 **Python/pytest 隔离用仓库 `.tmp` + `-p no:cacheprovider`**（解收尾挂起），跑 **Node/Next 构建前必须恢复系统原 `TEMP/TMP`**，Vite 每次用独立 `VITE_OUT_DIR` 避锁；
  3. Rust/Cargo 单测临时目录落 `target/test-tmp/`（同权且 gitignored），避开 `%TEMP%` ACL 坑；
  4. `next build` 卡在 banner 时先停本机旧 `next start`/`server.js` 并清 `.next`；
  5. Alembic 迁移 revision ID 严控 ≤ 32 字符（`varchar(32)`）并同步更新基线 head 断言。

### 7. Docker 共享主机安全清理
- **场景**：本机混跑多个项目容器，怕误删他项目或数据库卷。
- **做法**：清理脚本默认只读 `dry-run` 列出白名单前缀，绝不跑 `docker system prune -a`；命名数据卷默认保留，仅显式参数才删。

---

## 三、前端架构、UI 统一与无头浏览器实证验收

### 8. 极简设计系统、焦点环与弹层防透明/防抖动
- **场景**：换肤后出现“框中框”焦点、弹层背景透明穿帮、切 tab 弹窗忽大忽小、界面像说明书。
- **做法**：
  1. 共享弹层/输入框的可读性底色与边框写死在底座类（`.ui-modal-panel`），不靠调用方各自传 `bg-white`；
  2. 未分层裸元素 CSS 必须收进 `@layer base`，组合输入框加清零类避免双焦环；
  3. 切 tab 防高度抖动用“固定外壳 + 仅渲染当前面板 + 内容区 `flex-1 overflow-y-auto`”，不靠 `hidden` 常驻 DOM；
  4. `fixed` 浮层绝不放进带 `transform` 动画的祖先（会建包含块），统一 `createPortal(..., document.body)` 且加 `mounted` 防 SSR 错位；
  5. 文案做减法（说明收进 `InfoTip` 按需浮层、每屏单一主 CTA、抽象符号替卡通图标、单行 `truncate + title` 防折行）。

### 9. 交互画布（React Flow）与多断点 CDP 真浏览器验收
- **场景**：受控节点拖拽打断、悬浮 HUD 遮节点、窄屏溢出、无头浏览器假通过。
- **做法**：
  1. 受控画布用 `useMemo` 派生节点 + 依赖变才同步，`onNodeDragStop` 才落本地坐标；给 `fitView` 传对象 `padding` 为底部浮层让位；
  2. 无头 Edge CDP 验收多视口（1440/1280/1024/390）：量真实几何（`rect.right <= innerWidth`、`scrollWidth <= clientWidth`、`.ui-modal-panel` 外框高），切换多页签前必调 `Page.bringToFront` 防 Chromium 暂停帧导致节点假隐藏；
  3. 只读线上账号验写流程可用 `Fetch.enable` 拦截写请求验报文，并明确标注“仅前端契约已验，未写线上库”；standalone 本地预览必拷贝 `.next/static` 与 `public`。

### 10. 跨语言重构与文档生命周期
- **场景**：顶层目录重命名漏打包配置、一次性计划文档越堆越乱。
- **做法**：目录改名全仓搜 `tauri.conf.json`/Dockerfile/脚本/README；文档严格分三类——常驻规范稳定、活台账持续更新、一次性计划/日志验收即删（先查引用再删并扫断链）。
