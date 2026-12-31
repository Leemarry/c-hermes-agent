import type { AgentScope, AgentTokenInfo } from "@/lib/types";

export type DrawerLimits = Record<string, string[] | undefined>;
const features: Record<string, string> = {
  "assistant:schedule": "feishu_schedule",
  "assistant:skills": "skill_install",
  "assistant:memory": "memory_write",
};

export function scopeAvailable(scope: string, active?: Record<string, boolean>) {
  return !scope.startsWith("assistant:") || active?.[features[scope]] === true;
}

export function drawerLimits(grants: AgentTokenInfo["grants"]): DrawerLimits {
  return Object.fromEntries(grants.map(({ scope_key, constraint_json }) => {
    const ids = constraint_json.drawer_ids;
    return [scope_key, ids === undefined ? undefined : Array.isArray(ids) ? ids.filter(id => typeof id === "string") : []];
  }));
}

export function confirmedGrants(scopes: AgentScope[], previous: AgentTokenInfo["grants"],
  enabled: Record<string, boolean>, limits: DrawerLimits, quota: string) {
  const visible = new Set(scopes.map(scope => scope.scope_key));
  const confirmed = scopes.map(({ scope_key, label }) => {
    const old = previous.find(g => g.scope_key === scope_key);
    const constraint_json = { ...old?.constraint_json };
    const is_enabled = Boolean(enabled[scope_key]);
    if (is_enabled && scope_key === "drawer:create_collab") {
      const bytes = Number(quota) * 1048576;
      if (!Number.isSafeInteger(bytes) || bytes <= 0) throw new Error("请输入有效的正数配额，最小单位为 1 字节");
      constraint_json.max_carve_bytes = bytes;
    } else if (is_enabled && !scope_key.startsWith("assistant:")) {
      const ids = limits[scope_key];
      if (Object.hasOwn(limits, scope_key)) {
        if (ids === undefined) delete constraint_json.drawer_ids;
        else if (ids.length === 0) throw new Error("请为「" + label + "」选择至少一个抽屉");
        else constraint_json.drawer_ids = ids;
      }
    }
    return { scope_key, is_enabled, constraint_json, require_passphrase: old?.require_passphrase ?? false };
  });
  return [...confirmed, ...previous.filter(grant =>
    grant.scope_key.startsWith("assistant:") && !visible.has(grant.scope_key)
  ).map(grant => ({
    scope_key: grant.scope_key,
    is_enabled: grant.is_enabled,
    constraint_json: { ...grant.constraint_json },
    require_passphrase: grant.require_passphrase,
  }))];
}
