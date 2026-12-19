export interface RbacUserLike {
  global_role: string;
  permissions?: string[];
}

export type AdminTabKey = "tenant_org" | "prompts" | "models" | "channels" | "audit";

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

export const ADMIN_TABS: Array<{ key: AdminTabKey; label: string; permission: string }> = [
  { key: "tenant_org", label: "租户与组织", permission: "admin.org.manage" },
  { key: "prompts", label: "提示词模板", permission: "admin.prompts.manage" },
  { key: "models", label: "模型池", permission: "admin.models.manage" },
  { key: "channels", label: "通道与日志", permission: "admin.channels.manage" },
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

export function visibleAdminTabs(user: RbacUserLike): Array<{ key: AdminTabKey; label: string }> {
  return ADMIN_TABS.filter((tab) => can(user, tab.permission)).map(({ key, label }) => ({ key, label }));
}

export function resolveAdminTab(user: RbacUserLike, current: AdminTabKey): AdminTabKey {
  const tabs = visibleAdminTabs(user);
  return tabs.some((tab) => tab.key === current) ? current : tabs[0]?.key ?? "tenant_org";
}
