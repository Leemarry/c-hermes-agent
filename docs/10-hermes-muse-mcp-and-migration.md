# 10. Hermes、自研 Harness、Muse、MCP 与“助手”全口径说明书

> 写给产品负责人、老板与所有开发者：本文用**大白话 + 真实项目截图 + Mermaid 流程图**一次讲清项目里最容易混淆的 4 个“Hermes”、Muse、MCP、权限以及网页上「新建助手」到底干了什么。
> 部署与运维细节请另见 [11-boss-hermes-deployment.md](./11-boss-hermes-deployment.md)。

---

## 1. 先回答最核心的 5 个问题（不绕弯子）

### Q1：我们把第三方 Hermes 复制给公司/老板和员工，后期再用自研 Harness “Ctrl+C / Ctrl+V” 平替——这个理解对吗？

**一半对，一半需要纠正：**

- **对的部分（产品定位）**：
  - 是的，**公司以后自研的 Harness（`services/harness-agent/`）**，定位就是用来**平替第三方开源 Hermes（`vendor/hermes-agent`）**，成为公司统一托管的 AI 助手底座。
  - 是的，**员工如果用的是别家公司的 Muse**，既不是复制第三方 Hermes，也不是复制我们自研 Harness，而是只拿一把 **Token** 通过 **MCP** 接进来。
- **需要纠正的部分（技术真相）**：
  - **不是“把服务器容器复制粘贴 7 份”**。同一套开源 Hermes 源码/镜像可以给多个公司或员工各跑各的实例，但现在服务器上**只跑了 1 个**公司主 Hermes 运行时（`boss-hermes:v0.19.0` + `hermes-feishu`）。
  - **后期迁移也不是“Ctrl+C / Ctrl+V”**，而是**“换心脏、不换插座”**：抽屉文件、LLM Wiki、权限表、最源头血缘和审计日志全部都在 PostgreSQL + MinIO 里；将来把 `boss-hermes` 换成我们自研的 `services/harness-agent/`，只要它同样走 `/api/v1/mcp` 这个插座，所有历史数据和权限完全不用动。

---

### Q2：4 个容易混淆的“Hermes / Harness”分别是谁？

| 名字 | 是什么 | 来源 | 当前真实状态 |
| :--- | :--- | :--- | :--- |
| **第三方开源 Hermes Agent** | 通用 AI 助手开源程序（自带聊天、定时任务、Skill 技能、Memory 记忆、飞书接入） | [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent.git) | 以 Git 子模块指针挂在 `vendor/hermes-agent`（`050b618`），仅作上游参考/同步指针，未把大源码提交进主仓 |
| **公司 / 老板现在的 Hermes** | 服务器上实际在跑的公司主助手（`boss-hermes:v0.19.0` + `c-p-hermes-feishu-1` + 官方后台 `boss-hermes-dashboard`） | **直接跑上面的第三方开源 Hermes 镜像** | **已部署运行中**，在网页里登记为 **`公司 Hermes 主助手`** |
| **员工自己的助手（两种情况）** | 情况 A：员工自己装/跑一份开源 Hermes（独立记忆、独立 Token）；<br>情况 B：员工用别家公司的 **Muse** | A = 第三方开源 Hermes；<br>B = **其他公司的独立产品** | 都只需从本系统拿独立 **Token**，通过 **MCP** 接入 |
| **我们后期自研的企业版 Harness** | 未来要平替第三方 Hermes、支持企业统一分发多智能体的自研运行时 | 本仓 `services/harness-agent/` | **早期骨架阶段，未部署、未替代 `boss-hermes`** |

---

### Q3：网页上点「+ 新建助手」，是不是复制了一份第三方 Hermes？建七八个会不会炸？

**不会！目前绝对没有复制或启动新的 Hermes 容器。**

![我的助手列表与新建助手按钮](./assets/mcp-flow/01-hub-assistants.png)

![新建助手 3 步弹窗](./assets/mcp-flow/02-create-assistant-modal.jpg)

当你点「+ 新建助手」并完成向导时，后端 `backend/app/api/routes/agents_hub.py` 只做了 **4 条轻量的数据库记录**（内存/CPU 几乎零占用）：

1. 在 `agent_personas` 表插入一条**角色卡片**（名称、头像标识、人设提示词 `system_prompt`、默认技能与模型偏好）；
2. 在 `steward_mounts` 表插入一条**挂载记录**；
3. 在 `agent_tokens` 表签发一把**独立凭证**；
4. 在 `agent_delegation_grants` 表写入你**在网页显式勾选的权限**。

> 所以建 7～8 个助手不会把服务器撑爆，也不会真的起 7～8 个机器人容器。它目前缺的是一个方便的**「删除助手」按钮**（清理测试用卡片），后续补上即可。

---

### Q4：“助手”到底指的是什么？范围怎么界定？

为了不再看混，以后统一把“助手”拆成 **3 层**来说：

| 层级 | 大白话 | 对应表 / 组件 | 数量现状 |
| :--- | :--- | :--- | :--- |
| **1. 助手档案（角色卡）** | 你在网页上给 AI 起的名字、人设提示词、模型偏好、勾选的权限 | `agent_personas` + `steward_mounts` | 可以有很多张（如 `公司 Hermes 主助手`、`我的助手`、`文档助手`） |
| **2. 接入凭证（钥匙 / MCP Token）** | 发给**外部程序**（Muse、员工自建 Hermes、以后自研客户端）用来连 `/api/v1/mcp` 的钥匙 | `agent_tokens`（`agent_type`: `hermes` / `muse` / `custom`） | 建议“一个外部客户端/角色一把独立钥匙” |
| **3. 实际运行的机器人程序（容器）** | 真正一直开着、能收飞书消息、能跑定时任务的后台进程 | `boss-hermes:v0.19.0` + `c-p-hermes-feishu-1` | **目前全公司只跑了 1 个**（绑定老板主助手的那把 Token） |

---

### Q5：员工用 Muse（或其他第三方 AI）拿 Token 走 MCP 连进来，我们能监控到吗？

**能！系统底层已经自带追踪能力：**

1. **每次调用都更新活跃时间**：`backend/app/api/deps.py` 在每次校验 `Bearer dh_ag_...` Token 时，都会自动更新 `agent_tokens.last_used_at`。
2. **区分客户端类型**：`agent_tokens` 表自带 `agent_type`（`hermes` | `muse` | `custom`）和名称 `name`。
3. **双署名审计账本（Append-Only）**：所有通过 AI/MCP 执行的读写、上传、审批操作，都会不可篡改地记入 `audit_logs`，同时记下 **人类账号 `actor_user_id` + 哪个 `token_id`**。
4. **要不要再做个“第三方助手在线/最近调用”提示？**
   - 可以。数据已经有了，后面只需在「外部接入 / 克隆 (MCP)」的已绑定凭证列表里把 `last_used_at`（最近连接时间）和 `agent_type` 徽章直观展示出来就行，**不需要另造一套复杂的监听系统**。

---

## 2. 独立概念速查：Hermes / Muse / MCP / 权限

- **Hermes**：开源的 AI 助手本体/运行时（Nous Research）。老板现在跑的就是它。
- **Muse**：另一家公司的第三方 AI 客户端。**不是从 Hermes 复制来的**，员工只需填我们的 MCP 地址 + Token 就能接入。
- **MCP（Model Context Protocol）**：我们中枢对外开的**统一标准插口**（生产地址 `http://82.157.113.188/api/v1/mcp`）。不管来的是老板 Hermes、员工自建 Hermes、别家 Muse 还是以后自研 Harness，全走这一个口。
- **权限（三把锁，缺一不可，Fail-Closed）**：
  1. **人本身的抽屉权限**：老板默认范围最大；员工只能看自己私有抽屉 + 公开或获批加入的抽屉（群聊里进一步收窄，绝不泄漏私人抽屉）。
  2. **网页显式勾选的能力**：在 `【助手名】权限` 页勾选并保存后才生效，没勾的一律关闭。
  3. **高危保护 + 审计留痕**：高危操作默认受保护/二次确认；全部操作双署名进只增不删的 `audit_logs`。

---

## 3. MCP 接入与权限全景流程图

```mermaid
flowchart LR
  subgraph SRC["1. 运行时来源（不再混淆）"]
    UP["第三方开源 Hermes<br/>vendor/hermes-agent (050b618)"]
    SELF["未来自研企业 Harness<br/>services/harness-agent/（骨架未部署）"]
    MUSE["第三方产品 Muse<br/>别家公司，非 Hermes 复制"]
  end

  subgraph WHO["2. 使用者与运行实例"]
    BOSS["老板 / 公司主助手<br/>boss-hermes:v0.19.0 (已部署1个容器)"]
    EMP_H["员工 A：自建 Hermes<br/>独立记忆目录 + 独立 Token"]
    EMP_M["员工 B：自己的 Muse<br/>仅粘贴 MCP JSON + 独立 Token"]
  end

  subgraph WEB["3. 网页白盒控制（本仓 Web）"]
    CARD["+ 新建助手<br/>只写 DB 角色卡，不起新容器"]
    PERM["【助手名】权限标签页<br/>显式勾选才生效 (Fail-Closed)"]
    TOK["外部接入 / 克隆 (MCP)<br/>签发 dh_ag_... Token"]
  end

  subgraph HUB["4. 企业抽屉中枢（唯一真相源）"]
    MCP["统一插口 /api/v1/mcp<br/>13 个标准工具"]
    GUARD["三重鉴权中间件<br/>1. 人的抽屉 RBAC<br/>2. 网页勾选 Scope<br/>3. 高危保护"]
    DB["PostgreSQL + pgvector + MinIO<br/>抽屉 / Wiki / 血缘 origin_id<br/>审计 audit_logs + last_used_at"]
  end

  UP -.->|"当前部署运行"| BOSS
  UP -.->|"员工自行安装副本"| EMP_H
  SELF -.->|"未来平替（不换插座）"| BOSS
  MUSE -->|"非复制关系"| EMP_M

  CARD --> PERM
  PERM -->|"写入 DelegationGrant"| GUARD
  TOK -->|"发独立钥匙"| EMP_H
  TOK -->|"发独立钥匙"| EMP_M

  BOSS -->|"Bearer 主 Token"| MCP
  EMP_H -->|"Bearer 员工 Token"| MCP
  EMP_M -->|"Bearer 员工 Token"| MCP
  MCP --> GUARD --> DB
```

> 同款在线白板：[FigJam 流程图（olfHWtdv9IcXLlQXKKwHlX）](https://www.figma.com/board/olfHWtdv9IcXLlQXKKwHlX)

---

## 4. 流程节点对应的真实项目截图

### 4.1 权限显式勾选（对应流程图“网页勾选 Scope”）

只有勾选并保存的能力，该助手（及对应 Token）才能通过 MCP 调用：

![权限显式勾选标签页](./assets/mcp-flow/03-permissions-tab.png)

### 4.2 外部接入 / 克隆 (MCP) 配置（对应流程图“统一插口 /api/v1/mcp”）

员工的 Muse 或自建 Hermes 复制此 JSON，把 `<你的_dh_ag_token>` 替换成自己签发的独立 Token 即可：

![MCP 接入配置标签页](./assets/mcp-flow/04-mcp-json-tab.jpg)

### 4.3 常见排障：为什么 `我的助手` 点飞书会报红字？

![飞书绑定 Token 不匹配报错](./assets/mcp-flow/05-feishu-token-mismatch.jpg)

原因是服务器上当前只跑了 **1 个** `c-p-hermes-feishu-1` 飞书机器人服务，它绑定的只有 **`公司 Hermes 主助手`** 的那一把 Token。切到新创建的 `我的助手` 点飞书绑定时，安全校验发现 Token 对不上，就会弹出 **`此 Hermes 服务的专用 Token 与当前挂载不匹配`**。详见 [11-boss-hermes-deployment.md](./11-boss-hermes-deployment.md#3-常见报错为什么新建的我的助手点飞书会报红字)。
