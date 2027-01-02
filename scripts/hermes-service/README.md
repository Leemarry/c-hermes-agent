# V3 个人助手执行服务

## 2026-12-30 云端验收

[公网测试站](https://82.157.113.188/) 使用独立的 systemd 服务和两个 Docker 内部网络。API 与 Worker 都加载了内网推理地址。公网三个账号登录成功，admin 已有的助手工作台返回记忆服务已连接。subadmin 和 zhangsan 没有助手，未替用户创建助手或授予权限。旧助手配置的自定义地址保留，地址不匹配时会拒绝模型调用。需要使用内网模型时在助手模型设置中取消自定义地址，选租户默认模型。

**三人业务验证在独立测试库执行。** 使用临时测试身份和三个私人抽屉，接入真正的常驻服务、Hermes、应用 API、MCP、PostgreSQL 和本地量化模型。三个用户以相同关键词查询不同颜色，快问各自返回正确颜色，引用只属于本人。三个助手分别写入随机私人记忆，并发发送请求，每个模型输入仅出现对应测试标记和记忆。每个助手在一次调用内回复“收到”。撤销记忆授权后重新核对范围，其他用户查询工位拿不到私人标记。服务重启后仍能分别读取三份独立记忆。

| 测试库审计动作 | 成功记录 | 用户数 | 令牌数 | 授权数 |
| --- | --- | --- | --- | --- |
| mcp.tool_invoked | 3 | 3 | 3 | 3 |
| steward.runtime_chat | 3 | 3 | 3 | 3 |
| web_chat.turn | 3 | 3 | 网页操作 | 网页操作 |
| workstation.memory_add | 3 | 3 | 网页操作 | 网页操作 |

第一轮模型排队造成两次超时重试。固定内网推理的等待时间调整后，第二轮 `live_case.py` 用时 88.31 秒，模型调用 3 次，无重试。另一个测试库的运行时、快问、授权、工作台和审计回归共 59 项通过。发布切换期间 30 次健康检查有 8 次返回 502，随后连续 40 次成功。下次切换前应配置入口的上游就绪检测和故障转移。

当前 4 GB 主机以 CPU 运行 Qwen2.5-0.5B-Instruct Q4_K_M，单路推理，助手并发上限为 3。模型对“只回答 3 加 5 的得数”返回了 18，对“3 + 5 = ?”返回 8。仅用于链路测试，不应依靠它处理重要判断。这里没有验证真实飞书、长时间高并发、整机重启、自动工具选择质量、外部模型供应商留存或所有可能的数据泄漏路径。

## 运维位置

| 位置 | 用途 |
| --- | --- |
| `/opt/drawer-hermes/` | 只读服务代码、独立 Python、Hermes、推理二进制、模型和本目录的 Compose |
| `/var/lib/drawer-hermes/state/` | 每租户、每助手的持久记忆和技能。清理测试环境时不得清空 |
| `/var/lib/drawer-hermes/link/` | 双向 Unix 套接字，目录仅执行账号可进入 |
| `/etc/drawer-hermes/` | 服务和推理两份独立凭据，不入库 |
| `/etc/apparmor.d/drawer-hermes-v3` | 常驻服务的具名策略，系统用户命名空间限制保持 1 |
| `/etc/systemd/system/drawer-hermes-v3.service` | 非登录账号 dh-hermes-v3，空宿主能力集、私有网络、启动探针、失败重启 |
| `~/v3public.HuRXGlzl/` | 现有 V3 测试栈。API 和 Worker 通过单独的 hermes.env 读取配置 |

在服务器执行下列只读核查，不打印令牌。

```bash
systemctl is-enabled drawer-hermes-v3
systemctl is-active drawer-hermes-v3
sysctl kernel.apparmor_restrict_unprivileged_userns
sudo aa-status | grep drawer-hermes-v3
(cd /opt/drawer-hermes && sudo docker compose ps)
docker network inspect drawer-v3-assistant drawer-v3-inference --format '{{.Name}} internal={{.Internal}}'
curl -fsS https://82.157.113.188/api/v1/healthz
```

## 重建与复测

1. 按[临时沙盒准备说明](../hermes-isolation/README.md)准备独立 CPython 3.14.7 和 Hermes `050b618b`，包括运行时 JSON 资源。将 `shared-libs/cp_shared/runtime_layers.py`、`integrations/hermes-drawer-hub/` 中的 `hermes_runtime.py`、`turn.py`、`hermes_mcp_proxy.py`、本目录中的 `service.py`、`relay.py`、`compose.yaml` 放到程序目录，脚本以 LF 保存。程序及父目录只能由管理员修改。
2. 推理文件为 [Qwen 官方量化模型](https://modelscope.cn/models/Qwen/Qwen2.5-0.5B-Instruct-GGUF) 的 `qwen2.5-0.5b-instruct-q4_k_m.gguf`，安装为 `qwen.gguf`，SHA-256 为 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`。使用 [llama.cpp b13815](https://github.com/ggml-org/llama.cpp/releases/tag/b13815) 的 Ubuntu x64 CPU 归档，SHA-256 为 `db354ecef7315d0533835cd1c39cbd8ae2fece6976b3e6af6a8f0871075920ec`。将 llama-server、配套动态库和系统的 libgomp.so.1 放在 `bin/`。
3. 创建无登录 shell 的 dh-hermes-v3 专用系统用户及同名组，状态和通信目录归它所有，权限 0700。独立栈 .env 仅配置 `RELAY_UID` 和 `RELAY_GID` 为该账号的实际数字身份。服务凭据 key 由 root 持有，服务组只读；model-key 只向 root 和推理容器组 10001 开放。使用不同随机值。加载策略并启用单元后，在程序目录运行 `sudo docker compose up -d`。不要暴露宿主端口。
4. 应用栈给 API 和 Worker 增加以上两个 external 网络，保留 api 服务名。通过权限 0600 的 env_file 配置与运行服务一致的 `INTERNAL_SERVICE_TOKEN`，`HERMES_AGENT_URL=http://hermes-private:8080`，`DRAWER_INFERENCE_URL=http://local-inference:8080/v1`。通道开关继续关闭。模型管理台使用同一推理地址和 model-key，模型 ID 为 `qwen2.5-0.5b-instruct`，设为内网文本默认模型，关闭视觉。凭据轮换时同步刷新应用、服务和模型池。
5. 复测时单独搭建与公网分开的实例、全新状态目录和网络。将 `live_case.py` 放入测试代码副本的 `backend/tests`，测试容器的助手网络别名为 api，推理测试凭据只读挂入 `/model-key`。使用独立 Redis、MinIO 和专用 `hermes_test` 库，在 backend 目录运行 `python -m pytest -s -q tests/live_case.py`。测试会重建 schema，禁止与现有站点共用数据库、服务令牌或网络别名。结束后删除该次测试资源。

## 退出与数据保留

测试站发布前文件保留在 `~/v3public.HuRXGlzl/rollback-hermes.h0uB5gZR/`。回退前先比对更新，避免覆盖后续发布。先停止新任务，在模型管理台撤下本次新增的默认模型，再回退应用栈的网络、env_file 和推理配置，重建 API 与 Worker 并验证。随后可停用独立服务及其容器。不得删除员工状态、原始文件、授权历史或审计账本。

推理进程关闭请求日志、跨请求提示缓存、Web UI 和槽位查询。快问历史、员工主动写入的记忆和业务审计仍按应用规则保留。宿主内存、交换区和备份没有做零留存认证。固定地址检查约束快问、洞察和助手运行时发送正文的路径，其他 API 出站、人工连通性测试及外部服务需单独审查。
