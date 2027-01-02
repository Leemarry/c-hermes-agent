# 知识抽屉桌面端（Tauri 安全出站桥接与本地同步）

在 Windows 上安装 Rust MSVC 工具链、Visual Studio C++ 构建工具、WebView2 和 Python 3.12。工作台由现有 Next.js 服务提供，默认连接本机 Compose Web 端口 3100。企业部署时由管理员将环境变量 `DRAWER_HUB_URL` 配置为可信工作台的 HTTPS 根地址。

```powershell
Set-Location desktop/src-tauri
cargo test
cargo build --release
Set-Item Env:DRAWER_HUB_URL https://hub.example
./target/release/drawer-hub.exe
```

## 1. 安全反超红线（强制生效，不可关闭）

1. **单目录白名单（严禁全盘）**：`validate_whitelist_root` 强制拒绝系统根目录 `/`、整块磁盘根（如 `C:\`）、用户主目录与系统目录（`C:\Windows`、`/etc`、`/usr` 等），必须由用户在系统目录选择器显式选定一个专用工作文件夹。
2. **10 层路径护栏（`guardrails.rs`）**：拦截空路径/控制字符、绝对路径/盘符/UNC/NTFS 数据流 `:`、`..` 路径穿越、`~`/`%VAR%`/`$VAR` 展开、Windows 保留设备名（`CON`/`NUL` 等）、系统目录（`.git`/`node_modules`/`.ssh`/`.aws` 等）、敏感密钥与环境文件（`.env*`/`*.local.md`/`*.pem`/`*.key`/`id_rsa*`/`id_ed25519*`）、符号链接读/写逃逸与文件大小上限。
3. **写文件与命令执行强制原生弹窗确认（`bridge.rs`）**：默认且强制开启 `require_confirm_write = true` 与 `require_confirm_exec = true`。每次 AI 请求写文件、保存截图标注或执行命令，桌面端必弹原生确认窗显示工作目录、目标文件或命令及「允许 / 拒绝」，绝不默认自动放行；同时拦截管道/重定向/命令串接与破坏性命令。
4. **仅主动加密出站（零入站端口）**：通过 `wss://<工作台域名>/api/harness/desktop/ws`（本机回环仅允许 `ws://127.0.0.1`）主动连回云端，支持多台电脑同时绑定、断线重连、即时吊销与员工离职原子吊销；所有调用写入 Kernel 双署名只增审计。

## 2. 3 步安装体检向导与本地能力

桌面端向受信任工作台来源暴露以下 Tauri 命令：
- `pick_local_workspace` / `list_local_workspace_files` / `read_local_workspace_file`：单目录只读与文件列举（单文件预览上限 512 KiB）。
- `get_desktop_bridge_status` / `run_desktop_env_check`：3 步安装环境体检向导（来源 TLS/出站校验 → 本地运行组件校验 → 单目录白名单与强制确认红线校验）。
- `request_scoped_write_with_confirm` / `request_scoped_command_with_confirm`：受 10 层护栏保护且强制原生弹窗确认的写文件与命令审批。
- `save_annotated_screenshot_to_workspace`：PNG 头校验（≤5 MiB）+ 10 层路径护栏 + 原生确认后落盘到授权目录。

## 3. 本地 Git 双向同步

1. 登录后进入左侧「本地同步」，按名称选空间，点击「复制同步配置」（不含密码或密钥）。
2. 打开桌面窗口顶部菜单「本地同步」→「粘贴配置」，核对空间名称并选择空的专用目录绑定。
3. 配置 `DRAWER_SYNC_PYTHON` 为可信 Python 3.12+ 绝对路径并安装 Git。打包时 Tauri 携带 `shared-libs/drawer-git-sync/{sync.py,desktop_ui.py}`。
4. 本机 Git 工作副本仍遵循 [同步工具](../shared-libs/drawer-git-sync/README.md) 规则：每台设备与每个空间单独绑定，预审空间仅使用 `submissions/` 分支，吊销云端授权不会回收已下载到本机的副本。
