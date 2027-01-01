"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Archive, Ellipsis, Pencil, Plus, RefreshCw, Search, Trash2, X } from "lucide-react";
import { AiMark, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { ChatAssistantTag, ChatSession, RecentChatSession } from "@/lib/types";

const TILE_CLS: Record<ChatAssistantTag["kind"], string> = {
  builtin: "bg-[#f1f2f4] text-[#515154]",
  mount: "bg-[rgba(0,113,227,0.10)] text-[#0062c4]",
  biz: "bg-[rgba(255,159,10,0.16)] text-[#8a5200]",
};
const TAG_CLS: Record<ChatAssistantTag["kind"], string> = {
  builtin: "bg-black/[0.055] text-[#515154]",
  mount: "bg-[rgba(0,113,227,0.10)] text-[#0062c4]",
  biz: "bg-[rgba(255,159,10,0.16)] text-[#8a5200]",
};

export interface ChatHistoryPanelProps {
  token: string;
  open: boolean;
  triggerRef?: React.RefObject<HTMLButtonElement | null>;
  onClose: () => void;
  onSelectSession: (sessionId: string) => void;
  onNewChat: () => void;
  /** 已归档会话区域：由 ChatPanel 复用 SessionItem 渲染（重命名 / 恢复 / 删除）。 */
  archivedSlot?: React.ReactNode;
  activeSessionTitle?: string | null;
  onRenameActive?: (title: string) => void;
  onArchiveActive?: () => void;
  onDeleteActive?: () => void;
}

function assistantBadge(row: ChatSession): ChatAssistantTag {
  if (row.assistant?.name) return row.assistant;
  if (row.mount_id) return { kind: "mount", name: "我的助手" };
  if (row.module_agent_id) return { kind: "biz", name: "业务 Agent" };
  return { kind: "builtin", name: "快问" };
}

/**
 * 聊天记录悬浮面板（贴输入框左上角上方悬浮）：
 * 默认展示最近 10 条会话（跨快问 / 我的助手 / 业务 Agent，每条带所属助手 tag），
 * 输入关键词搜索本人会话标题与可见消息，点击结果回到原会话继续聊。
 */
export function ChatHistoryPanel({
  token, open, triggerRef, onClose, onSelectSession, onNewChat, archivedSlot,
  activeSessionTitle, onRenameActive, onArchiveActive, onDeleteActive,
}: ChatHistoryPanelProps) {
  const panelRef = useRef<HTMLDivElement | null>(null), inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<RecentChatSession[] | null>(null);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [results, setResults] = useState<RecentChatSession[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [searchTick, setSearchTick] = useState(0);
  const [activeIndex, setActiveIndex] = useState(0);
  const [menuOpen, setMenuOpen] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [renameValue, setRenameValue] = useState("");

  const reloadRecent = useCallback(() => {
    if (!token) return () => {};
    let cancelled = false;
    setRecent(null); setRecentError(null);
    api.listRecentChatSessions(token, 10).then((rows) => {
      if (!cancelled) setRecent(Array.isArray(rows) ? rows : []);
    }).catch((err) => {
      if (cancelled) return;
      setRecent([]);
      setRecentError(err instanceof Error ? err.message : "最近聊天读取失败");
    });
    return () => { cancelled = true; };
  }, [token]);

  useEffect(() => {
    if (!open) return;
    setQuery(""); setResults(null); setSearchError(null); setSearching(false);
    setMenuOpen(false); setShowArchived(false); setRenaming(false); setActiveIndex(0);
    const cancel = reloadRecent();
    const timer = window.setTimeout(() => inputRef.current?.focus(), 30);
    return () => { cancel(); window.clearTimeout(timer); };
  }, [open, reloadRecent]);

  const q = query.trim();
  useEffect(() => {
    if (!open || !q) { setResults(null); setSearching(false); setSearchError(null); return; }
    let cancelled = false;
    setSearching(true); setSearchError(null);
    const timer = window.setTimeout(() => {
      api.searchChatSessions(token, q, 10).then((rows) => {
        if (!cancelled) setResults(Array.isArray(rows) ? rows : []);
      }).catch((err) => {
        if (cancelled) return;
        setResults([]);
        setSearchError(err instanceof Error ? err.message : "搜索会话失败，请稍后重试");
      }).finally(() => { if (!cancelled) setSearching(false); });
    }, 220);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [open, q, token, searchTick]);

  useEffect(() => { setActiveIndex(0); }, [q, recent, results, showArchived]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (panelRef.current?.contains(target) || triggerRef?.current?.contains(target)) return;
      onClose();
    };
    document.addEventListener("pointerdown", onDown);
    return () => document.removeEventListener("pointerdown", onDown);
  }, [open, onClose, triggerRef]);

  if (!open) return null;

  const items: RecentChatSession[] = q ? (results || []) : (recent || []);
  const loading = showArchived ? false : q ? (searching && results === null) : recent === null;
  const error = showArchived ? null : q ? searchError : recentError;
  const hasArchivedActions = Boolean(activeSessionTitle && (onRenameActive || onArchiveActive || onDeleteActive));

  const commitRename = () => {
    const next = renameValue.trim();
    if (next && next !== (activeSessionTitle || "")) onRenameActive?.(next);
    setRenaming(false);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); setMenuOpen(false); onClose(); return; }
    if (showArchived || renaming) return;
    if (e.key === "ArrowDown") { e.preventDefault(); setActiveIndex((idx) => (items.length ? (idx + 1) % items.length : 0)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIndex((idx) => (items.length ? (idx - 1 + items.length) % items.length : 0)); }
    else if (e.key === "Enter") {
      e.preventDefault();
      const row = items[activeIndex];
      if (row) onSelectSession(row.id);
    }
  };

  return (
    <div
      ref={panelRef}
      role="dialog"
      aria-label="聊天记录"
      className="ui-enter-scale absolute bottom-[calc(100%+8px)] left-2 right-2 z-30 overflow-hidden rounded-[18px] border border-black/[0.08] bg-white shadow-[0_18px_48px_-16px_rgba(17,17,18,0.24),0_2px_8px_rgba(17,17,18,0.06)] sm:left-[4px] sm:right-auto sm:w-[392px]"
    >
      <div className="flex h-[46px] items-center gap-2.5 border-b border-black/[0.06] pl-3.5 pr-2">
        <Search className="h-4 w-4 shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={handleKeyDown}
          aria-label="搜索会话"
          placeholder="搜索会话"
          className="min-w-0 flex-1 bg-transparent text-sm text-[var(--ink-primary)] outline-none placeholder:text-[var(--ink-quaternary)]"
        />
        {query && (
          <button type="button" aria-label="清空搜索" onClick={() => { setQuery(""); inputRef.current?.focus(); }} className="inline-flex h-[30px] w-[30px] shrink-0 items-center justify-center rounded-full text-[var(--ink-tertiary)] transition hover:bg-black/[0.05] hover:text-[var(--ink-primary)]">
            <X className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
          </button>
        )}
        <button type="button" aria-label="更多" aria-haspopup="menu" aria-expanded={menuOpen} onClick={() => setMenuOpen((v) => !v)} className="ui-icon-btn h-[30px] w-[30px] shrink-0 text-[var(--ink-tertiary)]">
          <Ellipsis className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
        </button>
      </div>

      {menuOpen && (
        <div role="menu" aria-label="聊天记录选项" className="ui-menu absolute right-2 top-[44px] z-30 w-48 p-1.5 text-xs">
          <button type="button" role="menuitem" onClick={() => { setShowArchived((v) => !v); setMenuOpen(false); }} className="ui-menu-item text-xs">
            <Archive className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            <span className="flex-1">{showArchived ? "返回最近聊天" : "显示已归档的聊天"}</span>
          </button>
          {!showArchived && hasArchivedActions && <div className="my-1 h-px bg-[var(--line-soft)]" />}
          {!showArchived && onRenameActive && activeSessionTitle && (
            <button type="button" role="menuitem" onClick={() => { setRenameValue(activeSessionTitle); setRenaming(true); setMenuOpen(false); }} className="ui-menu-item text-xs">
              <Pencil className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />重命名当前会话
            </button>
          )}
          {!showArchived && onArchiveActive && activeSessionTitle && (
            <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); onArchiveActive(); }} className="ui-menu-item text-xs">
              <Archive className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />归档当前会话
            </button>
          )}
          {!showArchived && onDeleteActive && activeSessionTitle && (
            <button type="button" role="menuitem" onClick={() => { setMenuOpen(false); onDeleteActive(); }} className="ui-menu-item text-xs text-rose-600 hover:bg-rose-50">
              <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />删除当前会话
            </button>
          )}
        </div>
      )}

      <div className="max-h-[min(52vh,440px)] overflow-y-auto px-1.5 pb-0.5 pt-1">
        {showArchived ? (
          <>
            <SectionLabel>已归档</SectionLabel>
            {archivedSlot || <p className="px-2.5 py-6 text-center text-xs leading-5 text-[var(--ink-tertiary)]">当前没有已归档的会话</p>}
          </>
        ) : (
          <>
            {renaming && (
              <div className="mb-1 flex items-center gap-1.5 border-b border-[var(--line-soft)] px-2 py-2">
                <input
                  autoFocus
                  value={renameValue}
                  maxLength={60}
                  aria-label="重命名当前会话"
                  onChange={(e) => setRenameValue(e.target.value)}
                  onKeyDown={(e) => { if (e.key === "Enter") commitRename(); if (e.key === "Escape") setRenaming(false); }}
                  className="min-w-0 flex-1 rounded-lg border border-[var(--brand)] bg-white px-2 py-1 text-xs outline-none"
                />
                <button type="button" aria-label="保存名称" onClick={commitRename} className="ui-chip shrink-0 cursor-pointer border-0">保存</button>
              </div>
            )}
            <SectionLabel right={loading ? "读取中…" : q && searching ? "搜索中…" : `${items.length} 条`}>{q ? "搜索结果" : "最近聊天"}</SectionLabel>
            {loading && <RowSkeletons />}
            {!loading && error && (
              <div className="flex items-center justify-between gap-3 px-2.5 py-3 text-xs text-[var(--ink-tertiary)]">
                <span>{error}</span>
                <button type="button" onClick={() => (q ? setSearchTick((n) => n + 1) : reloadRecent())} className="inline-flex shrink-0 items-center gap-1 font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
                  <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />重试
                </button>
              </div>
            )}
            {!loading && !error && items.length === 0 && (
              <div className="px-4 py-7 text-center text-xs leading-5 text-[var(--ink-tertiary)]">
                {q ? <>没有找到匹配「{q}」的会话</> : <>还没有聊过天<br />去问第一个问题，这里会记住最近的会话</>}
              </div>
            )}
            {!loading && !error && (
              <div role="listbox" aria-label="会话列表">
                {items.map((row, idx) => (
                  <HistoryRow key={row.id} row={row} keyword={q} active={activeIndex === idx}
                    onHover={() => setActiveIndex(idx)} onSelect={() => onSelectSession(row.id)} />
                ))}
              </div>
            )}
          </>
        )}
      </div>

      <div className="mt-0.5 border-t border-black/[0.06] px-1.5 py-0.5">
        <button type="button" onClick={onNewChat} className="flex h-[34px] w-full items-center gap-2.5 rounded-[10px] px-2.5 text-left text-[13px] font-medium text-[var(--ink-primary)] transition-colors hover:bg-black/[0.04]">
          <Plus className="h-[15px] w-[15px] text-[#6e6e73]" strokeWidth={1.75} aria-hidden="true" />新对话
        </button>
      </div>
      <div className="flex items-center justify-between px-3.5 pb-[7px] pt-0.5 text-[11px] text-[var(--ink-tertiary)]">
        <span>↑↓ 选择 · ↵ 打开</span><span>ESC 关闭</span>
      </div>
    </div>
  );
}

function HistoryRow({ row, keyword, active, onHover, onSelect }: {
  row: RecentChatSession; keyword: string; active: boolean; onHover: () => void; onSelect: () => void;
}) {
  const badge = assistantBadge(row);
  return (
    <button
      type="button"
      role="option"
      aria-selected={active}
      onMouseEnter={onHover}
      onClick={onSelect}
      className={cn("flex w-full items-center gap-2.5 rounded-xl px-2.5 py-1.5 text-left transition-colors", active ? "bg-[#f3f4f5]" : "hover:bg-[#f3f4f5]")}
    >
      <span className={cn("flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-lg", TILE_CLS[badge.kind])}>
        <AiMark className="h-[13px] w-[13px]" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2">
          <span className="min-w-0 flex-1 truncate text-[13px] font-semibold leading-[17px] text-[var(--ink-primary)]">{highlightText(row.title || "新对话", keyword)}</span>
          <span className="shrink-0 text-[11px] leading-[17px] text-[var(--ink-tertiary)]">{formatRelativeTime(row.updated_at)}</span>
        </span>
        <span className="mt-0.5 flex items-center gap-1.5">
          <span className={cn("inline-flex h-[17px] max-w-[132px] shrink-0 items-center overflow-hidden text-ellipsis whitespace-nowrap rounded-full px-1.5 text-[10.5px] font-semibold leading-[17px]", TAG_CLS[badge.kind])}>{badge.name}</span>
          <span className="min-w-0 flex-1 truncate text-[11.5px] leading-[17px] text-[var(--ink-tertiary)]">{highlightText(row.preview || "", keyword)}</span>
        </span>
      </span>
    </button>
  );
}

function SectionLabel({ children, right }: { children: React.ReactNode; right?: string }) {
  return (
    <div className="flex items-center justify-between px-2.5 pb-1 pt-1.5">
      <span className="text-[11px] font-semibold tracking-[0.02em] text-[var(--ink-tertiary)]">{children}</span>
      {right && <span className="text-[11px] font-medium text-[var(--ink-tertiary)]">{right}</span>}
    </div>
  );
}

function RowSkeletons() {
  return (
    <div aria-hidden="true" className="space-y-1 p-1">
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex items-center gap-2.5 px-2 py-2">
          <span className="h-[26px] w-[26px] shrink-0 animate-pulse rounded-lg bg-[#f3f4f5]" />
          <span className="flex flex-1 flex-col gap-1.5">
            <span className="h-3 w-1/3 animate-pulse rounded bg-[#f3f4f5]" />
            <span className="h-2.5 w-3/4 animate-pulse rounded bg-[#f3f4f5]" />
          </span>
        </div>
      ))}
    </div>
  );
}

/** 关键词高亮：以 React 节点分段返回，不注入原始 HTML。 */
export function highlightText(text: string, keyword: string): React.ReactNode {
  const q = keyword.trim();
  if (!q || !text) return text;
  const lower = text.toLowerCase(), k = q.toLowerCase();
  const parts: React.ReactNode[] = [];
  let from = 0, idx = lower.indexOf(k);
  while (idx >= 0) {
    if (idx > from) parts.push(text.slice(from, idx));
    parts.push(<mark key={`${idx}-${parts.length}`} className="rounded-[3px] bg-[rgba(0,113,227,0.13)] px-px font-bold text-[#005bb9]">{text.slice(idx, idx + k.length)}</mark>);
    from = idx + k.length;
    idx = lower.indexOf(k, from);
  }
  if (from < text.length) parts.push(text.slice(from));
  return parts;
}

/** 会话时间显示：今天 HH:mm / 昨天 HH:mm / MM-DD / YYYY-MM-DD。 */
export function formatRelativeTime(iso?: string | null, now: Date = new Date()): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const startOfDay = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const diffDays = Math.round((startOfDay(now) - startOfDay(d)) / 86400000);
  const hhmm = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  if (diffDays <= 0) return `今天 ${hhmm}`;
  if (diffDays === 1) return `昨天 ${hhmm}`;
  const mmdd = `${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  return d.getFullYear() === now.getFullYear() ? mmdd : `${d.getFullYear()}-${mmdd}`;
}
