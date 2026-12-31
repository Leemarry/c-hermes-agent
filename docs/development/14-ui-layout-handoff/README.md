# 14 · 界面壳体与双排联动交接

> 现行规范见 [开发 13 · UI 设计系统 v4](../13-ui-design-system.md) 与 [白皮书第 09 章 · 界面设计语言](../../whitepaper/09-ui-design-language.md)。
> 本文件只保留现行壳体实现要点与多断点验收证据索引。

## 现行实现

- **一级导航**：`src/components/shell/IconRail.tsx`（桌面 56px 竖栏 / 窄屏横向顶栏 + 底部胶囊导航）。
- **二级导航**：`src/components/shell/SecondaryNav.tsx`（桌面常驻，不设折叠手柄；<1024px 为覆盖面板，关闭按钮仅在打开时出现）。
- **主内容**：`src/components/shell/WorkspaceShell.tsx`。
- **点子 / 动态双排**：`src/components/shell/SplitWorkspaceShell.tsx` 点击条目「聊一聊」时以布局动画展开左排会话（非遮罩抽屉）；<1280px 以全屏页面滑入。`SplitChatPane.tsx` 复用 `ChatPanel` 的 embedded 形态。
- **对话会话**：`ChatPanel.tsx` 内建会话选择浮层（重命名 / 归档 / 恢复 / 删除），流式吐字与停止生成；后端 `PATCH /api/v1/chat/sessions/{id}`。
- **设置弹窗**：`src/components/shell/SettingsModal.tsx`，统一使用共享 `Modal` 与动效 Token。
- **移动端**：响应式 Web 为唯一基线（`manifest.ts` 提供 PWA 安装元数据），窄屏底部胶囊主导航 + 全屏会话。

## 验收证据

- 多断点截图与断言：见 [`proof/README.md`](./proof/README.md)（v4 轮次 138 / 138 通过，原始数据 `proof/audit-results.json`）。每轮界面改动后需重新采集并更新该目录。
- 旧轮次原始审计数据留档：`proof/audit-results.prev.json`。
