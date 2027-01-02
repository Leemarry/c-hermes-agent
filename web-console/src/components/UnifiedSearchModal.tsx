"use client";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { ClipboardCheck, FileText, FolderKanban, MessageSquare, Search, UserRound, X } from "lucide-react";
import { Badge, cn } from "@/components/ui";
import { highlightText } from "@/components/chat/ChatHistoryPanel";
import { api } from "@/lib/api";
import type {
  UnifiedSearchChatHit,
  UnifiedSearchCollabHit,
  UnifiedSearchFileHit,
  UnifiedSearchMemberHit,
  UnifiedSearchResponse,
  UnifiedSearchTodoHit,
} from "@/lib/types";

type SearchGroupKey = "all" | "files" | "collab" | "chats" | "todos" | "members";

type FlattenedItem =
  | { group: "files"; key: string; item: UnifiedSearchFileHit }
  | { group: "collab"; key: string; item: UnifiedSearchCollabHit }
  | { group: "chats"; key: string; item: UnifiedSearchChatHit }
  | { group: "todos"; key: string; item: UnifiedSearchTodoHit }
  | { group: "members"; key: string; item: UnifiedSearchMemberHit };

export interface UnifiedSearchModalProps {
  token: string;
  open: boolean;
  onClose: () => void;
  onJumpFile: (hit: UnifiedSearchFileHit) => void;
  onJumpCollab: (hit: UnifiedSearchCollabHit) => void;
  onJumpChat: (hit: UnifiedSearchChatHit) => void;
  onJumpTodo: (hit: UnifiedSearchTodoHit) => void;
  onOpenChatHistory?: () => void;
}

const GROUP_TABS: ReadonlyArray<{ key: SearchGroupKey; label: string }> = [
  { key: "all", label: "全部" },
  { key: "files", label: "文件" },
  { key: "collab", label: "协作" },
  { key: "chats", label: "对话" },
  { key: "todos", label: "待办" },
  { key: "members", label: "成员" },
];

export function UnifiedSearchModal({
  token,
  open,
  onClose,
  onJumpFile,
  onJumpCollab,
  onJumpChat,
  onJumpTodo,
  onOpenChatHistory,
}: UnifiedSearchModalProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [group, setGroup] = useState<SearchGroupKey>("all");
  const [data, setData] = useState<UnifiedSearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    if (!open) return;
    setQuery("");
    setGroup("all");
    setData(null);
    setError(null);
    setActiveIndex(0);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 20);
    return () => window.clearTimeout(timer);
  }, [open]);

  const trimmed = query.trim();
  useEffect(() => {
    if (!open || !trimmed || !token) {
      setData(null);
      setLoading(false);
      setError(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    const timer = window.setTimeout(() => {
      api.unifiedSearch(token, trimmed, { limit_per_group: 6 })
        .then((res) => { if (!cancelled) setData(res); })
        .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : "统一搜索失败，请稍后重试"); })
        .finally(() => { if (!cancelled) setLoading(false); });
    }, 180);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [open, trimmed, token]);

  const flatItems = useMemo<FlattenedItem[]>(() => {
    if (!data) return [];
    const list: FlattenedItem[] = [];
    if (group === "all" || group === "files") {
      for (const item of data.groups.files) list.push({ group: "files", key: `f:${item.kind}:${item.id}`, item });
    }
    if (group === "all" || group === "collab") {
      for (const item of data.groups.collab) list.push({ group: "collab", key: `c:${item.kind}:${item.id}`, item });
    }
    if (group === "all" || group === "chats") {
      for (const item of data.groups.chats) list.push({ group: "chats", key: `h:${item.session_id}`, item });
    }
    if (group === "all" || group === "todos") {
      for (const item of data.groups.todos) list.push({ group: "todos", key: `t:${item.kind}:${item.id}`, item });
    }
    if (group === "all" || group === "members") {
      for (const item of data.groups.members) list.push({ group: "members", key: `m:${item.user_id}`, item });
    }
    return list;
  }, [data, group]);

  useEffect(() => { setActiveIndex(0); }, [trimmed, group, flatItems.length]);

  if (!open) return null;

  const activate = (entry: FlattenedItem) => {
    if (entry.group === "files") { onClose(); onJumpFile(entry.item); return; }
    if (entry.group === "collab") { onClose(); onJumpCollab(entry.item); return; }
    if (entry.group === "chats") { onClose(); onJumpChat(entry.item); return; }
    if (entry.group === "todos") { onClose(); onJumpTodo(entry.item); return; }
    onClose();
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") { e.preventDefault(); onClose(); return; }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((idx) => (flatItems.length ? (idx + 1) % flatItems.length : 0));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((idx) => (flatItems.length ? (idx - 1 + flatItems.length) % flatItems.length : 0));
    } else if (e.key === "Enter" && flatItems[activeIndex]) {
      e.preventDefault();
      activate(flatItems[activeIndex]);
    }
  };

  const countFor = (k: SearchGroupKey) => {
    if (!data) return null;
    if (k === "all") return data.total;
    return data.counts[k];
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 px-4 pt-[10vh] backdrop-blur-[2px]"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="全站统一搜索"
        className="w-full max-w-2xl overflow-hidden rounded-[20px] border border-black/[0.08] bg-white shadow-[0_24px_64px_-16px_rgba(17,17,18,0.28)]"
      >
        <div className="flex h-[52px] items-center gap-2.5 border-b border-black/[0.06] px-4">
          <Search className="h-4 w-4 shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />
          <input
            ref={inputRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={handleKeyDown}
            aria-label="全站搜索关键词"
            placeholder="搜索文件、协作项目/任务、历史对话、待办与成员…"
            className="min-w-0 flex-1 bg-transparent text-sm text-[var(--ink-primary)] outline-none placeholder:text-[var(--ink-quaternary)]"
          />
          {query && (
            <button type="button" aria-label="清空搜索" onClick={() => { setQuery(""); inputRef.current?.focus(); }} className="inline-flex h-7 w-7 items-center justify-center rounded-full text-[var(--ink-tertiary)] hover:bg-black/[0.05]">
              <X className="h-3.5 w-3.5" strokeWidth={1.75} />
            </button>
          )}
          <button type="button" aria-label="关闭全站搜索" onClick={onClose} className="rounded-lg border border-black/[0.08] px-2 py-0.5 text-[11px] text-[var(--ink-tertiary)] hover:bg-black/[0.04]">
            ESC
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 border-b border-black/[0.06] bg-[#fafafa] px-4 py-2">
          {GROUP_TABS.map((tab) => {
            const cnt = countFor(tab.key);
            return (
              <button
                key={tab.key}
                type="button"
                onClick={() => setGroup(tab.key)}
                className={cn(
                  "rounded-full px-2.5 py-1 text-xs font-medium transition",
                  group === tab.key
                    ? "bg-[#0071e3]/12 text-[#0062c4]"
                    : "text-[var(--ink-secondary)] hover:bg-black/[0.05]",
                )}
              >
                {tab.label}{cnt !== null ? ` (${cnt})` : ""}
              </button>
            );
          })}
          {onOpenChatHistory && (
            <button
              type="button"
              onClick={() => { onClose(); onOpenChatHistory(); }}
              className="ml-auto text-[11.5px] font-medium text-[#0062c4] hover:underline"
            >
              打开聊天记录面板 →
            </button>
          )}
        </div>

        <div className="max-h-[min(56vh,460px)] overflow-y-auto p-2">
          {!trimmed ? (
            <div className="px-4 py-8 text-center text-xs leading-6 text-[var(--ink-tertiary)]">
              <p className="font-medium text-[var(--ink-secondary)]">一次输入，跨文件、协作项目、个人对话、待办与成员统一检索</p>
              <p className="mt-1">所有结果均受实时 SQL 权限与隐私闸门保护，成员联系方式默认脱敏，点击即可直达。</p>
            </div>
          ) : loading ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--ink-tertiary)]">正在全站权限范围内检索「{trimmed}」…</div>
          ) : error ? (
            <div role="alert" className="rounded-xl bg-red-50 px-3 py-2.5 text-xs text-red-700">{error}</div>
          ) : flatItems.length === 0 ? (
            <div className="px-4 py-8 text-center text-xs text-[var(--ink-tertiary)]">
              没有在当前权限范围内找到匹配「{trimmed}」的内容
            </div>
          ) : (
            <div role="listbox" aria-label="全站搜索结果" className="space-y-1">
              {flatItems.map((entry, idx) => {
                const active = idx === activeIndex;
                return (
                  <button
                    key={entry.key}
                    type="button"
                    role="option"
                    aria-selected={active}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={() => activate(entry)}
                    className={cn(
                      "flex w-full items-start gap-2.5 rounded-xl px-3 py-2 text-left transition",
                      active ? "bg-[#f3f4f5]" : "hover:bg-[#f3f4f5]",
                    )}
                  >
                    <GroupIcon group={entry.group} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="truncate text-[13px] font-semibold text-[var(--ink-primary)]">
                          {highlightText(
                            entry.group === "members" ? `${entry.item.display_name} (@${entry.item.username})` : entry.item.title,
                            trimmed,
                          )}
                        </span>
                        <Badge tone="gray">{entryBadge(entry)}</Badge>
                      </div>
                      <p className="mt-0.5 truncate text-[11.5px] text-[var(--ink-tertiary)]">
                        {highlightText(entrySubtitle(entry), trimmed)}
                      </p>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between border-t border-black/[0.06] bg-[#fafafa] px-4 py-2 text-[11px] text-[var(--ink-tertiary)]">
          <span>↑↓ 选择 · ↵ 直达对应页面</span>
          <span>权限与隐私实时过滤 · Ctrl+K</span>
        </div>
      </div>
    </div>
  );
}

function GroupIcon({ group }: { group: FlattenedItem["group"] }) {
  const cls = "mt-0.5 h-4 w-4 shrink-0 text-[#0071e3]";
  if (group === "files") return <FileText className={cls} strokeWidth={1.75} />;
  if (group === "collab") return <FolderKanban className={cls} strokeWidth={1.75} />;
  if (group === "chats") return <MessageSquare className={cls} strokeWidth={1.75} />;
  if (group === "todos") return <ClipboardCheck className={cls} strokeWidth={1.75} />;
  return <UserRound className={cls} strokeWidth={1.75} />;
}

function entryBadge(entry: FlattenedItem): string {
  if (entry.group === "files") return entry.item.kind === "wiki" ? "Wiki" : "文件";
  if (entry.group === "collab") return entry.item.kind === "project" ? "协作项目" : entry.item.kind === "goal" ? "目标" : "任务";
  if (entry.group === "chats") return entry.item.assistant_name || "对话";
  if (entry.group === "todos") return entry.item.kind === "ai_draft_waiting" ? "AI待确认" : entry.item.kind === "plan_proposal" ? "计划审批" : "派给我";
  return entry.item.department_name || "在职成员";
}

function entrySubtitle(entry: FlattenedItem): string {
  if (entry.group === "files") return `${entry.item.drawer_name}${entry.item.snippet ? ` · ${entry.item.snippet}` : ""}`;
  if (entry.group === "collab") return `${entry.item.drawer_name}${entry.item.snippet ? ` · ${entry.item.snippet}` : ""}`;
  if (entry.group === "chats") return entry.item.snippet || "点击回到该历史会话继续聊";
  if (entry.group === "todos") return `${entry.item.drawer_name} · 状态 ${entry.item.status}`;
  return "联系方式默认脱敏 · 同租户在职同事";
}
