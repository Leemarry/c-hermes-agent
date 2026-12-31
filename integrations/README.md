# Integrations（外部系统接线 / 适配器）

> 原 `plugins/` 改名而来。放 Hermes、飞书、WorkBuddy 等外部连接器，不承载核心数据与权限逻辑；权限仍由 Kernel 统一校验。

## 内容

- `hermes-drawer-hub/`：Hermes 与飞书接线（后续作为 Harness 适配器）。
- `workbuddy-connector/`（如存在）。

## 验证

```powershell
python -m unittest discover -s integrations/hermes-drawer-hub -p "test_*.py" -v
```

## 删除影响

删除 `integrations/` 只失去对应外部连接器，不影响 Kernel / Harness / 业务服务核心能力。
