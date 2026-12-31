import type { AuditEntry } from "@/lib/types";

export type AuditSource = "" | "web" | "agent" | "other";

export function auditSource(row: AuditEntry): Exclude<AuditSource, ""> {
  if (row.agent_token_id || row.auth_mode === "agent_api" || row.auth_mode === "agent_mcp") return "agent";
  return row.auth_mode === "web_session" ? "web" : "other";
}

export function auditCsv(rows: AuditEntry[]): string {
  const encodeCell = (value: string | null) => {
    const text = value ?? "";
    const escaped = /^[\t\r\n]|^[\s\u0000-\u001f]*[=+\-@＝＋－＠]/.test(text) ? `'${text}` : text;
    return `"${escaped.replaceAll('"', '""')}"`;
  };
  const headers = ["时间", "操作人", "员工 ID", "渠道", "Agent 凭证 ID", "委托授权 ID", "动作", "目标类型", "目标 ID", "抽屉 ID", "源头 ID", "结果", "脱敏详情", "审计记录 ID"];
  return "\uFEFF" + [headers, ...rows.map((row) => [
    row.occurred_at, row.actor_name, row.actor_user_id, row.auth_mode, row.agent_token_id, row.delegation_grant_id,
    row.action, row.target_type, row.target_id, row.drawer_id, row.origin_id, row.result, JSON.stringify(row.detail_json), row.id,
  ])].map((row) => row.map(encodeCell).join(",")).join("\r\n") + "\r\n";
}
