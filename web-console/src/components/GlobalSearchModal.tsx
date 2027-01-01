"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, FileText, MessageSquare, RefreshCw, Search } from "lucide-react";
import { Modal, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { RecentChatSession, SearchHit } from "@/lib/types";

/** 全局搜索弹窗：居中浮层，不切换页面；默认显示「最近聊天」记忆，输入关键词同时搜最近聊天与文件/知识页。 */
export function GlobalSearchModal({
  token,
  onClose,
  onOpenSession,
  onOpenDrawer,
}: {
  token: string;
  onClose: () => void;
  onOpenSession: (sessionId: string) => void;
  onOpenDrawer: (drawerId: string) => void;
}) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<RecentChatSession[] | null>(null);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [hitsLoading, setHitsLoading] = useState(false);
  const [searchedQuery, setSearchedQuery] = useState("");
  const [searchError, setSearchError] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => { inputRef.current?.focus(); }, []);

  const loadRecent = useCallback(() => {
    let cancelled = false;
    setRecentError(null);
    setRecent(null);
    api.listRecentChatSessions(token, 8).then((rows) => {
      if (!cancelled) setRecent(Array.isArray(rows) ? rows : []);
    }).catch((err) => {
      if (cancelled) return;
      setRecent([]);
      setRecentError(err instanceof Error ? err.message : "最近聊天读取失败");
    });
    return () => { cancelled = true; };
  }, [token]);

  useEffect(() => loadRecent(), [loadRecent]);

  const q = query.trim();
  useEffect(() => {
    if (!q) {
      setHits([]); setHitsLoading(false); setSearchedQuery(""); setSearchError(null);
      return;
    }
    let cancelled = false;
    setHitsLoading(true); setSearchError(null);
    const timer = window.setTimeout(() => {
      api.federatedSearch(token, q, null).then((res) => {
        if (cancelled) return;
        setHits(Array.isArray(res?.hits) ? res.hits : []);
        setSearchedQuery(q);
      }).catch((err) => {
        if (cancelled) return;
        setHits([]);
        setSearchError(err instanceof Error ? err.message : "检索失败，请稍后重试");
        setSearchedQuery(q);
      }).finally(() => {
        if (!cancelled) setHitsLoading(false);
      });
    }, 260);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [q, token]);

  const recentMatches = useMemo(() => {
    const source = recent || [];
    if (!q) return source;
    const kw = q.toLowerCase();
    return source.filter((row) => `${row.title} ${row.preview || ""}`.toLowerCase().includes(kw)).slice(0, 4);
  }, [q, recent]);
  const visibleHits = useMemo(() => (q ? hits.slice(0, 6) : []), [q, hits]);

  const actions = useMemo<Array<{ key: string; run: () => void }>>(() => [
    ...recentMatches.map((row) => ({ key: `recent:${row.id}`, run: () => onOpenSession(row.id) })),
    ...(q ? visibleHits.map((hit, idx) => ({ key: `hit:${idx}`, run: () => onOpenDrawer(hit.drawer_id) })) : []),
  ], [recentMatches, visibleHits, q, onOpenSession, onOpenDrawer]);

  useEffect(() => { setActiveIndex(0); }, [q, recent, hits]);

  const recentOffset = recentMatches.length;
  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setActiveIndex((idx) => (actions.length ? (idx + 1) % actions.length : 0)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActiveIndex((idx) => (actions.length ? (idx - 1 + actions.length) % actions.length : 0)); }
    else if (e.key === "Enter") { e.preventDefault(); actions[activeIndex]?.run(); }
  };

  const rowCls = (active: boolean) => cn("flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition-colors", active ? "bg-[#f3f4f5]" : "hover:bg-[#f3f4f5]");
  const iconCls = "flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-[var(--line-soft)] bg-[#f3f4f5] text-[#3a3a3c]";

  return (
    <Modal onClose={onClose} label="全局搜索" className="w-full max-w-[600px] overflow-hidden p-0">
      <div className="flex items-center gap-3 border-b border-[var(--line-soft)] px-5 py-4">
        <Search className="h-[18px] w-[18px] shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />
        <input
          ref={inputRef}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={handleInputKeyDown}
          aria-label="全局搜索"
          placeholder="搜索文件、知识页，或找最近聊过什么"
          className="min-w-0 flex-1 bg-transparent text-[15px] leading-6 text-[var(--ink-primary)] outline-none"
        />
        <button type="button" onClick={onClose} aria-label="关闭搜索" className="ui-chip ui-press shrink-0 cursor-pointer border-0">ESC</button>
      </div>

      <div className="max-h-[min(62vh,460px)] overflow-y-auto p-2">
        {!q ? (
          <div role="region" aria-label="最近聊天">
            <SectionLabel right={recent === null ? "读取中…" : recent.length ? `${recent.length} 条` : undefined}>最近聊天</SectionLabel>
            {recent === null && <RowSkeletons />}
            {recent !== null && recentError && (
              <div className="flex items-center justify-between gap-3 px-3 py-3 text-xs text-[var(--ink-tertiary)]">
                <span>{recentError}</span>
                <button type="button" onClick={() => loadRecent()} className="inline-flex items-center gap-1 font-medium text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]">
                  <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />重试
                </button>
              </div>
            )}
            {recent !== null && !recentError && recent.length === 0 && (
              <div className="px-3 py-8 text-center text-xs leading-5 text-[var(--ink-tertiary)]">还没有聊过天<br />去「对话」问第一个问题，这里会记住最近的会话</div>
            )}
            {recentMatches.map((row, idx) => (
              <button key={row.id} type="button" onMouseEnter={() => setActiveIndex(idx)} onClick={() => onOpenSession(row.id)} className={rowCls(activeIndex === idx)}>
                <span className={iconCls}><MessageSquare className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></span>
                <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                  <span className="truncate text-[13.5px] font-semibold text-[var(--ink-primary)]">{row.title}</span>
                  <span className="truncate text-[11.5px] text-[var(--ink-tertiary)]">{row.preview}</span>
                </span>
                <span className="shrink-0 self-start pt-0.5 text-[11px] text-[var(--ink-tertiary)]">{formatRelativeTime(row.updated_at)}</span>
              </button>
            ))}
          </div>
        ) : (
          <>
            <div role="region" aria-label="最近聊天匹配">
              <SectionLabel>最近聊天</SectionLabel>
              {recent === null ? <RowSkeletons /> : recentMatches.length === 0 ? (
                <p className="px-3 pb-2 pt-1 text-xs text-[var(--ink-tertiary)]">最近聊天里没有匹配「{q}」的会话</p>
              ) : recentMatches.map((row, idx) => (
                <button key={row.id} type="button" onMouseEnter={() => setActiveIndex(idx)} onClick={() => onOpenSession(row.id)} className={rowCls(activeIndex === idx)}>
                  <span className={iconCls}><MessageSquare className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /></span>
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="truncate text-[13.5px] font-semibold text-[var(--ink-primary)]">{row.title}</span>
                    <span className="truncate text-[11.5px] text-[var(--ink-tertiary)]">{row.preview}</span>
                  </span>
                  <span className="shrink-0 self-start pt-0.5 text-[11px] text-[var(--ink-tertiary)]">{formatRelativeTime(row.updated_at)}</span>
                </button>
              ))}
            </div>
            <div role="region" aria-label="文件与知识页结果" className="mt-1 border-t border-[var(--line-soft)] pt-1">
              <SectionLabel right={hitsLoading ? "搜索中…" : searchedQuery === q ? `${hits.length} 条` : undefined}>文件与知识</SectionLabel>
              {hitsLoading ? <RowSkeletons /> : searchError ? (
                <p className="px-3 pb-2 pt-1 text-xs text-[var(--ink-tertiary)]">{searchError}</p>
              ) : searchedQuery === q && visibleHits.length === 0 ? (
                <p className="px-3 pb-3 pt-1 text-xs text-[var(--ink-tertiary)]">没有找到匹配的文件或知识页，换个关键词试试</p>
              ) : visibleHits.map((hit, idx) => {
                const actionIdx = recentOffset + idx;
                return (
                  <button key={`${hit.hit_type}-${hit.asset_id || hit.wiki_page_id || idx}`} type="button" onMouseEnter={() => setActiveIndex(actionIdx)} onClick={() => onOpenDrawer(hit.drawer_id)} className={rowCls(activeIndex === actionIdx)}>
                    <span className={iconCls}>
                      {hit.hit_type === "wiki_page"
                        ? <BookOpen className="h-3.5 w-3.5 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" />
                        : <FileText className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />}
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <span className="flex min-w-0 items-center gap-2">
                        <span className="truncate text-[13.5px] font-semibold text-[var(--ink-primary)]">{hit.title}</span>
                        <span className="ui-chip shrink-0">{hit.drawer_name}</span>
                      </span>
                      <span className="truncate text-[11.5px] text-[var(--ink-tertiary)]">{hit.excerpt}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          </>
        )}
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-[var(--line-soft)] bg-[#fcfcfc] px-5 py-2.5 text-[11px] text-[var(--ink-tertiary)]">
        <span>输入关键词，同时搜文件与知识页</span>
        <span className="hidden shrink-0 sm:inline">↑↓ 选择 · ↵ 打开 · ESC 关闭</span>
      </div>
    </Modal>
  );
}

function SectionLabel({ children, right }: { children: React.ReactNode; right?: string }) {
  return (
    <div className="flex items-center justify-between px-3 pb-1 pt-2">
      <span className="text-[11px] font-semibold tracking-wide text-[var(--ink-tertiary)]">{children}</span>
      {right && <span className="text-[11px] text-[var(--ink-tertiary)]">{right}</span>}
    </div>
  );
}

function RowSkeletons() {
  return (
    <div aria-hidden="true" className="space-y-1 p-1">
      {[0, 1, 2].map((i) => (
        <div key={i} className="flex items-center gap-3 px-2 py-2.5">
          <span className="h-8 w-8 shrink-0 animate-pulse rounded-full bg-[#f3f4f5]" />
          <span className="flex flex-1 flex-col gap-1.5">
            <span className="h-3 w-1/3 animate-pulse rounded bg-[#f3f4f5]" />
            <span className="h-2.5 w-3/4 animate-pulse rounded bg-[#f3f4f5]" />
          </span>
        </div>
      ))}
    </div>
  );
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
