# Hermes 抽屉中枢插件

本服务把上游 NousResearch Hermes Agent 接入企业抽屉中枢的飞书与个人微信（官方 `weixin` 插件）通道。它从 `vendor/hermes-agent` 子模块运行真实的 `AIAgent`，官方插件与依赖分别由 Dockerfile 的固定提交和锁文件确定。这里不包含自写的对话循环。

## 运行边界

- `hermes-agent` 由 Compose 的 `hermes-agent` profile 单独启动，默认不运行，也不发布宿主机端口。
- 在启用 `kernel.apparmor_restrict_unprivileged_userns=1` 的 Ubuntu 主机上，可通过 `HERMES_RUNTIME_URL` 将沙盒执行交给宿主机具名 AppArmor 的 `drawer-hermes-v3` 服务，与 `hermes-agent` 通道服务解耦；服务间认证统一使用共享的 `INTERNAL_SERVICE_TOKEN`。
- 每个助手在 `<HERMES_HOME>/<tenant_id>/<assistant_id>` 下拥有独立状态目录。只有 Web 授权的记忆和 Skill 目录会写回该助手的持久状态。
- 飞书事件先由可信适配器生成平台、会话、发送人和助手挂载四字段。中枢在入队和执行前校验挂载、绑定、用户本人权限和 Web 委托。模型不能选择或伪造这些字段。
- 每轮 Hermes 对话在 `BwrapSandboxRunner` 中执行。网络请求通过受信任的 Unix socket 代理回到中枢，模型进程不持有 Agent Token、服务密钥或中枢数据库凭据。
- 只有启动时的 bubblewrap 隔离探测通过后，服务才报告助手能力。失败时能力列表为空，前台隐藏对应操作。不要通过启用 privileged、挂载宿主机目录或降低宿主安全设置来绕过探测。
- `hermesdata` 保存加密的飞书 / 个人微信凭据与助手状态。备份时应与服务密钥分开保管。

## 能力

- 飞书私聊和已授权群聊中的 Hermes 对话。
- 通过 MCP 在权限范围内查询和移动文件、读取文档、写入新的文件版本，以及创建和管理提醒。提醒由中枢统一队列调度，到点重新检查授权后投递。
- 按助手授权读写 Hermes 记忆、安装或移除 Skill。状态目录按租户和助手隔离。
- 文本、DOCX、XLSX 的文档接口均生成新版本并保留旧版本。Office 接口接收完整 Base64 文件内容，具体段落或单元格编辑能力取决于助手可用的 Hermes 工具或 Skill。

公共群聊只启用共享知识库能力，不开放个人记忆和 Skill 操作。撤销 Web 委托、停用助手或移除群绑定后，后续工具调用会再次由中枢拒绝。

## 启动

1. 初始化仓库固定的 Hermes 上游子模块。

   ```bash
   git submodule update --init --depth 1 vendor/hermes-agent
   ```

2. 通过部署环境的秘密管理器为 API、Worker 与 `hermes-agent` 设置相同的随机 `INTERNAL_SERVICE_TOKEN`，至少 32 个字符。它只用于服务之间的内部认证（`X-Service-Token` 请求头），不是员工的 Agent Token。
3. 按 Web 中的飞书或个人微信扫码关联流程绑定通道。凭据由服务加密保存。
4. 构建并启动可选服务。

   ```bash
   docker compose --profile hermes-agent up -d --build
   ```

5. 在助手工位核对能力是否出现。若能力为空，查看 `hermes-agent` 日志和 bubblewrap 探测结果（或检查 `HERMES_RUNTIME_URL` 指向的宿主机沙盒服务）。保持隔离关闭时不得让用户误以为助手可以执行操作。

服务需要访问飞书开放平台、上游模型提供方，以及 Dockerfile 构建期间锁定的依赖来源。沙盒自身不能探测或访问中枢数据库、Redis、MinIO、宿主机凭据或云元数据地址。

## 测试

飞书服务的离线测试会模拟平台请求，不向真实会话发送消息。

```bash
python -m unittest -v integrations/hermes-drawer-hub/test_feishu_service.py integrations/hermes-drawer-hub/test_weixin_service.py
```

Linux 环境中的 `probe_runtime.py` 会启动真实 Hermes 子进程并连到隔离的测试 Hub，用于检查沙盒、记忆、Skill、提醒工具和助手间隔离。该探针必须在具备 bubblewrap 用户命名空间支持的 Linux 环境运行，不能以替代执行或放宽宿主策略的方式判为通过。

后端集成测试会重建数据库 schema，只能连接名称明确含 `test` 且与业务库独立的数据库。真实 MinIO 测试还要求本机端点和以 `-test` 结尾的专用桶。
