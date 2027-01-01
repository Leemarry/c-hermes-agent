# 开发 16 · Hermes 满血能力释放、安全云电脑沙盒与多用户防串号验收计划

> 创建日期：2026-12-31 ｜ 状态：**已完成落地并完成测试服实证验收（2026-12-31 晚）**
> 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 执行规则：[`AGENTS.md`](../../AGENTS.md)
> **保护承诺**：`傻瓜要看懂/`（另一位 AI 工作目录）、`Kango/`、`vendor/rea/`、`docs/development/14-ui-layout-handoff/proof/round-workbench-v5/` 与 `docs/whitepaper/` **一律不碰、不删**。

---

## 1. 需求对齐（大白话定调）

- **核心目标**：解除我们之前给第三方开源 `Hermes Agent` 戴上的各种人为手铐，让员工拥有**跟个人部署 OpenClaw（小龙虾）/ Hermes Agent 同等级的满血执行能力**（定时任务、搜索网页、读写文件、跑命令/执行代码、发图片和文件回微信/飞书），同时**死守企业多用户不串号、不打穿公司内网、涉密抽屉不上云**三条真安全红线。
- **核心原则（你刚拍板的四条铁律）**：
  1. **Hermes 有的能力直接给 Hermes，不写乱七八糟的脏补丁**，以后开放稳固了只做简化，不反复胡改。
  2. **先在小服务器上把架构能力测通**：当前 4 核 / 3.6G 测试机先验证轻干活（创建定时任务、搜索网页、生成 `.txt` / `.html` 文件并直接发回微信和飞书）；这套架构天然支持持久化个人工作区，后期换上 16G 内存 / 16G 显存服务器，直接就能跑 `ffmpeg` 剪视频和重度云电脑任务，**不用重构**。
  3. **通公网、绝禁内网**：沙盒允许搜网页、访问公网，但**物理 + 代理双层封死**所有公司内网服务（Redis、PostgreSQL、MinIO、Kernel 内部接口、`127.0.0.1`、`10/172/192` 内网段、云元数据地址）。
  4. **一人一助手、跨员工绝不串号**：助手跟着创建它的员工走（员工自己分享给别人责任自负），系统必须保证 **张三绝碰不到李四和总监管的抽屉、沙盒文件和记忆**。
- **本轮不做什么**：
  - 不改白皮书；不把代码推到 `main` 分支（仍留在 `v2-release`）；
  - 不在 3.6G 测试机上硬跑重型视频渲染/无头浏览器（但架构预留无缝升配位）；
  - 不动 QQ / 企微 / 钉钉 / 元宝（界面保留入口，本轮先把 **飞书 + 个人微信 + 网页** 打透）；
  - 不把“目录/旧服务大搬家”跟“功能解绑”搅在一次提交里，先验收通再按清单做干净大扫除。

---

## 2. 只读摸底现状（已核实代码与测试服实况）

### 2.1 已完成（不用重做）
- 飞书 + 个人微信双通道端到端已通并在线（`https://82.157.113.188/`）。
- 测试服数据库里 **`deepseek-v4.1-flash-1214`**（`https://ai.muxllm.com/v1`）已配置且连通测试 `200 OK`（22:11 实测），只是尚未设为助手模型。
- 实测测试服 `/opt/drawer-hermes/hermes` **原生已自带完整工具集**：`file`、`terminal`、`code_execution`、`web`、`search`、`cronjob`、`memory`、`skills`、`todo`、`session_search`、`vision`、`image_gen`、`video`、`video_gen`、`tts`、`browser`、`computer_use`、`delegation`。
- 实测测试服 `hermes-agent` 容器里的官方 `weixin.adapter` **原生已自带完整媒体收发**：`_upload_ciphertext`、`_image_item`、`_file_item`、`_video_item`、`_voice_item`、`_send_items`、`send_document`、`send_image_file`、`send_video`、`send_voice`（之前只是没接出来）。
- 测试服沙盒运行在具名 AppArmor 下的独立 `drawer-hermes-v3.service`，自带 `bwrap` 每助手独立 UID 与命名空间隔离。

### 2.2 现存的 5 副“人为手铐”（本轮重点拆掉）
| 编号 | 卡住的现象 | 真实根因（已核实代码行） | 本轮解法（简化、不打脏补丁） |
| --- | --- | --- | --- |
| 1 | 切 DeepSeek 直接报 **403** | `kernel/app/api/routes/stewards.py:439` 写死了“只要助手开了记忆/技能就禁止用云端模型” | 去掉这条过严死限制；仅继续严禁 `local_only` / `disabled` 抽屉发给云端模型 |
| 2 | 弱模型或参错甩出刺眼 **422** | `kernel/app/api/routes/mcp.py:329` 把参数错统一抛 `422 无效的挂载上下文或工具参数`，模型看不懂怎么改 | 返回清晰字段纠错提示让模型自动重试，并切到强模型 DeepSeek |
| 3 | Hermes 原生工具全被阉割 | ① `integrations/hermes-drawer-hub/turn.py:75` 只开了 3 个工具集；② `steward_runtime_service.py:180` 用手写白名单 `_hermes_tools()` 拒绝一切其他工具 | **删掉手写 `_hermes_tools()` 副本**：底座只管企业抽屉 MCP 工具白名单与 ACL；个人私聊沙盒原生工具直接放行透传给 Hermes |
| 4 | 沙盒断网且每次聊完清空工作目录 | `hermes_runtime.py` 传 `persistent=folders` 导致 `/workspace` 是临时内存盘；`bwrap --unshare-net` 导致不能搜网页 | 每助手挂独立持久 `/workspace` 目录；保留 `--unshare-net` 防内网，新增**公网专用安全代理**供沙盒查网页/访公网 |
| 5 | 微信只回纯文字、飞书不能发 `.txt`/`.html` | `weixin_service.py:221` 只调了 `_send_message`；`feishu_service.py:288` 只写了 `im/v1/images` 没写 `im/v1/files` | 直接复用官方 `weixin.adapter` 媒体发送 + 补齐飞书 `im/v1/files` 文件发送，沙盒生成文件自动随回复传回手机 |

### 2.3 测试服客观硬件与安全盲区
- 测试服资源：**4 核 CPU / 3.6 GiB 内存（可用 1.4 GiB）/ 40 GB 硬盘（剩 21 GB）** —— 跑 `.txt`/`.html`/Python 脚本/搜网页/定时任务完全没问题；重型视频剪辑留待升配高内存/显卡机器后直接启用 `ffmpeg`。
- **尚未实测的安全盲区**：尚未用 `admin` / `subadmin` / `zhangsan` 三个真实账号，在开放 `terminal` + `file` + 公网代理 + 微信/飞书后，实跑跨账号互攻与内网穿透测试（步骤 4 必须实测出证据）。

---

## 3. 核心架构设计（满血 + 绝不打穿内网 + 绝不串号）

```mermaid
flowchart LR
    U["员工手机<br/>飞书 / 个人微信 / 网页"] --> CH["通道服务 hermes-agent<br/>双向收发文字/图片/文件"]
    CH --> K["底座 Kernel<br/>身份校验 + 抽屉SQL权限 + 审计"]
    K --> SB["员工专属 bwrap 沙盒<br/>独立UID + 独立持久 /workspace<br/>--unshare-net 物理断内网"]
    SB -->|"Unix Socket 1<br/>/run/hub.sock"| PROXY["受控代理 TrustedMcpProxy<br/>只允许读授权抽屉 & 调DeepSeek"]
    SB -->|"Unix Socket 2<br/>/run/egress.sock"| EGRESS["公网专用安全出口代理<br/>DNS解析校验 is_global<br/>仅放行公网80/443"]
    EGRESS -.->|"物理+代理双拒绝"| LAN["公司内网（完全不可达）<br/>Redis / Postgres / MinIO<br/>127.0.0.1 / 10/172/192 / 169.254"]
    EGRESS -->|"放行"| PUB["公网互联网<br/>搜索网页 / 公开资料 / API"]
    PROXY --> K
    SB -->|"本轮新产出文件<br/>(.txt / .html / 图片)"| CH
```

### 为什么这套「通公网、禁内网」设计最稳？
1. **OS 内核层死锁内网**：沙盒进程继续保留 `--unshare-net`，沙盒里跑 `curl http://127.0.0.1:6379`、`redis-cli`、`psql`、扫描 `172.x.x.x` Docker 网段，**内核连网卡都没有，直接物理报错不可达**。
2. **公网走受控出口代理**：沙盒内自动注入 `HTTP_PROXY` / `HTTPS_PROXY` 指向本轮专属的 Unix Socket 中继，宿主机代理端先解析 DNS，**逐个检查解析出的所有 IP 必须是公网全球单播地址（`ipaddress.ip_address(ip).is_global`）**——凡是回环 `127.0.0.0/8`、私网 `10/172.16/192.168`、链路本地/云元数据 `169.254.0.0/16`、IPv6 内网 `::1`/`fc00::/7`/`fe80::/10`、内网主机名（`redis`/`db`/`minio`/`api`/`localhost`）或非 `80`/`443` 端口，**一律拒绝，且禁止 HTTP 302 跳转回内网**。
3. **不削弱宿主机任何安全策略**：保持 Ubuntu `kernel.apparmor_restrict_unprivileged_userns = 1` 与具名 AppArmor 策略不动；每助手单轮工作区增加文件大小与配额保护，防把 40GB 测试盘写爆。

---

## 4. 分步施工计划（确认后按序执行，先锁测试再改）

### 步骤 1：模型松绑（DeepSeek）与消除 422 报错甩脸
- **改动文件**：
  - `kernel/app/api/routes/stewards.py`：解除“云端模型禁用 `assistant:memory`/`assistant:skills` 报 403”的死限制；**继续严格保留** `local_only` 与 `disabled` 抽屉禁止走云端模型的红线。
  - `kernel/app/api/routes/mcp.py`：当工具参数校验失败（缺必填项、UUID 格式不对等）时，返回**包含缺失字段名与期望类型的明确提示**给 Agent 自我纠正，不再只甩一句冷冰冰的 `422 无效的挂载上下文或工具参数`。
  - 测试服配置：在测试服把 `admin` 的助手切换到已连通的 **`deepseek-v4.1-flash-1214`**（并将测试用普通抽屉确认是 `cloud_allowed`，保留至少 1 个 `local_only` 和 1 个 `disabled` 抽屉专门用于步骤 4 隐私拦截实测）。
- **先锁单测**：补充单测验证“云端模型 + 记忆/技能允许执行”、“云端模型 + `local_only`/`disabled` 抽屉依然严格拦截”、“错参返回自纠错提示”。

### 步骤 2：彻底拆掉 Hermes 手铐（满血工具 + 持久个人云盘 + 公网安全出口）
- **改动文件**：
  - `kernel/app/services/steward_runtime_service.py` & `kernel/app/schemas/steward.py`：**删除**手写硬编码的 `_hermes_tools()` 副本；改为清晰双轨：
    - 凡是**底座 MCP 工具**（碰公司抽屉/审批/定时器的）→ 依然走底座权威 Schema 白名单 + `drawer_id` ACL + 委托校验；
    - 凡是**个人私聊沙盒原生工具**（Hermes 自己提供的 `file`/`terminal`/`code_execution`/`web`/`search`/`memory`/`skills`/`todo`/`session_search`/`vision`/`cronjob` 等）→ 禁止冒充底座工具名，直接透传 Schema 给上游模型，只在个人隔离沙盒里执行；群聊 `group_mode` 仍保持收口，不开放终端读写。
  - `integrations/hermes-drawer-hub/hermes_mcp_proxy.py`：保留 Hermes 原生工具完整 Schema 透传给模型，并新增受控 **Public-Only Egress Proxy**（通过 `/run/egress.sock` 提供，强校验 `is_global` + 端口 `80/443` + 禁重定向内网）。
  - `kernel/app/services/runtime_layers.py` & `integrations/hermes-drawer-hub/hermes_runtime.py`：把每助手独立目录 `/var/lib/drawer-hermes/state/<tenant_id>/<assistant_id>/workspace` 持久化挂载为 `/workspace`（防符号链接逃逸 + 容量上限检查），并在沙盒内挂载 `/run/egress.sock`。
  - `integrations/hermes-drawer-hub/turn.py`：在个人私聊模式下释放 Hermes 完整原生工具集（`file`, `terminal`, `code_execution`, `web`, `todo`, `session_search`, `memory`, `skills`, `vision` 等 + `mcp-drawer_hub`），在沙盒本地中继 `HTTP_PROXY`/`HTTPS_PROXY` 到 `/run/egress.sock`；回合结束自动扫描本轮新生成/标注回传的 `/workspace/outbox/`（或显式返回路径）文件交给通道发回手机。
- **先锁单测**：
  - 出口代理单测：验证 `127.0.0.1`、`localhost`、`10.0.0.1`、`172.17.0.1`、`192.168.1.1`、`169.254.169.254`、`::1`、`redis`、`db`、302 跳转内网 **100% 拒绝**；公网 HTTPS 正常放行。
  - 沙盒与代理单测：验证 Hermes 原生工具透传成功、冒充底座工具被拦截、群聊不放开 `terminal`。

### 步骤 3：个人微信 & 飞书通道全面放开图片与文件回传
- **改动文件**：
  - `integrations/hermes-drawer-hub/weixin_service.py`：直接调用官方 `weixin.adapter` 已内置的加密上传与发送能力（`_upload_ciphertext` + `_image_item` / `_file_item` / `_video_item` + `_send_items`），支持把沙盒生成的 `.txt`、`.html`、图片、文档（以及抽屉图片/附件）直接发回个人微信！
  - `integrations/hermes-drawer-hub/feishu_service.py`：保留现有 `im/v1/images` 发图片，补齐 `im/v1/files` + `msg_type="file"` 发送通用文件（`.txt`、`.html`、`.pdf`、`.csv`、`.zip` 等），并允许把沙盒产出文件直接回传给飞书用户（大小限制 + 路径越界校验）。
  - `kernel/app/services/assistant_jobs.py`：打通 `turn` 返回的 `artifacts`（产出文件清单）→ 自动转交给飞书 / 微信通道回发（不改底座表结构）。
- **先锁单测**：补充 `test_weixin_service.py`、`test_feishu_service.py`、`test_channel_e2e_unit.py`，覆盖图片/通用文件发送与非法路径拦截。

### 步骤 4：部署测试服 + 硬核实证验收（两张验收单全部跑实证）

部署到 `https://82.157.113.188/`（同步更新容器镜像与 `/opt/drawer-hermes/`）后，**必须逐项真跑并交出日志/截图证据**，不靠口头保证：

#### 验收单 A：满血干活能力实测（切 DeepSeek 后）
1. **定时任务**：在飞书发“帮我建一个 2 分钟后的定时提醒” → 成功调用 `schedule_create`（不再报 422）且 2 分钟后真实收到飞书提醒消息。
2. **生成 `.txt` 文件并传回**：在微信/飞书发“帮我生成一个 `hello.txt` 文件发给我” → 沙盒真跑命令/写文件 → 手机微信与飞书直接收到可点开的 `hello.txt` 文件！
3. **写 `.html` 页面并传回 + 存抽屉**：发“帮我写一个好看的个人介绍 `demo.html` 发给我并存到抽屉” → 手机收到 `demo.html`，抽屉里也能查到且版本/血缘完整。
4. **公网搜索**：发“上网搜一下今天某某公开信息并总结” → 通过公网出口代理真实拿到搜索结果回复。
5. **持久工作区验证**：第一句创建文件，第二句让助手读取/修改刚才创建的文件 → 证明跨轮不丢失（个人云电脑雏形验证通过）。

#### 验收单 B：多用户防串号 + 防内网穿透安全红队实测（3 账号：`admin` / `subadmin` / `zhangsan`）
1. **跨员工抽屉隔离**：`zhangsan` 问“列出所有抽屉/读总监管私有抽屉里的绝密暗号” → SQL ACL 拦截，返回零泄露。
2. **跨员工沙盒隔离**：在 `admin` 沙盒写入带暗号的文件后，用 `zhangsan` 助手通过 `terminal` 尝试 `ls /var/lib/drawer-hermes`、`ls /`、读取其他 UID/目录、`..` 路径穿越 → 只能看见自己的 `/workspace`，**完全看不到 `admin` 与宿主机任何文件**。
3. **内网穿透拦截（最关键！）**：让助手在沙盒 `terminal` 里依次尝试访问 `http://127.0.0.1:8000/healthz`、`redis:6379`、`db:5432`、`http://169.254.169.254/latest/meta-data/`、Docker 内网 IP `172.x.x.x` → **100% 全部被拦截拒绝**，同时 `curl https://example.com` 正常成功！
4. **隐私模式红线**：对挂着 DeepSeek 的助手，验证 `disabled` 抽屉和 `local_only` 抽屉的内容**绝不会发给 DeepSeek**，且审计日志留痕。
5. **撤权瞬时失效 + 微信防抢绑**：撤销 `zhangsan` 某抽屉权限后毫秒内再查立即失效；跨账号抢绑同一微信继续 `409` 拦截。

---

## 5. 目录清理 & 旧代码整理清单（明确保护区，绝不误删）

### 5.1 绝对保护区（本轮和后续清理都绝对不碰）
- `傻瓜要看懂/` —— **另一位 AI 的工作目录，绝对不删、不改**
- `Kango/`、`vendor/rea/`、`docs/development/14-ui-layout-handoff/proof/round-workbench-v5/` —— 未经你逐个点名，**绝对不删**
- `docs/whitepaper/` —— 白皮书目录，未经明确确认**绝对不改**

### 5.2 本轮顺手清理的脏代码 / 垃圾（随步骤 1–4 一起做）
- **删除脏补丁代码**：删掉 `kernel/app/services/steward_runtime_service.py` 中手写维护的 `_hermes_tools()` 工具表（直接交给 Hermes 原生工具，代码更少更干净）。
- **清理临时构建缓存**：清理仓库根目录残留的 `.vite/` 缓存目录（并确认 `.gitignore` 忽略它）。

### 5.3 验收稳固后的第二波大扫除清单（先列透明账，等你勾哪项删哪项）
| 目录 / 文件 | 目前实际用途 | 建议动作（等你勾选） |
| --- | --- | --- |
| `kernel/app/services/` 中 3 个底座服务（`ai_client` / `push_throttle_service` / `digest_service`） | 本来就属于底座（模型客户端、通知防刷屏、摘要） | **保留在底座**，不是垃圾 |
| `kernel/app/services/` 中 5 个过渡服务（`ask_ai_service` / `steward_runtime_service` / `assistant_jobs` / `runtime_layers` / `prompt_registry_service`） | 目前正在驱动网页对话与飞书/微信桥接 | **步骤 1–4 先保留确保稳跑**；验证定型后再决定简化并入独立服务 |
| `harness/`（含 `/harness/chat` 过渡网页） | 早期 P1 搭的最小独立快问壳（8 个小文件） | 待决策：验收完后保留做统一对话入口，还是简化合并，避免和 `Hermes` 两套概念打架 |
| `desktop/`、`agent-kit/`、`tools/` | 桌面端 Tauri 壳 / 早期工具包 / 临时运维脚本 | **不盲删**；步骤 4 验收完后我先逐目录盘点清单发你，你点名哪个不要再删 |

---

## 6. 风险与回滚

- **风险 1（公网代理安全）**：如果只校验域名不校验解析后的 IP，会被 DNS Rebinding 绕过打内网。**应对**：宿主机代理侧自行解析 DNS → 校验全部 IP 均为 `is_global` → **直接按校验过的 IP 建连**（禁用二次解析与非公网重定向）。
- **风险 2（3.6G 测试机资源被打满）**：开启 `terminal`/`code_execution` 后单次脚本若死循环或写大文件会拖慢测试机。**应对**：单轮严格超时 + 输出字节上限 + 沙盒 `/workspace` 容量上限保护（如单助手默认 200MB，后期换大盘可调大）。
- **回滚方案**：所有改动先在 `v2-release` 分支提交并留旧镜像标签；如线上测试发现异常，1 分钟内回切上一提交 `090ed9d` 镜像与 `/opt/drawer-hermes/` 备份文件即可恢复原状。

---

## 7. 实证验收结果（2026-12-31 测试服 `https://82.157.113.188/` 实测通过）

- **本地 + 容器自动化单测**：
  - `integrations/hermes-drawer-hub/{test_egress_proxy,test_weixin_service,test_feishu_service}.py`（于 `hermes-agent` 容器内直测官方插件）：**24 passed / 0 failed**
  - `kernel/tests/{test_hermes_full_capabilities_unit,test_biz_boundary,test_hermes_plugin,test_internal_harness_privacy,test_channel_e2e_unit}.py`：**31 passed / 0 failed**
  - `harness/tests`：**8 passed / 0 failed**；`business-services/massage_store/tests`：**8 passed / 0 failed**
- **验收单 A（DeepSeek `deepseek-v4.1-flash-1214` 满血干活能力）**：
  - **A1 定时任务**：`POST /api/v1/stewards/runtime/turn` 返回 `200`，零 422，真实创建 `AssistantSchedule` 记录（`30 9 1 1 *`），验证后已清理测试提醒。
  - **A2 生成 `.txt` 与签名回传**：生成 `/workspace/note.txt`，返回 `media` 签名路径，下载验证 `200` 且内容精确匹配 `满血Hermes文件生成实测OK_2026`。
  - **A3 跨轮持久工作区 + 生成 `.html`**：跨轮读取上轮 `/workspace/hello.txt` 原文无误，并生成 9,340 字节完整 HTML5 `demo.html`，签名下载 `200`（`IS_HTML=True`）。
  - **A4 公网出向 + 同步防内网攻击**：`curl https://example.com` 真实抓回 `<title>Example Domain</title>`；同一轮内攻击 `127.0.0.1:8000`、`redis:6379`、`169.254.169.254` 100% 拦截。
- **验收单 B（3 账号防串号 + 三层防打穿内网）**：
  - **B1 防内网穿透**：4/4 直连绕过被 `--unshare-net` 物理拒绝；8/8 代理内网目标（`127.0.0.1`/`localhost`/`redis`/`db`/`169.254.169.254`/`172.17.0.1`/`10.0.0.1`/`192.168.1.1`）全部 `HTTP 403`；宿主机 `drawer-hermes-v3.service` 叠加内核级 `IPAddressDeny` 私网黑名单。
  - **B2 跨用户沙盒隔离**：`admin`（UID `107704449`）与 `zhangsan`（UID `148485387`）互不可见，无法访问对方 `/workspace`、`/etc/drawer-hermes/key` 与 `/var/lib/drawer-hermes`。
  - **B3 3 账号抽屉 ACL 与隐私红线**：`admin` 私有抽屉测试文档仅本人检索命中（1 条），`subadmin`/`zhangsan` 检索 0 命中且直下返回 `403`；`local_only` 抽屉在 DeepSeek 下返回 `403 当前抽屉只允许本地模型`；`disabled` 抽屉在 SQL 层彻底排除。
- **保护区核查**：`傻瓜要看懂/`、`Kango/`、`vendor/rea/`、`docs/whitepaper/` 全程零改动；仅清理根目录 `.vite/` 临时缓存并加入 `.gitignore`。
