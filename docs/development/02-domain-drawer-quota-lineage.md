# 开发 02 · 抽屉 / 配额 / 血缘（展开设计）

> 状态：现行规范（存量实现规则；其中「抽屉」对应白皮书第 02 章的「空间」，`drawer_type=personal` 对应个人小云盘）｜ 上位依据：[白皮书目录](../whitepaper/README.md) ｜ 最后对齐：2026-12-31

## 1. 统一容器抽象：`Drawer（抽屉）`

系统摒弃“个人盘 / 群组盘 / 公司盘”硬编码分离的设计，统一抽象为单一核心实体 **`Drawer`**，通过策略组合实现全部业务形态。

### 1.1 Drawer 核心属性结构

| 属性字段 | 说明与可选值 |
| :--- | :--- |
| `drawer_type` | `personal`（个人主抽屉） / `collab`（个人划拨或点对点协同抽屉） / `department`（部门大抽屉） / `company_public`（公司级公共大抽屉） |
| `owner_user_id` | 抽屉拥有者（个人/协同抽屉为创建者本人；公共大抽屉为公司/指定主管主体） |
| `quota_pool_id` | 绑定的配额池 ID（指向个人子池或公司公共池） |
| `visibility_mode` | `hidden`（仅成员可见存在）/ `discoverable`（非成员可看到抽屉名称与简介，可点申请加入）/ `org_open`（全公司登录成员无需审批直接可访问） |
| `join_policy` | `private`（不可加入）/ `invite_only`（仅邀请）/ `approval_required`（申请-审批制）/ `auto_join`（全员或指定部门自动拥有只读权） |
| `governance_mode` | `none`（抽屉内自主）/ `single_tier`（分监管或总监管任一通过即生效）/ `two_tier`（分监管初审 -> 总监管终审）；针对文件投递可进一步选 `auto_publish`（免审）、`post_audit`（先入后审）或 `pre_audit`（先审后入） |
| `ai_privacy_mode` | `cloud_allowed`（允许使用系统配置的云端/OpenAI兼容大模型自动识图与编译 Wiki）/ `local_only`（仅允许内网本地模型处理）/ `disabled`（仅存储与精确关键词检索，禁止送入任何 AI 模型） |
| `wiki_schema` | 本抽屉专属的 LLM Wiki 编译规则、默认子分类模板（如 `图库`、`客户资源`、`工作记录`）与字段提取要求 |

### 1.2 常见业务形态映射示例

- **个人私有抽屉**：`drawer_type=personal`, `visibility=hidden`, `join_policy=private`, `governance_mode=none`
- **两人私密互看抽屉（别人可申请）**：`drawer_type=collab`, `visibility=discoverable`, `join_policy=approval_required`, 初始成员 2 人
- **个人 `10G` 划 `1G` 建 `3 人`协同抽屉**：`drawer_type=collab`, 配额从个人主池切出 `1 GB`, `join_policy=invite_only`（或 `approval_required`）, 初始邀请 3 人
- **无需权限全员可见大抽屉（如公共图库/制度）**：`drawer_type=company_public`, `visibility=org_open`, `join_policy=auto_join`, 贡献写入可设为 `post_audit` 或 `pre_audit`
- **受控公共大抽屉（如核心客户大抽屉）**：`drawer_type=company_public`, `visibility=discoverable`, `join_policy=approval_required`, `governance_mode=two_tier`

---

## 2. 动态配额池模型（Quota Pool & Carving）

满足“个人总空间 `10G`，自由划出 `1G` 邀请几人协同，随时调整或收回”的要求：

### 2.1 树形配额账本设计
* **Root Pool（公司总配额）** -> 分配给：
  * **Org Public Pools（公司公共池）**：供给各部门抽屉、公共大抽屉使用。
  * **User Master Pool（员工主配额池，例如 `10 GB`）**：默认挂载员工的个人私有抽屉。
    * **Carved Sub-Pool（划拨子配额池，例如 `1 GB`）**：当员工创建协同抽屉时，系统执行原子事务：
      1. 检查 `User Master Pool` 剩余可用空间 ≥ `1 GB`；
      2. 在主池中标记 `allocated_to_children += 1 GB`（即个人可自由支配余额变为 `9 GB`，已划出空间被逻辑锁定不可超用）；
      3. 生成独立的 `1 GB` 子池挂载到新创建的 `collab` 抽屉上（该抽屉内所有成员上传均消耗这 `1 GB`，不额外占用其他成员自己的配额）。

### 2.2 动态扩缩容、去重与回收规则
* **扩容**：Owner 可随时从自己主池再划入 `500 MB` 给协同抽屉。
* **缩容**：只要协同抽屉当前已使用量 `used_bytes ≤ 新上限`，允许缩小并立即释放差额回主池。
* **物理去重 vs 逻辑记账**：
  * MinIO 底层通过对象 `SHA-256` 实现物理存储去重（相同原文件全公司只存一份物理块，大幅节省磁盘）；
  * 逻辑配额按抽屉独立计量（防止某抽屉无限引用他人文件却不计容量，同时删除/移动时逻辑账目清晰可控）。
* **协同抽屉解散与配额归还**：
  * Owner 解散协同抽屉前，Web/Agent 会提示选择处置方式：① **将高价值文件归档移交至指定公共大抽屉或转回自己私有抽屉（完整保留源头血缘）**；② **软删除清理内部资产**。
  * 清理完成后，子池注销，原划拨的 `1 GB` 额度立即全额返还给 Owner 的主配额池。

### 2.3 Web 配额可见范围

- 「存储与同步」页的个人用量来自当前用户的 `master_quota`，协同划拨计入已占用额度，不能与抽屉用量重复相加。
- 可访问抽屉的配额逐抽屉展示，来源为抽屉 API 返回的 `quota`。公共池和部门池只作为抽屉当前容量信息展示，不推导为员工个人可用余额。
- 只有后端当前授权允许 `manage_quota` 或用户是抽屉主人的协同抽屉才显示扩缩容入口。提交以 MB 为单位的目标上限后，服务端仍按抽屉行锁、主池余额和已用量执行校验，页面刷新服务端配额结果。
- 总监管的配额概览只显示容量与审计元数据，不读取个人私有文件内容。

---

## 3. 分类体系（Collection）与自定义能力

每个抽屉内部不限制死层级，支持两套互为映射的结构：
1. **目录分类树（Collection Tree）**：员工或管理员可自由创建无限级或二级/三级分类（例如：`客户资源/华东区`、`图库/产品实拍`、`工作记录/2026-12`），Web 端像标准文件夹一样打开、拖拽移动、批量下载。
2. **标签与结构化属性（Tag & Metadata Schema）**：同一个文件可挂多个业务标签，抽屉 Owner 可自定义该分类的提取字段（Schema），例如上传到“客户资源”时自动结构化提取 `客户名、联系人、金额、阶段` 并展示在 Web 表格视图与 Wiki 页面中。

---

## 4. 全链路“最源头血缘”追踪模型（Origin Lineage DAG）

为了实现“无论经过多少次分享、转发、改版、合并进大抽屉、被 AI 整理，都能追寻最源头”，系统为资产建立**三层不可断链模型**：

### 4.1 三层资产模型
1. **`OriginRecord（全局不可变源头根记录）`**：
   - 文件首次进入本系统任意抽屉时创建，赋予全局唯一 `origin_id`。
   - 永久固化字段：`origin_uploader_id`（最初上传人）、`origin_drawer_id`（最初上传抽屉）、`origin_asset_name`、`origin_sha256`、`origin_created_at`、`origin_channel`（`web` / `mcp-hermes` / `api-muse` 等）、`origin_agent_id`。
   - **任何后续编辑、移动、复制、投递都绝对不允许修改 `OriginRecord`。**
2. **`AssetNode（抽屉内的逻辑文件实体）`**：
   - 每个抽屉内的文件条目对应一条 `AssetNode`（含 `asset_id`, `drawer_id`, `collection_id`, `title`, `current_version`）。
   - **关键血缘指针**：
     - `origin_id`：永远指向最初根源记录；
     - `parent_asset_id`：指向直接来源文件（例如从员工个人抽屉复制/投递到大抽屉时，指向原抽屉的 `asset_id`）；
     - `derivation_type`：`original`（原生上传）/ `shared_copy`（跨抽屉流转）/ `promoted_to_public`（提交进公共大抽屉）/ `ai_synthesized`（AI 合成整理产物）。
3. **`AssetVersion（Git 式版本快照）`**：
   - 同一 `AssetNode` 发生重新上传覆盖、在线文本编辑或元数据改写时，版本递增（`v1, v2, v3...`），每版保存 `blob_key`、`sha256`、`editor_user_id`、`via_agent_id`、`commit_message` 与 `parent_version_id`。

### 4.2 Git 分支快照流转（PR 式防重投递与同源升版）与衍生溯源
- **首次分支流转与 AI 提取缓存继承**：当员工把文件投递进其他抽屉时，首次生成一条**独立分支 `AssetNode`（继承 `origin_id` 与 `parent_asset_id`）**，并直接复用源资产的视觉描述/OCR/标签缓存（0 重复 AI 消耗）；在原抽屉继续改草稿不会自动污染目标正式版。
- **防重复投递与同源自动升版**：
  - 同一抽屉若已存在相同 `origin_id` 且内容 `SHA-256` 一致：**默认直接拦截防重**（或可选仅调整现有文件分类），不产生双份 `v1` 卡片也不重复扣配额；
  - 同一抽屉若已存在相同 `origin_id` 但原文件已改版（`SHA-256` 不同）：**自动合并升版为目标资产的 `v2/v3...` 新版本并生成 Git Diff**，不新建冗余重复卡片；
  - 不同源头（`origin_id` 不同）但同名文件冲突时，由用户选择“合并为现有文件新版”或“自动标注来源后缀保留双份”。
- **衍生与跨抽屉 Wiki 权限安全引用**：
  - 各抽屉保持独立、权限强隔离的 **LLM Wiki**，不在不同权限抽屉间混编正文；但当同一 `origin_id` 已在查看者同样有权访问的其他抽屉编入 Wiki 时，系统可在文件卡片上提示并一键直达该抽屉 Wiki 页，避免跨库重复编译浪费 Token。
- **衍生与 Wiki 引用溯源**：
  - 当 **LLM Wiki** 生成或更新一篇知识页面时，页面内每一段关键陈述必须绑定引用锚点记录 `WikiCitation(wiki_page_id, revision, source_asset_id, source_version, origin_id)`。
  - 在 Web 端点击知识页的引用，或在任何大抽屉查看文件，都能一键展开**血缘树（Lineage Graph）**：
    - 向上溯源：当前版本 <- 上一跳流转来源 <- ... <- **最源头上传人、时间、原始原件下载**（若当前查看者无权看源头私有抽屉，按隐私隔离策略仅展示“源头上传者：王某某，时间：2026-12-10，原始抽屉：[私有空间-受隐私保护]”；总监管仅在离职交接或审批通过的合规审计工单下才可全链路穿透查看）。
    - 向下影响面（Impact Analysis）：源头发起人也能看到自己的某份文件已经被流转到哪几个公共大抽屉、被哪些 Wiki 引用（仅在权限可见范围内）。

---

## 5. 成员被踢除与离职时的资产归属规则

1. **协同抽屉踢除成员**：
   - 被踢人立刻失去该抽屉的读、写、搜、下载与消息订阅权（含其名下绑定的 AI Agent）。
   - 该成员此前上传至该协同抽屉的文件**保留在抽屉中**（归属协同空间继续协同，防止踢人导致资料缺失），`origin_uploader_id` 仍保留其姓名，审计日志记录其历史贡献与被踢时间。
2. **员工个人主抽屉交接（离职/调岗场景）**：
   - 总监管可在企业后台发起“资产归档移交”，将离职员工个人抽屉内指定工作资料转移至部门/公司承接抽屉，同时自动保留原 `origin_id` 与操作审计日志。
