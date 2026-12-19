# 11. 当前公司 Hermes 部署与运维说明

> 本文记录测试服务器 `82.157.113.188` 上**当前实际运行**的公司主 Hermes 部署结构、官方 Dashboard 访问方式、上游子模块同步方式，以及未来平替为自研 `services/harness-agent/` 的路径。
> **安全约定**：本文不包含任何密码、API Key、Token 明文或 `.env` 内容。

---

## 1. 当前线上架构一览（代码提交参考 `7f0f668`）

### 1.1 Compose 主栈（`/home/ubuntu/projects/c-p`）

共 7 个核心容器：

- `c-p-api-1`：FastAPI 后端 + MCP Server（`127.0.0.1:8100 -> 8000`，健康检查 `http://127.0.0.1:8100/api/v1/healthz`）
- `c-p-web-1`：Next.js 白盒 Web 工作台（`0.0.0.0:80 -> 3000`）
- `c-p-worker-1`：异步解析、向量化、LLM Wiki 编译 Worker
- `c-p-hermes-feishu-1`：**飞书机器人桥接容器**（目前持有**唯一一把** `DRAWER_AGENT_TOKEN`，对应网页里的 `公司 Hermes 主助手`）
- `c-p-db-1`：`PostgreSQL 17 + pgvector + pg_trgm`（数据库名 `drawer_hub`）
- `c-p-redis-1`：队列、Pub/Sub、分布式锁
- `c-p-minio-1`：S3 兼容对象存储（原文件、版本快照、缩略图）

### 1.2 官方蓝绿 Hermes Dashboard（独立容器）

- 容器名：`boss-hermes-dashboard`
- 镜像：`boss-hermes:v0.19.0`（基于第三方开源 `NousResearch/hermes-agent` 构建）
- 监听：**仅绑定回环地址 `127.0.0.1:9119:9119`**，不直接暴露公网明文 HTTP 登录。
- 数据挂载：宿主机 `/home/ubuntu/boss-hermes/hermes` -> 容器 `/hermes`（以 `--user 1000:1001` 运行，`HOME=/hermes`、`HERMES_HOME=/hermes`）。
- 认证方式：内置 `plugins/dashboard_auth/basic`（`scrypt` 密码哈希 + HMAC 密钥）。
  - 环境变量文件：`/home/ubuntu/boss-hermes/dashboard.env`（权限 `600`）
  - 登录账号：`boss`
  - 登录密码存放位置：`/home/ubuntu/boss-hermes/dashboard-login.txt`（权限 `600`，**严禁提交进 Git 或贴到群里**）

### 1.3 安全打开官方 Dashboard（SSH 隧道）

```bash
ssh -L 9119:127.0.0.1:9119 ubuntu@82.157.113.188
```

保持 SSH 连接后，在本地浏览器访问 `http://127.0.0.1:9119/`，使用 `boss` + 服务器 `dashboard-login.txt` 中的密码登录。

---

## 2. 上游开源 Hermes 子模块与同步

仓库已通过 `.gitmodules` 挂载第三方开源 Hermes 的上游指针：

- 路径：`vendor/hermes-agent`
- 上游仓库：`https://github.com/NousResearch/hermes-agent.git`
- 当前记录指针：`050b618bfbc732d0c5c8ad3994a3bd121758d752`

需要拉取或同步上游源码时，运行仓库自带脚本：

- Windows PowerShell：`./scripts/update-hermes.ps1`
- Linux / macOS：`bash ./scripts/update-hermes.sh`

脚本本质执行：

```bash
git submodule update --init --remote --depth 1 vendor/hermes-agent
```

> 说明：默认仓库只保存 `160000` 子模块指针，不会把庞大的第三方源码直接塞进主仓库，保持 Git 仓库轻量、更新可控。

---

## 3. 常见报错：为什么新建的 `我的助手` 点飞书会报红字？（已修复）

> 2026-12-19 已按「方案 A：多挂载 / 多机器人路由」修复，详见 [12-assistant-harness-feishu-multimount.md](./12-assistant-harness-feishu-multimount.md)。

历史现象：弹窗提示 **`此 Hermes 服务的专用 Token 与当前挂载不匹配`**。

历史原因：

1. 当时服务器上只部署了 **1 个** `c-p-hermes-feishu-1` 服务；
2. 该服务环境变量里的 `DRAWER_AGENT_TOKEN` 只对应 **`公司 Hermes 主助手`**；
3. 在网页切换到新创建的 **`我的助手`**（另一条 `steward_mounts` 记录、另一把 Token）并点击绑定飞书时，安全校验检测到 Token 不一致，因此返回 `403` 拦截。

现在的行为：
- `c-p-hermes-feishu-1` 按 `X-Mount-ID` 维护多个独立 `Connector`，每个助手拥有 `/data/hermes/bots/<mount_id>.enc` 独立飞书凭据与独立机器人连接；
- 每个挂载的运行时 Token 通过 Hub 内部接口按挂载换取（DB 中 `agent_tokens.token_secret_encrypted` 加密托管），不再共用单一 `DRAWER_AGENT_TOKEN`；
- 运行时令牌由数据库加密托管，前端不再展示任何旧 Token / 迁移类提示；测试环境旧助手数据直接清理，新助手创建即带加密运行时令牌。

---

## 4. 未来如何平替为自研 `services/harness-agent/`？

**无需迁移数据库，无需 Ctrl+C / Ctrl+V 复制业务数据：**

1. 抽屉文件、LLM Wiki、最源头血缘（`origin_records`）、权限（`agent_delegation_grants`）和审计日志（`audit_logs`）全部在 `c-p-db-1` 与 `c-p-minio-1` 中；
2. 开发完 `services/harness-agent/` 后，让它同样以 `Bearer dh_ag_...` 调用 `http://<api>/api/v1/mcp`；
3. 在 `compose.yaml` 中停用 `boss-hermes` / `c-p-hermes-feishu-1`，切换启动 `services/harness-agent/` 即可完成平滑替换。

---

## 5. 运维禁忌清单

- 严禁把 `/home/ubuntu/projects/c-p/.env`、`/home/ubuntu/boss-hermes/dashboard.env`、`dashboard-login.txt` 或任何 Token 明文写入文档或提交 Git。
- 严禁把 `boss-hermes-dashboard` 直接暴露在无 TLS 的公网端口上（如需外网访问，必须先配域名 + HTTPS 反向代理）。
- 严禁在生产库上直接跑 `backend/tests` 集成测试。
- 不要触碰服务器上无关的 TDengine 容器。
