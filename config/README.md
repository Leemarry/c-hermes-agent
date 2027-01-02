# `config/` — 全站非敏感默认配置与功能总台账

- **是什么**：存放全平台共享的**非敏感**默认数值配置与机器可校验的功能总台账：
  - `platform-defaults.json`：统一管理所有业务限额、配额、容量与安全上限（如每人助手数、200 MB 工作区配额、100 MB 单文件上传上限、10 MB 运行时图片/产物上限、私人划拨最低配额、模板/负责人上限、上下文窗口等）。**严禁写入任何密码、API Key、Token 或私钥**（敏感凭据仅走 `.env` 或宿主机密钥注入）。
  - `feature-catalog.json`：全站 25 项核心功能总台账，每项绑定真实后端 OpenAPI 路由、已挂载前端组件与自动化测试锁文件，供管理后台「全站功能快速检索」与 CI 防丢失门禁自动核验。
- **属于哪层**：跨层共享只读配置文件（通过各自 Dockerfile `COPY config ./config` 打入 `kernel`、`harness` 与 `hermes-agent` 镜像，不引入任何跨层代码依赖）。
- **怎么跑 / 怎么校验**：
  - 每次执行 `scripts/verify-all.ps1` 时，`kernel/tests/test_feature_catalog_integrity.py` 与 `web-console/src/components/__tests__/PlatformConfigAndCatalog.test.mjs` 会自动校验本目录文件不含密钥、数值上下界合法，且 25 项功能的路由、前端挂载与测试锁全部真实存活。
  - 管理员可在「管理后台 → 配额与同步 → 全局系统参数与限额」实时修改 `tenant_configurable=true` 的项并落库 `Tenant.settings_json["limits"]`（免重启即时生效并写入双署名审计）。
- **删除影响**：删除本目录将导致 `kernel`、`harness`、`hermes-agent` 无法加载默认参数，`GET /api/v1/system/feature-catalog` 与 `PUT /api/v1/system/platform-limits` 不可用，且 `test_feature_catalog_integrity.py` 门禁失败。
