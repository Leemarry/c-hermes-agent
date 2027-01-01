export const ROLE_LABELS: Record<string, string> = { super_admin: "总监管", sub_admin: "分监管", auditor: "审计员", employee: "员工", };
export const DRAWER_TYPE_LABELS: Record<string, string> = { personal: "个人私有", collab: "协同空间", department: "部门空间", company_public: "公司公共", };
export const ACCESS_ROLE_LABELS: Record<string, string> = { owner: "空间主", maintainer: "维护者", editor: "协作者（可上传）", viewer_download: "只读可下载", viewer_preview: "仅在线预览", collection_scoped: "仅限授权目录", };
export const GOVERNANCE_MODE_LABELS: Record<string, string> = { none: "无额外监管", single_tier: "单级监管", two_tier: "二级监管（分监管初审→总监管终审）", };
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
  "drawer.member_granted": "空间成员已授权",
  "drawer.member_revoked": "空间成员已移除",
  "drawer.file_published": "文件已发布入库",
  "asset.promoted": "文件已转发或升级",
  "asset.updated": "文件已更新",
  "governance.candidate_pending": "内容待审核",
  "governance.content_decided": "内容审核已处理",
  "wiki.updated": "Wiki 已更新",
  "alert.conflict_detected": "检测到内容冲突",
  "digest.periodic": "周期简报",
  "system.connected": "已连接",
  "collab.task.unblocked": "任务已解锁",
  "collab.proposal.decided": "计划变更已处理",
  "collab.chat.assistant_mentioned": "助手被提及",
};
const labelOf = (labels: Record<string, string>, value: string) => labels[value] || value;
export const roleLabel = (role: string) => labelOf(ROLE_LABELS, role);
export const drawerTypeLabel = (type: string) => labelOf(DRAWER_TYPE_LABELS, type);
export const accessRoleLabel = (role: string) => labelOf(ACCESS_ROLE_LABELS, role);
export const governanceModeLabel = (mode: string) => labelOf(GOVERNANCE_MODE_LABELS, mode);
export const statusLabel = (status: string) => labelOf(STATUS_LABELS, status);
export const eventTypeLabel = (eventType: string) => EVENT_TYPE_LABELS[eventType] || "新动态";
/** 通知正文兜底：把后端 summary 里的英文状态词换成人话，不向前端暴露原始枚举。 */
export function notificationSummaryText(summary: string | null | undefined, eventType: string): string {
  const raw = (summary || "").trim();
  if (!raw) return eventTypeLabel(eventType);
  return raw.replace(/已处理[：:]\s*(approved|rejected|counter_proposed|expired|pending)\b/g, (_, status: string) => ({
    approved: "已通过", rejected: "已驳回", counter_proposed: "已反馈修改意见", expired: "已作废", pending: "待处理",
  }[status] || "已处理"));
}
