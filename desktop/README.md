# 知识抽屉桌面端

在 Windows 上安装 Rust MSVC 工具链、Visual Studio C++ 构建工具、WebView2 和 Python 3.12。工作台由现有 Next.js 服务提供，默认连接本机 Compose Web 端口 3100。企业部署时由管理员将环境变量 `DRAWER_HUB_URL` 配置为可信工作台的 HTTPS 根地址。

```powershell
Set-Location desktop/src-tauri
cargo test
cargo build --release
Set-Item Env:DRAWER_HUB_URL https://hub.example
./target/release/drawer-hub.exe
```

桌面工作台只允许访问配置的工作台来源。

1. 登录后进入左侧「本地同步」，按名称选抽屉，点击「复制同步配置」。配置只包含当前工作台地址、抽屉名称、编号和分支，不携带授权凭证。
2. 打开桌面窗口顶部的「本地同步」，点击「粘贴配置」。只接受来自当前工作台的配置。核对抽屉名称，选择空的专用文件夹，再确认绑定。只粘贴自己从工作台复制的配置。
3. 在授权台单独为该抽屉开启读取、下载和上传权限，在本机窗口输入同步凭证，点击「立即同步」。

可按需同步，也可在窗口打开时每 30 秒检查一次，出现权限变化、待审批、冲突或错误时停止。偏好文件只保存工作台地址、抽屉名称与编号、本地目录和分支。

Tauri 通过原生菜单启动固定的本机同步窗口，并额外为输入框「本地电脑」模式提供受严格限制的单目录只读桥（`pick_local_workspace` / `list_local_workspace_files` / `read_local_workspace_file`）：必须由用户通过系统目录对话框显式选择一个文件夹，默认屏蔽 `.env` / `*.local.md` / `*.pem` / `*.key` / `.git` / `node_modules`，禁止路径穿越与符号链接越界，单文件只读上限 512 KiB，绝不扫描全盘、不暴露凭证或 shell 命令。

将 `DRAWER_SYNC_PYTHON` 配置为含 Tk 和 httpx 的可信 Python 3.12+ 绝对路径，并安装 Git。开发仓库直接启动时使用仓库中的同步窗口，打包桌面应用时由 Tauri 携带对应资源。

本机 Git 工作副本仍遵循 [同步工具](../packages/drawer-git-sync/README.md) 的规则：每台设备与每个抽屉单独绑定，预审抽屉仅使用 `submissions/` 分支，冲突必须由用户选择保留本地、采用云端或人工合并。撤销云端授权不会回收已经下载到本机的副本。
