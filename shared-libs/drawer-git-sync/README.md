# 抽屉 Git 同步

协同抽屉的编辑员只能更新本人上传的文件。修改其他成员的文件需要维护者或抽屉主权限。被拒绝时保留本地修改，核对权限后再重试。桌面端按同步命令的退出码显示提示，10 表示凭证失效，11 表示访问被拒，12 表示文件版本写入被拒，13 表示请求冲突。界面不展示服务端原始错误或凭证。

使用 Python 3.12、httpx 和 Git。为一台设备和一个抽屉建立空的专用目录。由密钥管理器设置环境变量 `DRAWER_TOKEN`。在 Web 端为该抽屉单独勾选 `file:read`、`file:download_url` 和对应上传能力（个人及协同用 `file:upload_personal`，部门及公共用 `file:submit_public`）。授权下载意味着副本会保留在这台设备及选定的私有 Git 仓库中，撤权无法收回已下载的副本。

```sh
python sync.py --root PATH init https://hub.example DRAWER_UUID --branch main --remote PRIVATE_URL
python sync.py --root PATH sync
python sync.py --root PATH resolve FILE local
python sync.py --root PATH serve --port 8921
```

可省略 `--remote PRIVATE_URL` 在本机保存快照。预审使用专用 `--branch submissions/my-device`，禁止直接推送主分支。仅在 `files/` 中编辑文件。通过中枢资产 API 双向同步，私有 Git 分支记录快照，超过 1 MiB 的二进制只提交 `.drawerhub/blobs.json` 指针。请勿在此目录切换分支、手工拉取 Git 历史或存放密钥。删除不会传播，云端资产移出或撤权时先停下核对。

双端都发生修改时保留原文件，并在旁边写入带 `.conflict-` 的云端副本。将 FILE 换成原文件名，选择 `local` 保留本地、`remote` 保留云端或先手工合并进原文件后选 `merge`。如云端再次变化，先核对最新副本。

可选 Webhook 只监听本机 127.0.0.1。先设置至少 32 字节的随机 `DRAWER_WEBHOOK_SECRET`。向 `POST /sync` 发送 JSON，字段 `id` 为每次新生成的 UUID，`timestamp` 为 Unix 整秒，允许误差 300 秒。请求头 `X-Drawer-Signature` 为 `sha256=` 加原始请求体的 HMAC-SHA256 小写十六进制摘要。重复事件拒绝执行。
