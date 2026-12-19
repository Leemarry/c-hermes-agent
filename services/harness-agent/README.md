# harness-agent（原生 Harness / 自研引擎 统一挂载桥）

把**原生 Harness Engines** 与**我们自己的 Agent 循环**用同一套 `StewardMount` 契约挂到中枢，二者只差 `ENGINE_KIND` 一个开关：

| 引擎 | `ENGINE_KIND` | 实际执行者 | 适合 |
| --- | --- | --- | --- |
| 原生 Harness | `native` | `codexhost delegate start --harness <id>` + `thread wait`（20 个原生引擎：codex / doubao / qoder-cn / workbuddy-cn / hermes / claude 系…） | 复用现成引擎的模型、工具与 Skill，零改造 |
| 自研引擎 | `self` | 本模块自带的多轮 Tool-Calling 循环（模型调用经中枢 `/api/v1/stewards/runtime/chat` 代理 + 中枢 MCP 工具） | 不依赖外部 CLI，复用中枢租户模型池与挂载独立模型配置 |

两条路径共用同一套安全约束：**每轮先 `steward_resolve_context`，中枢拒绝就整体拒绝；工具白名单只取中枢返回的 `allowed_tools`；Token 只放在 `Authorization` 头**。自研引擎只把四个受信上下文、消息与工具定义发给中枢运行时接口，不读取也不重复配置 `AGENT_MODEL_*`，模型与密钥由中枢解析且不回显。

## 运行

```bash
# 1) 校验：中枢握手 + 上下文解析 + 引擎可用性
DRAWER_HUB_URL=http://127.0.0.1:8100 \
DRAWER_AGENT_TOKEN=... \
STEWARD_CONTEXT_JSON='{"platform":"feishu_group","external_chat_id":"oc_x","sender_external_id":"ou_x","target_mount_id":"<uuid>"}' \
ENGINE_KIND=native HARNESS_ENGINE=codex HARNESS_CLI=/path/to/codexhost \
python bridge.py probe

# 2) 在本次上下文内回答一个问题
python bridge.py ask --text "总结本群最近三天的上新"
```

中枢侧照旧：Web「挂载中心」建 `runtime_type=custom` 的挂载（组织群或 BYO 个人），导出包里的 Token 一次性写入环境变量；`self_runtime` 仅用于官方托管个人 Agent，仍由 `services/channel-agent-runtime` 承担通道投递。

### 环境变量

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `DRAWER_HUB_URL` | 否 | 默认 `http://localhost:8100` |
| `DRAWER_AGENT_TOKEN` | 是 | 挂载专用 Token，只从环境读取，禁止写模板/日志/URL |
| `STEWARD_CONTEXT_JSON` | 是 | 受信通道适配器填的四个字段，缺一或非法即拒绝 |
| `ENGINE_KIND` | 否 | `native`（默认 `self`） |
| `HARNESS_ENGINE` | native 必填 | codexhost `harness list` 中的合法 ID |
| `HARNESS_CLI` | 否 | 默认 `codexhost`；可写绝对路径或多段命令（非 shell 拼接） |
| `HARNESS_CWD` | 否 | 子线程工作目录 |
| `HARNESS_TIMEOUT_SECONDS` / `HARNESS_WAIT_MS` | 否 | 单次调用超时 / `thread wait` 上限 |
| `AGENT_MAX_ROUNDS` | 否 | self 工具轮次 1–8，默认 4 |
| `AGENT_PERSONA` | 否 | self 角色人设附加到系统提示 |
| `AGENT_RUNTIME_TIMEOUT_SECONDS` | 否 | self 调中枢运行时的单次 HTTP 超时，默认 60 |

## 安全边界

- 四个上下文字段必须一次来自可信适配器；本桥不做身份猜测，也绝不接受模型生成的会话。
- `resolve` 返回的 `mode`、`drawer_ids`、`allowed_tools` 任一缺失即抛错退出，不降级、不回退通用 REST。
- 原生引擎以 argv 数组调用，`shell=False`；harness ID 走白名单 + 正则双校验。
- 自研循环只向中枢运行时发送四个受信上下文、Chat 消息和按 `allowed_tools` 过滤后的工具定义；模型、密钥和地址由中枢解析，本模块不接收也不打印。
- 自研循环把 `tools/list` 结果再按 `allowed_tools` 过滤一遍，模型调用未授权工具直接报错；中枢错误响应只报状态类别，不回显响应正文或 Token。
- 原生引擎以 argv 数组调用，`shell=False`；harness ID 走白名单 + 正则双校验。
- 引擎 stderr 不复制到异常/日志（可能含设备码或内部地址），只报退出码；错误串不含 Token。

## 测试

```bash
python -m pytest services/harness-agent/tests -q     # 离线：假中枢 + 假 CLI + 假模型端点
```

覆盖：上下文字段校验、HTTPS/回环地址、harness 白名单与 argv 组装、原生引擎超时错误脱敏、自研循环经中枢运行时工具过滤/未授权拒绝/轮次熔断/错误脱敏、`resolve` 失败即关闭、`probe` 与 `ask` 两条端到端路径，以及 `native` 不触发运行时调用。

## 已知边界

- 原生引擎的最终回答解析依据 `codexhost thread wait --view messages --format json` 的 Turn 结构；真实联调必须在装有 codexhost 且已登录的宿主上跑 `probe` / `ask`，容器内无法运行。
- 通道投递（飞书/微信/邮箱收发、Cron、去重、claim/report）仍归 `services/channel-agent-runtime`；本模块只负责“想”和“调工具”，不直连任何外部通道。
