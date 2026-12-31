# Web Console（底座工作台）

> 属于「① 企业底座 Kernel」的前端控制台：原 `frontend/` 改名而来。只展示底座能力与业务菜单薄导航，不包含任何业务页面或业务词。

- **负责**：文件柜 / 图库 / Wiki / 溯源 / 监管 / 授权台 / 对话入口；业务模块菜单从 Kernel `system/capabilities` 的 `biz_modules[].web_entry_url` 读取并新窗口跳转。
- **已删除**：`src/app/biz/[module]/[page]` 业务壳、`src/biz/*`、`scripts/sync-biz-registry.mjs`、`@biz/*` 别名、`sync:biz`/`predev`/`prebuild`、`next.config.ts` 的 `externalDir`。
- **独立 Harness 对话前端**：`harness/web-chat/` 尚未迁出；当前工作台仍保留对话入口与旧组件，是过渡期遗留。

## 验证

```powershell
cd web-console
npx tsc --noEmit
node --test src/components/__tests__/*.test.mjs
npm run build
```

（若旧 ACL 残留空目录导致 `next build` 报 `EPERM scandir .../src/app/biz/[module]`，需管理员权限删除该空目录，见交接文档。）

## 删除影响

删除 `web-console/` 只影响底座工作台前端，不影响 Kernel API / Harness / 业务服务部署；`docker compose` 的 `web` 服务会不可用。
