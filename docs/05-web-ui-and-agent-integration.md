# 05. 白盒 Web 工作台设计与 Agent 开放接入套件

## 1. 设计准则：全面白盒（Zero Black-Box）

本项目坚决不做“所有东西都塞进 AI 对话框里看不见摸不着”的黑盒工具。**Web 端是一等公民**：员工和高管不依靠 AI 也能像使用飞书文档+企业网盘+GitHub 一样完成全部操作；而 AI Agent 是在人类可控边界内把效率放大 10 倍的智能副驾驶。

---

## 2. Web 端核心页面与交互模块蓝图

### 2.1 左侧全局抽屉导航 + 配额条
* **我的空间（总配额如 `10 GB`）**：
  * 顶部可视化进度条：`个人私有已用 3.2 GB | 已划拨协同 1.0 GB | 剩余可用 5.8 GB`；
  * `我的私有抽屉`（下挂自定义子分类：`图库`、`客户资源`、`工作记录` 等）；
  * `我发起/参与的协同抽屉`（清晰标注人数、成员头像、我的角色、各自配额池占用）；
* **公司与部门大抽屉**：
  * 按可见范围展示各个大抽屉（如`公共图库`、`公共客户资源`、`制度库`），支持一键发现可申请加入的受控抽屉；
* **全局快捷入口**：
  * `全库搜索`、`动态变更流（Git Feed）`、`待办审批中心`、`AI Agent 管理与授权台`、`监管与审计中心`（按角色显示）。

### 2.2 抽屉内部：四合一白盒工作区（顶栏 Tab 切换）
点开任意一个抽屉，顶部提供 4 个平级视图，**人类永远能摸到原始文件与真实记录**：

1. **📁 文件与分类视图（File Explorer）**
   - 左侧子分类树（支持新建分类、拖拽移动、自定义分类 AI 提取模板）；
   - 右侧支持**列表模式**与**图库瀑布流画廊模式**（图库直接看高清缩略图、AI 自动识别标签、尺寸/主色过滤）；
   - 单击文件右侧抽屉式预览（PDF/Word/Excel/图片/Markdown 原位预览）+ 下载原件（`viewer_preview` 权限隐藏下载按钮并加动态水印）+ 上传新版本。
2. **📖 LLM Wiki 知识视图（Knowledge Wiki）**
   - 像现代知识库一样展示由 AI 增量编译的专题页与目录索引（例如客户档案汇总、图库索引指南、周报汇总）；
   - 支持**左右分栏对照**：左边看编译后的知识页，右边点击任意引用角标直接展开原文件段落；
   - 支持人类在线 Markdown 编辑、开启“人工锁定防 AI 覆盖”、查看 AI 编译建议候选并点同意/驳回。
3. **🧬 血缘溯源与 Git 改动视图（Lineage & Diff History）**
   - 选中任何文件或 Wiki 页面，可视化展示**从最源头（`OriginRecord`）到当前版本**的完整流转节点图（谁最初在哪通过什么渠道传的 -> 经谁改过几版 -> 如何进的大抽屉）；
   - 下方展示类似 GitHub Commit 的时间线，点击任意两版即可查看行级红绿 Diff 或 AI 变更摘要，支持有权限者一键回滚。
4. **⚙️ 抽屉设置、成员与配额视图（Drawer Settings）**
   - 配额调整：例如从我的 `10G` 里再划 `500MB` 给当前协同抽屉，或回收空间/解散抽屉；
   - 成员管理：邀请成员、修改成员角色（可下载/仅预览/编辑/协管）、**一键踢除成员**；
   - 开放策略：设置“无需申请公开 / 需申请审批 / 仅邀请”、选择入库是否需监管审核、配置自定义 AI 提取 Schema。

### 2.3 【核心亮点】AI Agent 管理与显式授权台（`/settings/agents`）
这是用户明确强调的**“权限需要用户 Web 页面确认才开放”**的核心界面，包含 4 个板块：

1. **我的接入凭证（Agent Tokens）**：
   - 生成多把独立 Token（如分别命名 `我的 Hermes - 公司微信`、`我的笔记本 Muse`），支持随时一键暂停或永久吊销。
2. **可视化权限矩阵与确认弹窗（Delegation Consent Matrix）**：
   - 每一把 Token 下面列出清晰的权限开关清单（对应 `docs/02` 中的 Capability Scopes），高风险项（如**代为审批他人加入我的 `1G` 空间**、**邀请/踢除成员**、**超管代批公共大抽屉**、**划拨配额**）全部默认处于 **关闭（OFF）** 状态；
   - 支持**作用域限定**：例如勾选“允许代审批加入申请”时，可细化限定为`仅限指定抽屉（如：我的 1G 3人协同抽屉）`或`全部我管理的抽屉`；勾选“代建协同抽屉”时可设置`单次划拨额度上限 <= 1 GB`；
   - 修改勾选后，页面弹出清晰的风险确认摘要（“您正在授权 Token【Hermes-微信】代您审批协同抽屉访问申请，确认开放？”），用户点击**【我已确认并开放授权】**后生成签发记录 `AgentDelegationGrant`。
3. **接入指引卡片（One-Click Copy）**：
   - 直接生成可直接粘贴进 Hermes / Muse 的 **MCP Server 配置 JSON**、**Skill 下载包**、以及**SSE 主动推送配置**。
4. **AI 代操作实时账单与熔断开关（Agent Activity Watch）**：
   - 在 Web 页实时列出来自自己 Hermes / Muse 的每一条执行记录（含被拦截的越权尝试），任何时候觉得不对，点一下开关即可秒级收回权限。

### 2.4 监管、模型底座与组织后台（`/admin/*`）
* **待审批队列**：集中处理“抽屉加入申请”、“公共大抽屉候选入库（Candidate PR）”与“跨抽屉新版推送单（Promotion PR）”，支持单级/两级串联流转、显示 AI 摘要与 Diff；支持总监管对分监管操作的一键撤回。
* **【新增】Hermes 风格 AI 模型配置台（`/admin/models`）**：
  * 完全参考 Hermes Agent 的管理体验，提供 **`表单输入` / `JSON 输入`** 双模式切换；
  * 字段定义：`provider`（自定义保存时自动加 `custom_` 前缀避免与内置预设冲突）、`base_url`、`api_key`（加密落盘脱敏展示）、`api_protocol`（`openai-chat` / `openai-responses` 等兼容协议）、`model.id`、`model.name`、`is_local_private`（标记是否为内网合规私有模型）；
  * 内置 **`连通性检测`（实时探测延迟与模型响应）** 与 **`设为默认槽位`（分别绑定：`text_llm` 文本整理与 Wiki 编译 / `vision_vlm` 图库多模态识图 / `embedding` 向量生成）**，开箱适配 DeepSeek、混元、通义千问 VL、Ollama/vLLM 等。
* **组织架构与合规穿透工单（`/admin/org` & `/admin/audit`）**：
  * 员工账号与部门树、自定义用户组管理、个人 `10G` 主配额发放与调整；
  * 全局安全审计日志检索；总监管离职交接与合规审计工单（需审批登记原因后才可穿透查看已离职或涉事员工私有区，全链路留痕）。

---

## 3. Agent 开放接入套件（`agent-kit/` 交付内容）

项目内内置标准对接包，方便员工零门槛将自己的 Hermes Agent、Muse 或其他兼容客户端接入公司中枢：

### 3.1 企业级 MCP Server 工具清单（按 Web 授权开关动态生效）

| 工具名 | 用途 | 所需 Web Delegation Scope |
| :--- | :--- | :--- |
| `drawer_list_accessible` | 列出我有权访问的个人/协同/公共大抽屉及配额余量 | `kb:search` / `file:read` |
| `drawer_create_collab` | 从个人主池划拨指定容量新建协同抽屉并可指定成员 | `drawer:create_collab` |
| `drawer_manage_member` | 邀请成员、修改角色、踢除成员 | `member:manage_owned` |
| `collection_manage` | 在抽屉内创建或调整分类目录与标签 | `collection:manage` |
| `file_upload_and_ingest` | 上传文本/图片/文档至指定抽屉，触发监听整理与 Wiki 更新 | `file:upload_personal` / `file:submit_public` |
| `file_get_download_link` | 获取受控临时预览或原文件下载链接 | `file:download_url` |
| `kb_federated_search` | 跨“私有+协同+公共”权限边界内联邦检索 Wiki 页+混合片段+图库 | `kb:search` |
| `wiki_read_and_cite` | 读取完整 Wiki 页面并展开其引用的源头文件路径 | `file:read` |
| `asset_trace_origin` | 根据任意文件或知识页，追寻最源头上传人与流转路径 | `file:read` |
| `access_request_submit` | 代员工申请加入某个可见的共享或公共大抽屉 | `kb:search` |
| `access_request_decide` | 代抽屉 Owner 或分/总监管审批加入申请（支持对话式秒批） | `access:approve_owned` / `governance:approve_access` |
| `governance_decide_content` | 代分/总监管审批公共大抽屉的候选入库内容 | `governance:approve_content` |
| `feed_and_audit_summary` | 获取近期变更动态或本人授权范围内的操作日志摘要 | `file:read` |

> **关键设计**：当某员工连接 MCP 时，MCP Server 在 `tools/list` 阶段即可根据他这条 Token 的 Web 授权情况动态标注权限状态，并在 `tools/call` 时做严格的二次后端校验；若调用了未在 Web 开启的高危工具，直接返回可读引导：“该能力尚未在您的 Web 授权台开放，请登录公司工作台确认开启或手动操作”。

### 3.2 通用 `SKILL.md` 与 Hermes / Muse 推荐配置模板
* **`agent-kit/SKILL.md`**：定义清晰的 Agent 行为准则，例如：
  - 员工发图片或文件过来时，先确认归入“个人抽屉”还是“投递到某个协同/公共大抽屉”，缺少分类时主动简短追问；
  - 查资料时优先检索并引用 Wiki 结论，同时附上原文件来源抽屉、最源头上传人与下载链接；
  - 收到公司 SSE/Webhook 推送的待审批事件时，用通俗简练的消息转达给员工（如在微信/飞书里问：“张三申请看【XX抽屉】，是否同意？”），拿到明确答复后再调对应审批工具，不自作主张通过！
* **`agent-kit/hermes-setup.md` & `muse-setup.md`**：提供接入公司 MCP Server URL + Bearer Token + SSE 本地监听桥接的傻瓜式图文配置文档，推荐员工开启 Hermes 自带的微信 / 飞书通道以获得最佳主动交互体验。
