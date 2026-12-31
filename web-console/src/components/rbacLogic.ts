export interface RbacUserLike { global_role: string; permissions?: string[]; }
export type AdminTabKey =
  | "overview"
  | "models"
  | "channels"
  | "delivery"
  | "grants"
  | "storage"
  | "insights"
  | "tenant_org"
  | "rbac"
  | "biz_modules"
  | "prompts"
  | "audit";
export const ALL_PERMISSION_KEYS = [
  "admin.panel.view",
  "admin.org.manage",
  "admin.prompts.manage",
  "admin.models.manage",
  "admin.channels.manage",
  "admin.audit.view",
  "admin.rbac.manage",
  "skill.library.submit",
  "skill.library.review",
  "relay.manage_org",
] as const;
const ADMIN_TABS: Array<{
  key: AdminTabKey;
  label: string;
  permission?: typeof ALL_PERMISSION_KEYS[number];
}> = [
  { key: "overview", label: "总览" },
  { key: "models", label: "模型池", permission: "admin.models.manage" },
  { key: "channels", label: "通道配置", permission: "admin.channels.manage" },
  { key: "delivery", label: "投递日志", permission: "admin.channels.manage" },
  { key: "grants", label: "AI 授权与通知" },
  { key: "storage", label: "配额与同步" },
  { key: "insights", label: "定时巡检" },
  { key: "tenant_org", label: "组织与成员", permission: "admin.org.manage" },
  { key: "rbac", label: "角色与菜单权限", permission: "admin.rbac.manage" },
  { key: "biz_modules", label: "业务模块" },
  { key: "prompts", label: "审批与提示词", permission: "admin.prompts.manage" },
  { key: "audit", label: "审计与血缘", permission: "admin.audit.view" },
];
export function permissionSet(user: RbacUserLike): Set<string> {
  if (user.global_role === "super_admin") return new Set(ALL_PERMISSION_KEYS);
  return new Set(user.permissions || []);
}
export function can(user: RbacUserLike, key: string): boolean {
  if (user.global_role === "super_admin") return true;
  return permissionSet(user).has(key);
}
export function canViewAdminPanel(user: RbacUserLike): boolean {
  return can(user, "admin.panel.view");
}
export const ADMIN_TAB_GROUPS: Array<{
  key: "overview" | "org" | "ai" | "data";
  label: string;
  keys: AdminTabKey[];
}> = [
  { key: "overview", label: "总览", keys: ["overview"] },
  { key: "org", label: "组织与权限", keys: ["tenant_org", "rbac", "biz_modules"] },
  { key: "ai", label: "AI 与连接", keys: ["models", "channels", "delivery", "grants"] },
  { key: "data", label: "数据与合规", keys: ["storage", "prompts", "audit", "insights"] },
];
export function visibleAdminTabs(user: RbacUserLike): Array<{ key: AdminTabKey; label: string }> {
  if (!canViewAdminPanel(user)) return [];
  const permissions = permissionSet(user);
  return ADMIN_TABS .filter(({ permission }) => permission ? permissions.has(permission) : user.global_role === "super_admin")
    .map(({ key, label }) => ({ key, label }));
}
export function visibleAdminTabGroups(
  user: RbacUserLike,
): Array<{ key: string; label: string; items: Array<{ key: AdminTabKey; label: string }> }> {
  const tabs = visibleAdminTabs(user);
  return ADMIN_TAB_GROUPS
    .map((group) => ({ key: group.key, label: group.label, items: group.keys.map((key) => tabs.find((tab) => tab.key === key)).filter(Boolean) as Array<{ key: AdminTabKey; label: string }> }))
    .filter((group) => group.items.length > 0);
}
export function resolveAdminTab(user: RbacUserLike, current: AdminTabKey): AdminTabKey | null {
  const tabs = visibleAdminTabs(user);
  return tabs.some((tab) => tab.key === current) ? current : (tabs[0]?.key ?? null);
}
