export const ROLE_LABELS: Record<string, string> = {
  super_admin: "总监管",
  sub_admin: "分监管",
  auditor: "审计员",
  employee: "员工",
};

export const DRAWER_TYPE_LABELS: Record<string, string> = {
  personal: "个人私有",
  collab: "协同抽屉",
  department: "部门抽屉",
  company_public: "公司公共",
};

export const ACCESS_ROLE_LABELS: Record<string, string> = {
  owner: "抽屉主",
  maintainer: "维护者",
  editor: "协作者（可上传）",
  viewer_download: "只读可下载",
  viewer_preview: "仅在线预览",
  collection_scoped: "仅限授权目录",
};

export const GOVERNANCE_MODE_LABELS: Record<string, string> = {
  none: "无额外监管",
  single_tier: "单级监管",
  two_tier: "二级监管（分监管初审→总监管终审）",
};

export const STATUS_LABELS: Record<string, string> = {
  pending: "待审批",
  pending_stage1: "待初审",
  pending_stage2: "待终审",
  approved: "已通过",
  published: "已发布",
  rejected: "已驳回",
  retracted: "已撤回",
  committed: "已合入",
  candidate_pending: "待审候选",
  success: "成功",
  denied: "已拦截",
};

export const EVENT_TYPE_LABELS: Record<string, string> = {
  "access.request_created": "新的访问申请",
  "access.request_decided": "访问申请已处理",
  "drawer.member_granted": "抽屉成员已授权",
  "drawer.member_revoked": "抽屉成员已移除",
  "drawer.file_published": "文件已发布入库",
  "asset.promoted": "文件已转发或升级",
  "asset.updated": "文件已更新",
  "governance.candidate_pending": "内容待审核",
  "governance.content_decided": "内容审核已处理",
  "wiki.updated": "Wiki 已更新",
  "alert.conflict_detected": "检测到内容冲突",
  "digest.periodic": "周期简报",
  "system.connected": "实时通道已连接",
};

const labelOf = (labels: Record<string, string>, value: string) => labels[value] || value;

export const roleLabel = (role: string) => labelOf(ROLE_LABELS, role);
export const drawerTypeLabel = (type: string) => labelOf(DRAWER_TYPE_LABELS, type);
export const accessRoleLabel = (role: string) => labelOf(ACCESS_ROLE_LABELS, role);
export const governanceModeLabel = (mode: string) => labelOf(GOVERNANCE_MODE_LABELS, mode);
export const statusLabel = (status: string) => labelOf(STATUS_LABELS, status);
export const eventTypeLabel = (eventType: string) => labelOf(EVENT_TYPE_LABELS, eventType);
