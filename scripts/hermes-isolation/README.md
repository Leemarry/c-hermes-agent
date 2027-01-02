# Hermes 云端隔离验收

这些脚本在隔离的 Linux 验收环境中使用。所有问题、记忆、令牌和 Wiki 内容都来自测试夹具。不会向飞书发送消息。模型回复由本机生成，能验证模型实际收到的请求内容，不能验证第三方是否保留数据。

## 验收分层

| 检查 | 使用的真实组件 | 通过条件 |
| --- | --- | --- |
| 系统探针 | AppArmor、systemd、Bubblewrap | 无法读取宿主测试变量、另一工位文件或连到探针中的内网地址 |
| 三助手并发 | Hermes、记忆存储、工具调用、每轮代理 | 每个模型请求只有本人标记；三个同时监听相同端口的沙盒拥有不同的用户、网络、PID、IPC 和挂载命名空间 |
| 私人状态限制 | 同一批 Hermes 工位 | 模拟撤权私聊、群聊和定时提醒中都没有私人记忆和记忆工具 |
| 真实网关 | FastAPI、MCP、PostgreSQL、Web 授权、Hermes | 三个测试用户各自搜到本人私有 Wiki，工具结果和记忆未进入他人的模型请求；只替换最终模型响应 |

## 复测准备

在 Ubuntu 24.04.4 上使用已审阅的专用临时目录。不要放入真实配置、密钥或员工资料。以下文件使用 LF 换行，目录树需允许临时服务用户读取，禁止其他用户写入。运行前审阅策略和脚本，尤其不能允许不可信用户篡改交给管理员加载的 AppArmor 文件。

1. 将本目录、`kernel/tests/sandbox_probe.py`、`shared-libs/cp_shared/runtime_layers.py` 和 `integrations/hermes-drawer-hub/` 中的 `hermes_runtime.py`、`hermes_mcp_proxy.py`、`turn.py` 平铺到临时目录。
2. 将仓库锁定的 `vendor/hermes-agent` 放到临时目录的 `hermes/`。保留运行时资源，尤其是 `hermes_cli/local_runtime/catalog.json`。在 `py/` 放置独立 Linux CPython 3.14 及其依赖，入口为 `py/bin/python3`。依赖用 Hermes 的 `uv export --frozen --extra mcp --no-dev --no-emit-project` 导出，并以 `pip install --no-deps --require-hashes` 安装进该解释器。验收版本为 Hermes `050b618b`、CPython 3.14.7、Bubblewrap 0.9.0。
3. 用非 root 运维账号执行以下命令。需要已有的 systemd 临时服务及 AppArmor 管理权限。保持系统用户命名空间限制开启。

```bash
bash probe.sh sandbox_probe.py
bash probe.sh concurrent_check.py
```

## 接上真实网关

只在测试栈中使用。Pytest 的数据库夹具会重建 schema。使用独立 Docker 内部网络、独立 PostgreSQL 的 `hermes_test` 库、独立 Redis 和 MinIO，禁止使用业务库及公网测试站数据库。不要映射公网端口。

1. 将 `gateway_case.py` 复制到测试栈代码副本的 `backend/tests/`，使其使用仓库的测试夹具。创建一次性空目录作为通信目录，上层目录只对运维账号开放。将空目录以可写方式挂入测试容器的 `/bridge`，只允许该容器与验收服务读取。
2. 在测试容器的 `backend/` 中执行 `python -m pytest -p no:cacheprovider -q --tb=short tests/gateway_case.py`。它会运行真实 API 并等待助手。不要同时运行其他重建该库的用例。
3. 通信目录出现 `jobs.json` 和 `api.sock` 后，在宿主验收目录执行 `bash probe.sh gateway_check.py "$BRIDGE"`，其中 `BRIDGE` 为该通信目录的绝对路径。临时令牌仅供可信代理读取。助手进程只获得自己这一轮的代理套接字。
4. 确认宿主打印 PASS 且容器测试通过。核对 `audit_logs` 的 `mcp.tool_invoked` 和 `steward.runtime_chat`，分别应有 3 条和 6 条成功记录，两类都应覆盖 3 个用户、令牌和授权。清理临时容器、测试卷和通信目录，不留令牌。

## 部署边界

脚本为验收服务临时加载具名策略，退出后卸载。服务启用动态用户、空宿主能力集、只读代码、私有网络和私有临时目录。此策略允许 Bubblewrap 创建命名空间和挂载，不能直接用于长期运行的人员服务。复核 `aa-status` 和 `kernel.apparmor_restrict_unprivileged_userns=1`。异常中断时先确认临时服务已退出，再检查是否有策略残留。

公网测试站是否启用 Hermes、是否部署内网模型、是否接入真实消息渠道，应分别核查。通过这里的验收不会更改任何公网开关。正式开放前还需核实内网模型实际出口和日志留存，并用长驻执行服务复测重启、授权撤销及异常退出。参见 [Ubuntu 24.04 发行说明](https://documentation.ubuntu.com/release-notes/24.04/) 和 [项目部署说明](../../docs/11-boss-hermes-deployment.md)。
