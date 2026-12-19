# 上传审核与通知推送设计（v3 · 已拍板定稿）

> 状态：**全部核心决策已拍板（待确认 FigJam 流程图后直接开工修改代码）**。  
> 关联文档：[15-p0-test-status-and-handoff.md](15-p0-test-status-and-handoff.md)（测试 ① 已完成并记录 5 项缺陷，测试 ②–⑥ 待测）。

---

## 一、已拍板规则总表

| 模块 | 最终决策 |
| :--- | :--- |
| **可见性边界** | `pending_stage1` / `pending_stage2` / `rejected` / `retracted` **仅上传人 + 有权审批人/管理员可见**；公共抽屉正式列表**只展示 `published`**，普通成员看不见也搜不到未过审或已驳回文件。 |
| **被驳回文件处置** | **双层分离（不物理删除，但不污染公共列表）**：① 公共正式列表彻底不显示 `rejected`；② 上传人与管理员在独立的 **`我的投稿 / 审核中与已驳回`** 折叠区可见（红标 `已驳回` + 驳回原因 + `传新版重审` / `删除草稿`），管理员在 **`审批中心 → 已处理记录`** 查完整历史；审计账本只增不删。 |
| **识图与向量隔离** | 受控抽屉上传后**照样先跑轻量 AI 识图 / OCR 摘要**（存草稿元数据，**仅供审批人审阅**）；审核通过（`published`）前**绝不进公共搜索、AI RAG、群聊、Wiki、`index`/`log`**。 |
| **二级审批与并发锁** | **允许总监管在 `待初审` 阶段直接终审跳过初审**（按钮改叫 **`直接终审发布`**，审计注明跳过初审）。所有 Web 与 Agent 审批统一加 `with_for_update()` 行锁 + 状态机校验，冲突返回 `409` 并提示「已被 XXX 处理为 XXX」；并给同级审批人发轻量回执「无需重复审核」。 |
| **飞书审阅 `1/2/3/4`** | 待审消息带上**抽屉/文件名/上传人/AI 摘要/短编号**（禁止重发重复待审消息）。支持回复：`1` 通过、`2` 驳回（可跟原因）、`3` 看详情+AI 摘要+飞书直接回传图片缩略图（文档给前 2000 字）+**Hub 受控短时签名链接**、`4` 让 AI 通读全文总结。 |
| **MinIO 链接安全** | `compose.yaml` 中 MinIO 仅绑 `127.0.0.1:9100`，手机外网打不开也不得直曝。**采用 Hub 生成的短时签名预览/下载链接**（例如 `/api/v1/assets/{id}/preview?exp=...&sig=...`，10 分钟过期 + 鉴权/状态校验 + 审计记录，驳回/删除立即失效）。 |
| **Wiki 编译闸门** | 未通过审核（`pending_*` / `rejected` / `retracted`）**彻底禁编 Wiki**（后端 409 + 前端禁用）；`published` 同版本只编 **1 次**（显示 `已入编 vN`），传新版 `vN+1` 才重开；`index`/`log` 不提前写未过审内容；Wiki 详情默认只展示有效去重引用。 |
| **通知分层与文案** | 待审阶段**只通知对应审批管理层**；发布后才按上传时 **`审批通过后通知：`** 下拉分发（`管理与已订阅成员` / `静默归档（不打扰）` / `已授权群` / `全公司成员与已授权群`）。 |
| **偏好快捷入口** | 在**顶部小铃铛通知抽屉**新增「接收与转推偏好」快捷入口，复用同一张设置卡片。 |
| **群绑定旧开关** | 把底部的旧开关 `开启实时变更播报` 折进 **`旧版兼容设置`**，日常配群只看 **`允许 AI 在本群主动播报`**。 |
| **AI 预审助手（后期）** | **不做无人值守全自动审批**。后期在管理员侧新增独立窗口 **`AI 预审助手`**，规划三种能力：① 风险预判后回 `1` 一键拍板；② 风险/敏感词提示；③ 显式白名单规则下的辅助免审（默认关闭、留 `ai_precheck` 审计）。**本轮不开发。** |

---

## 二、上传 → 审批 → 发布 / 驳回 流程图（本地备份）

> 对应 FigJam 交互流程图：[上传审核与通知推送流程图（FigJam）](https://www.figma.com/board/vsro5ovDsNIQ30jK6kv82f)

```mermaid
flowchart LR
    upload[/员工上传文件或新版/] --> ingest["存原文件与轻量识图摘要"]
    ingest --> needAudit{"抽屉需要审核?"}
    needAudit -->|"免审直接发布"| published["published 公共列表所有人可见"]
    needAudit -->|"需要审核"| stage1["pending_stage1 待初审"]

    subgraph auditFlow ["审核阶段（仅上传人与审批人可见）"]
        stage1 --> notifyMgr["飞书私聊与网页推送审批卡片"]
        notifyMgr --> feishuOps["可回 1通过 2驳回 3缩略图短链 4全文摘要"]
        feishuOps --> subDecision{"分监管初审"}
        subDecision -->|"通过"| stage2["pending_stage2 待终审"]
        subDecision -->|"跳过初审"| adminDecision{"总监管终审"}
        stage2 --> adminDecision
        subDecision -->|"驳回"| raceLock["行锁校验 冲突报 409"]
        adminDecision -->|"驳回"| raceLock
        adminDecision -->|"通过"| published
    end

    subgraph pubFlow ["已发布（正式公共库）"]
        published --> indexVec[("写向量库 开放全员检索")]
        published --> wikiGate["允许编 Wiki 同版本仅 1 次"]
        published --> notifyMode{"审批通过后通知选项"}
        notifyMode -->|"管理与已订阅"| notifyMembers["相关成员（铃铛与私聊节流）"]
        notifyMode -->|"已授权群"| notifyGroups["白名单飞书群（防刷屏合并）"]
        notifyMode -->|"全员与群"| notifyMembers
        notifyMode -->|"全员与群"| notifyGroups
    end

    subgraph rejFlow ["已驳回（不进公共正式列表）"]
        raceLock -->|"确认驳回"| rejected["rejected 红标已驳回"]
        rejected --> hideAll["普通成员不可见 禁搜 禁编 Wiki"]
        rejected --> authorBox["我的投稿区 传新版重审或删除草稿"]
        authorBox -.->|"传新版"| stage1
    end

    rejected --> auditLog[("审批已处理记录与只增审计")]
    published --> auditLog
```

---

## 三、关于「被驳回的文件还要不要留记录？」的结论

- **公共资源正式列表里：不需要出现**（避免脏数据干扰普通员工，也避免你担心的「被驳回还占着库」）。
- **但不能在数据库里直接蒸发（物理删）**：
  1. 张三第二天打开抽屉，必须知道「哪张图被驳回了、为啥被驳回」，能直接点「传新版重审」或「删除草稿」，否则以为系统吞文件又会重传一遍；
  2. 企业安全红线要求审计账本只增不删，多次违规投稿必须留痕；
  3. 上传人点「删除草稿」（或超过保留期）可软删原文件释放配额，只保留只读审计日志。

---

## 四、接下来开发切片（确认流程图后立即开工）

1. **后端状态机与安全隔离**：`assets.py` 可见性过滤（公共列表仅 `published`，另加投稿筛选）；`search_service.py` 检索防污染；`governance.py` 行锁 + 状态机校验 + 总监管可直接终审 + 同级回执 + 已处理历史接口；`wiki.py`/`pipeline_service.py`/`wiki_service.py` 未过审禁编 Wiki + 同版本幂等 + 不重发待审通知 + `index`/`log` 不提前写。
2. **飞书审批卡片 + `1/2/3/4` + 短时签名链接**：`storage_service.py`/`assets.py` 加短时签名预览/下载端点（不曝 MinIO 内网地址）；`feishu_service.py` 补图片缩略图推送；`agent_chat_service.py` 接审批与待审审阅工具。
3. **前端收口**：`DrawerWorkspace.tsx` 状态徽标 + 公共/投稿列表分离 + 编译按钮防重 + 下拉改名 `审批通过后通知`；`ApprovalsAndAuditPanel.tsx` 加 `已处理记录` Tab；顶部小铃铛加 `接收与转推偏好` 快捷入口；`StewardEditors.tsx` 折叠旧开关 `开启实时变更播报`。
4. **测试与上线**：单测 + `tsc --noEmit` + pytest → 发布 `82.157.113.188` → 复验测试 ① + 续测 ②–⑥。
