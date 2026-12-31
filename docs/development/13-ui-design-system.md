# 13 · UI 设计系统 v4（系统级设计语言 · 实现规范）

> 大方向见 [白皮书第 09 章 · 界面设计语言](../whitepaper/09-ui-design-language.md)；本文件是唯一的 Token、组件、动效与验收细节来源。
> 拍板：2026-12-31，用户要求“UI 是系统级主题，必须定调并写入白皮书；代码至少减 15%，效果与流畅感大幅提升，100% 去后台化”。

## 1. 设计气质

**克制、留白、秩序、温度**。内容第一，界面退后；黑白灰 + 唯一品牌蓝；靠字号、字重、留白与层次建立秩序，不靠卡片套卡片、渐变、彩色图标块与装饰动效。

## 2. Design Tokens（唯一来源：`web-console/src/app/globals.css` `:root`）

### 2.1 颜色

| Token | 值 | 用途 |
| --- | --- | --- |
| `--bg-canvas` | `#fcfcfc` | 页面底色（纯平涂，无渐变光斑） |
| `--surface` | `#ffffff` | 卡片、输入、弹窗、浮层 |
| `--ink-primary` | `#111112` | 主文字、激活图标 |
| `--ink-secondary` | `#666668` | 次要文字（白底对比 ≥ 4.5:1） |
| `--ink-tertiary` | `#8e8e93` | 占位符、极弱提示 |
| `--ink-quaternary` | `#b0b0b5` | 空态线性图标、分隔装饰 |
| `--line` / `--line-soft` | `rgba(0,0,0,.08)` / `rgba(17,17,18,.06)` | 发丝描边 / 极浅分隔 |
| `--fill-subtle` / `--fill-hover` / `--fill-active` | `rgba(17,17,18,.045)` / `.05` / `.06` | 胶囊底 / 悬停 / 选中 |
| `--brand` | `#0071e3` | 唯一强调色：主按钮、焦点、选中 |
| `--brand-soft` | `rgba(0,113,227,.1)` | 淡蓝底（仅用于极少数选中/主操作辅助） |
| `--focus-ring` | `0 0 0 3px rgba(0,113,227,.15)` | 表单聚焦环（单层） |
| 语义色 | 绿 `#34c759` · 琥珀 `#ff9f0a` · 红 `#ff3b30` | 仅状态：成功 / 警示 / 危险 |

规则：组件里禁止裸写随机 hex（除 Token 定义处）；禁止 indigo / purple / violet / 渐变 / 玻璃毛玻璃装饰。

### 2.2 字体与字号

- 字体栈：`system-ui, "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif`（不写任何品牌字体名或系统专用前缀）。
- 阶梯：11（角标/辅助）· 12（次辅助）· 13（说明）· 14（正文基准）· 16 · 18 · 22（区块/空态标题）· 28–30（页面主标题）。
- 字重：400 正文 / 500 控件 / 600 标题 / 650 页面标题；主标题字距 `-0.02em ~ -0.03em`。
- 行高：正文 1.55–1.6；数字列用 `tabular-nums`。

### 2.3 间距、圆角、阴影、层级

- 间距：4pt 基准（4 / 8 / 12 / 16 / 20 / 24 / 32 / 40）。页面横向内边距：手机 16、平板 24、桌面 32；阅读列上限 720px，对话列 672px。
- 圆角阶梯：胶囊 999 · 卡片 18px · 菜单/浮层 16px · 弹窗 22px · 控件 12px · 小元素 10px。
- 阴影仅三档：`--shadow-card`（极浅）、`--shadow-pill`（胶囊/浮层）、`--shadow-float`（弹窗/全屏 sheet）。列表卡片默认无阴影，仅发丝描边。
- z-index 阶梯：内容 0 · 吸顶 10 · 二级导航/旁栏 sheet 40 · 弹窗 50 · 菜单/选择器 70 · Toast 80。

### 2.4 动效 Tokens（强制复用，禁止组件内手写数值）

| Token | 值 | 语义 |
| --- | --- | --- |
| `--dur-press` | `120ms` | 按压反馈 |
| `--dur-quick` | `180ms` | hover / 颜色 / 小切换 |
| `--dur-enter` | `240ms` | 菜单、Toast、卡片浮入 |
| `--dur-panel` | `300ms` | 弹窗、sheet、双栏展开 |
| `--dur-exit` | `160ms`（≈ enter × 0.65） | 退出统一更快 |
| `--ease-out` | `cubic-bezier(0.22, 1, 0.36, 1)` | 进入、展开（柔和减速） |
| `--ease-in-out` | `cubic-bezier(0.4, 0, 0.2, 1)` | 状态切换、颜色 |
| `--ease-spring` | `cubic-bezier(0.34, 1.3, 0.64, 1)` | 弹层生长、按压回弹（克制使用） |

标准动效预设（封装为 CSS 类，组件只引用）：
- `ui-enter-fade-up`：`opacity 0→1` + `translateY(6px)→0`，`--dur-enter --ease-out`；
- `ui-enter-scale`：弹窗/菜单从触发点 `scale(.97)→1` + 淡入，`--dur-panel --ease-out`；
- `ui-sheet-in`：窄屏导航 / 对话 sheet 从边缘滑入（`translateX(-12px)→0` 或底部 `translateY(12px)→0`），`--dur-panel --ease-out`；
- `ui-split`：桌面双栏展开以布局宽度过渡（`flex-basis` / `grid-template-columns` 控制在 `--dur-panel --ease-out`），不做遮罩抽屉；
- `ui-press`：按压缩放 `.97`，`--dur-press`；
- `ui-typing`：对话吐字 1 行光标呼吸 + 分段渐显（见 §5）；
- 只有 `transform` / `opacity` 允许被动画；`prefers-reduced-motion` 下全部降为 `0.01ms`；所有动画可中断、不阻塞输入。

## 3. 图标与品牌记号

- 单一线性图标族（Lucide）统一 `strokeWidth=1.75`（激活 2.0），尺寸仅 14 / 16 / 18 / 20 / 24。
- 助手与 AI 记号统一由 `web-console/src/components/ui.tsx` 的 `AiMark`（四角星芒）导出；**禁止机器人头、emoji、卡通具象图标与业务文件内联 SVG**。
- 图标采用语义名导入（如 `MessageSquare`、`FolderOpen`），禁止在业务文件重复定义 SVG path。

## 4. 组件库与复用约定（`web-console/src/components/ui.tsx` 为单一入口）

| 组件 | 规则 |
| --- | --- |
| `Button` | 胶囊；`primary`（蓝）/ `soft` / `outline` / `ghost` / `danger`；`xs 28 · sm 32 · md 36 · lg 44`；无彩色投影 |
| `IconButton` | 36 / 32 / 28 圆形或圆角图标按钮，必须带 `aria-label` + `title` |
| `Modal` / `Sheet` | 白底 22px 圆角；背景遮罩 `black/25`；`ui-enter-scale`；窄屏升级全屏 sheet（portal 到 body） |
| `MenuSelect` / `Menu` | 胶囊触发 + portal 浮层（`ui-enter-scale`）；保留隐藏原生 `select` 供 SSR 与读屏 |
| `Tabs` | 浅灰轨道 + 白底激活块（胶囊） |
| `Input` / `Textarea` / `Field` | `.ui-input` 12px 圆角；聚焦单层 `--focus-ring`；标签常显 |
| `Badge` / `Chip` / `Pill` | 浅底深字胶囊，降饱和；不承载唯一信息（配文字） |
| `EmptyState` | 细线图标（无灰底方块）+ 短标题 + 一句说明 + 至多一个主操作 |
| `Skeleton` / `Loading` | 统一 `.ui-skeleton` 呼吸与 `Spinner`；任何 >300ms 等待必须有骨架或进度 |
| `InfoTip`（新增） | 小“i”图标点击/聚焦弹出说明浮层；复杂解释一律收进这里，不堆在界面上 |
| `Toast` | 白底模糊浮层；3–5 秒自动消失；`aria-live` |
| `SessionItem`（新增） | 会话行：标题 + 悬停/长按“…”菜单（重命名 / 归档 / 删除）；配合侧栏会话列表使用 |

规则：页面只组合以上组件与布局容器（`PageHeader` / `Card` / `Row`），不得复制粘贴重写按钮、弹窗、下拉、空态或骨架。

## 5. 对话与「旁聊 = 新会话」

- 所有对话统一为**会话**：支持新建、切换、重命名、归档、删除；不再出现“旁聊”概念与文案。
- 点子/动态的「聊一聊」= 新建一个引用该条目的会话；宽屏以双栏并行展开（非抽屉），窄屏全屏进入。
- 助手回复必须平滑吐字：优先 SSE 流式；后端暂只返回整段时，前端按帧分批显示（`requestAnimationFrame` 节奏 18–28ms/批 + 段末自然停顿），配停止生成按钮与自动贴底；期间禁用重复发送。
- 头部只留一行胶囊控件（助手 / 范围 / 会话），不写长说明；模型与权限细节放设置弹窗与 `InfoTip`。

## 6. 去后台化负面清单（出现即返工）

大标题卡片页头 · 灰底方块空态 · 静态说明右侧栏 · 表单卡片墙 · 顶部一排大按钮筛选 · 裸露原生控件 · 重复主 CTA（同屏多个「新建」）· 说明书式长段落/开发黑话（“接口待接入”“localStorage”等）· 机器人/emoji 图标 · 彩色图标底块 · 随机圆角/阴影 · 常驻折叠图标占位 · 抽屉式双栏遮罩。

## 7. 代码减法与预算

- 基线（2026-12-31）：`web-console/src` 非测试源码 **19,033 行**；目标 **≤ 16,178 行（−15%）**，同时视觉与流畅感提升。
- 减法来源：删除兼容遗留层（`.ic/.jb/...` 旧简写类、`indigo-soft/purple-soft` 等兼容变体）、无引用导出与死代码、静态说明面板、重复实现（按钮/空态/下拉/骨架各自一套）、把重复 class 串收进组件。
- 禁止用新增覆盖层或 `!important` 补丁实现改版；改版必须净减代码。

## 8. 验收门禁

1. `cd web-console && npx tsc --noEmit` → `node --test src/components/__tests__/*.test.mjs` → `npm run build` → `npm run verify:build` 全绿。
2. 多断点证明（390×844 / 768×1024 / 1024×768 / 1366×768 / 1920×1080）：无横向溢出、无裸原生 `<select>`、无机器人图标、无重复 CTA、无后台模板负面清单项；弹窗 / 菜单 / sheet 动效曲线与时长符合 §2.4。
3. 聊天流式吐字可用（含停止生成），会话新建 / 重命名 / 归档 / 删除全链路可操作。
4. 品牌词清理门禁：前端源码与设计文档中不得出现第三方品牌/产品名作为风格参照（grep 命中即失败；领域协议枚举除外，见交接文档）。
5. 代码行数核算：`web-console/src` 非测试源码 ≤ 16,178 行。
