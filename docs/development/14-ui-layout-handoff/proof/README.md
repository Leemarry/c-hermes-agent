# 界面前端全断点验收证明（v4 极简设计系统）

> 证据来源：本地新构建生产包（`web-console/`：`npm run build` → `npx next start -p 3100`，API 8100 验证库）。
> 采集方式：外置无头 Edge + CDP（`Emulation.setDeviceMetricsOverride` + `Page.captureScreenshot` + DOM 几何 / 样式 / 交互断言）。
> 结果：**138 / 138 项断言通过**，原始数据见 [`audit-results.json`](./audit-results.json)；浏览器控制台 0 异常、0 未捕获异常、0 个 5xx 响应（仅断网模拟 / 切页时有 2 条预期内的 aborted fetch）。旧轮次原始数据留档于 `audit-results.prev.json`。

## 1. 断点覆盖

| 视口 | 尺寸 | 覆盖 |
| --- | --- | --- |
| 手机 | 390×844 | 横向顶栏（仅当前项胶囊 + 铃铛 / 菜单）+ 底部胶囊主导航 + 全屏二级面板 + 全屏会话 + PWA 元数据 |
| 平板竖 | 768×1024 | 同上；含断网对话中文错误态 |
| 平板横 | 1024×768 | 桌面 Rail + 全屏会话滑入（<1280） |
| 笔电 | 1366×768 | 桌面 Rail + 常驻二级导航 + 真双排分栏 + 会话重命名 / 归档 / 删除 / 流式吐字 / 设置弹窗 |
| 桌面 | 1920×1080 | 桌面 Rail + 真双排分栏（`ui-split-pane` + `ui-split-in`） |

## 2. 关键断言摘要

| 类别 | 断言（各视口均覆盖） |
| --- | --- |
| 布局 | 首页 / 对话 / 点子 / 动态 / 待办 / 助手 / 管理后台 / 模型池无横向溢出；无 100vh 滚动条抖动 |
| 导航 | 桌面 56px Rail 竖栏；窄屏顶栏只保留当前项胶囊（其余导航项隐藏、管理员入口按需显示）；底部胶囊 5 项单行且激活态可见 |
| 去折叠 | 无任何常驻折叠手柄（`lucide-panel-left-open/close` 可见数 = 0） |
| 对话 | 可见原生 `<select>` = 0；胶囊控件（快问 / 范围 / 会话）+ 输入条；会话菜单含「新对话」与重命名 / 归档 / 删除；归档区可恢复；流式吐字 + 停止生成；断网中文错误不压标题 |
| 双排 | ≥1280 点击条目「聊一聊」以 `ui-split-pane` 动画展开左排（非遮罩抽屉）；<1280 以 `ui-sheet-up` 全屏页面滑入（非抽屉）；内容带条目引用上下文 |
| 弹层 | 设置 / 下拉 / 浮层均在视口内，统一 `ui-enter-scale` 入场与设计动效 Token；`prefers-reduced-motion` 下时长收敛 |
| 减法 | 无机器人头图标（`svg.lucide-bot` = 0，改用四角星芒）；无品牌参考词；无「旁聊」；筛选用大白话「全部 / 个人 / 协同 / 公共」 |
| 移动端 | 底部主导航可见且当前项在视口内；二级面板为固定全高覆盖层；离线态文案中文 |

逐条明细与数值见 [`audit-results.json`](./audit-results.json)。

## 3. 截图索引

命名规则：`proof-<视口>-<序号>-<页面>.png`。

| 页面 | 390 | 768 | 1024 | 1366 | 1920 |
| --- | --- | --- | --- | --- | --- |
| 首页 | 01-home | 01-home | 01-home | 01-home | 01-home |
| 对话 | 02-chat | 02-chat | 02-chat | 02-chat | 02-chat |
| 对话菜单 | — | — | — | 03-chat-menu | — |
| 点子 | 04-ideas | 04-ideas | 04-ideas | 04-ideas | 04-ideas |
| 动态 | 05-feed | 05-feed | 05-feed | 05-feed | 05-feed |
| 待办 | 06-approvals | 06-approvals | 06-approvals | 06-approvals | 06-approvals |
| 我的助手 | 07-assistants | 07-assistants | 07-assistants | 07-assistants | 07-assistants |
| 管理后台 | 08-admin | 08-admin | 08-admin | 08-admin | 08-admin |
| 模型池 | 09-admin-models | 09-admin-models | 09-admin-models | 09-admin-models | 09-admin-models |
| 文件二级面板 | 10-files-l2-sheet | 10-files-l2-sheet | — | — | — |
| 设置弹窗 | 11-settings | — | — | 11-settings | — |
| 断网错误提示（中文） | — | 12-chat-offline-error | — | — | — |
| 双排 / 全屏会话 | 13-split | 13-split | 13-split | 13-split | 13-split |
| 对话回复吐字 | — | — | — | 14-chat-reply | — |
| 会话操作菜单 | — | — | — | 15-session-menu | — |

## 4. 本轮验证命令

```bash
# web-console/
npx tsc --noEmit                                  # exit 0
node --test src/components/__tests__/*.test.mjs   # 127 pass / 0 fail
npm run build                                     # 成功
npm run verify:build                              # 共享模块各仅 1 份

# 后端（QA 专用测试库 cp_regression_test）
pytest kernel/tests/test_web_chat.py kernel/tests/test_unified_chat_unit.py -q   # 见交接文档实测数
```

远端 `82.157.113.188` 仍是旧构建；本轮未部署远端，需授权后重建部署再按上述命令复验。
