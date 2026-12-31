import { eventTypeLabel } from "@/lib/displayLabels";
import type { GovernanceHistoryItem, InsightRun, NotificationInboxItem } from "@/lib/types";
export type WorkspaceFeedKind = "notification" | "governance" | "insight" | "draft";
export type WorkspaceFeedEntry = {
  id: string;
  kind: WorkspaceFeedKind;
  title: string;
  body: string;
  sourceLabel: string;
  drawerId?: string | null;
  drawerName?: string | null;
  createdAt?: string | null;
  severity?: "info" | "warning" | "high" | "none";
  local?: boolean;
  notification?: NotificationInboxItem;
};
export type LocalWorkspacePost = {
  id: string;
  scope: "idea" | "feed";
  title: string;
  body: string;
  author: string;
  createdAt: string;
};
export const LOCAL_POSTS_KEY = "dh_local_posts";
const SEVERITY_LABEL: Record<string, string> = { high: "高优先级", warning: "需关注", info: "提示", };
const UPDATE_EVENT_TYPES = new Set([ "drawer.file_published", "asset.updated", "asset.promoted", "wiki.updated", "lineage.source_changed", ]);
export function drawerNameMap(drawers: Array<{ id: string; name: string }>): Record<string, string> {
  const map: Record<string, string> = {};
  for (const drawer of drawers) map[drawer.id] = drawer.name;
  return map;
}
export function notificationToEntries(
  items: NotificationInboxItem[] | undefined,
  drawerNames: Record<string, string>,
): WorkspaceFeedEntry[] {
  return (items || []).map((item) => {
    const drawerId = item.payload_json?.drawer_id || null;
    const label = eventTypeLabel(item.event_type);
    const isUpdate = UPDATE_EVENT_TYPES.has(item.event_type);
    return {
      id: `notification:${item.id}`,
      kind: "notification",
      title: item.event_type === "lineage.source_changed" ? "原始资料已更新" : label,
      body: item.payload_json?.summary || label,
      sourceLabel: isUpdate ? "抽屉更新流" : "实时通知",
      drawerId,
      drawerName: drawerId ? (drawerNames[drawerId] ?? null) : null,
      createdAt: item.created_at,
      severity: item.payload_json?.urgency === "high" ? "high" : "info",
      notification: item,
    };
  });
}
export function governanceToEntries(
  items: GovernanceHistoryItem[] | undefined,
  options: { wikiOnly?: boolean } = {},
): WorkspaceFeedEntry[] {
  return (items || []) .filter((item) => (options.wikiOnly ? item.target_type === "wiki_revision" : true))
    .map((item) => ({
      id: `governance:${item.id}`,
      kind: "governance",
      title: `${item.status_label || "治理动态"} · ${item.target_title || "未命名内容"}`,
      body: [item.actor_name, item.drawer_name, item.note].filter(Boolean).join(" · "),
      sourceLabel: item.target_type === "wiki_revision" ? "Wiki 候选" : "治理动态",
      drawerName: item.drawer_name || null,
      createdAt: item.occurred_at,
      severity: "info",
    }));
}
export function insightToEntries(runs: InsightRun[] | undefined): WorkspaceFeedEntry[] {
  return (runs || []) .filter((run) => run.finding_summary && run.status !== "error" && run.status !== "silent" && run.severity !== "none")
    .map((run) => ({
      id: `insight:${run.id}`,
      kind: "insight",
      title: `主动洞察 · ${SEVERITY_LABEL[run.severity] || "发现"}`,
      body: run.finding_summary,
      sourceLabel: "主动洞察巡检",
      drawerId: run.drawer_id || null,
      createdAt: run.created_at,
      severity: run.severity,
    }));
}
export function localPostsToEntries(
  posts: LocalWorkspacePost[] | undefined,
  scope: LocalWorkspacePost["scope"],
): WorkspaceFeedEntry[] {
  return (posts || []) .filter((post) => post.scope === scope)
    .map((post) => ({
      id: `draft:${post.id}`,
      kind: "draft",
      title: post.title,
      body: post.body,
      sourceLabel: `本地草稿 · 发布接口待接入${post.author ? ` · ${post.author}` : ""}`,
      createdAt: post.createdAt,
      local: true,
    }));
}
export function sortFeedEntries(entries: WorkspaceFeedEntry[]): WorkspaceFeedEntry[] {
  return [...entries].sort((a, b) => {
    const at = a.createdAt ? Date.parse(a.createdAt) : Number.NaN;
    const bt = b.createdAt ? Date.parse(b.createdAt) : Number.NaN;
    if (Number.isNaN(at) && Number.isNaN(bt)) return 0;
    if (Number.isNaN(at)) return 1;
    if (Number.isNaN(bt)) return -1;
    return bt - at;
  });
}
/* localStorage 读写只能在浏览器事件 / useEffect 中调用，SSR 首帧禁止触碰 window */
export function readLocalPosts(): LocalWorkspacePost[] {
  try {
    const raw = window.localStorage.getItem(LOCAL_POSTS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is LocalWorkspacePost =>
        Boolean(item) &&
        typeof (item as LocalWorkspacePost).id === "string" &&
        ((item as LocalWorkspacePost).scope === "idea" || (item as LocalWorkspacePost).scope === "feed") &&
        typeof (item as LocalWorkspacePost).title === "string" &&
        typeof (item as LocalWorkspacePost).body === "string" &&
        typeof (item as LocalWorkspacePost).createdAt === "string",
    );
  } catch {
    return [];
  }
}
export function writeLocalPosts(posts: LocalWorkspacePost[]): void {
  try {
    window.localStorage.setItem(LOCAL_POSTS_KEY, JSON.stringify(posts.slice(0, 50)));
  } catch {
    /* 存储不可用时静默降级，不阻断发布 */
  }
}
export function createLocalPost(input: {
  scope: "idea" | "feed";
  title: string;
  body: string;
  author: string;
}): LocalWorkspacePost {
  const post: LocalWorkspacePost = {
    id: `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
    scope: input.scope,
    title: input.title.trim(),
    body: input.body.trim(),
    author: input.author,
    createdAt: new Date().toISOString(),
  };
  writeLocalPosts([post, ...readLocalPosts()]);
  return post;
}
