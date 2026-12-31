"use client";
import { useEffect, useRef, useState } from "react";
import { AlertCircle, BookOpen, Download, ExternalLink, FileText, Search, Sparkles, X } from "lucide-react";
import { Badge, Button, Card, EmptyState, Input, Select, Skeleton, btnClass, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { Drawer, SearchHit } from "@/lib/types";
interface Props {
  token: string; accessibleDrawers: Drawer[]; onOpenDrawer: (drawerId: string) => void; /** 从 Rail / 二级栏搜索胶囊跳转过来时递增，用于聚焦搜索框 */ focusNonce?: number;
}
const HIT_LABELS: Record<string, string> = { wiki_page: "LLM Wiki 专题", chunk: "正文/图库 OCR 切片", asset: "文件/图库语义命中", asset_share: "单文件临时分享" };
const EXAMPLE_QUERIES = ["应收账款逾期", "客户拜访纪要", "产品发布会现场"];
export function SearchPanel({ token, accessibleDrawers, onOpenDrawer, focusNonce = 0 }: Props) {
  const toast = useToast();
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [query, setQuery] = useState("");
  const [drawerFilter, setDrawerFilter] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [expandedTerms, setExpandedTerms] = useState<string[]>([]);
  const [searched, setSearched] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (focusNonce > 0) inputRef.current?.focus(); }, [focusNonce]);
  const executeSearch = async (rawQuery: string, filter: string) => {
    const q = rawQuery.trim();
    if (!q || loading) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.federatedSearch(token, q, filter || null);
      setHits(res.hits);
      setExpandedTerms(res.expanded_terms || []);
      setSearched(true);
    } catch (err) {
      const msg = (err as Error).message || "检索失败，请稍后重试";
      setError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };
  return (
    <div className="ui-fade-in space-y-4">
      <div className="space-y-3">
        <form onSubmit={(e) => { e.preventDefault(); void executeSearch(query, drawerFilter); }} className="flex flex-wrap gap-2">
          <div className="relative min-w-[240px] flex-1">
            <Search className="pointer-events-none absolute left-3.5 top-3 h-4 w-4 text-[#8e8e93]" strokeWidth={1.75} />
            <Input ref={inputRef} value={query} onChange={(e) => setQuery(e.target.value)} aria-label="搜索关键词" placeholder="搜索文件、图片和知识页" className="rounded-xl py-2.5 pl-10 pr-9" />
            {query && (
              <button type="button" aria-label="清空搜索关键词" onClick={() => setQuery("")} className="ui-press absolute right-2.5 top-2.5 rounded-md p-1 text-[#8e8e93] transition hover:bg-black/[0.05] hover:text-[#666668]">
                <X className="h-3.5 w-3.5" strokeWidth={1.75} />
              </button>
            )}
          </div>
          <Select value={drawerFilter} onChange={(e) => setDrawerFilter(e.target.value)} aria-label="限定抽屉范围" disabled={loading} className="w-auto max-w-[240px] rounded-xl py-2.5">
            <option value="">全部有权限抽屉</option>
            {accessibleDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
          <Button type="submit" size="lg" loading={loading} disabled={!query.trim()} className="rounded-xl px-6 font-semibold">{loading ? "搜索中…" : "搜索"}</Button>
        </form>
        {!searched && !loading && !error && (
          <div className="flex flex-wrap items-center gap-2 text-xs text-[#8e8e93]">
            <span>试试：</span>
            {EXAMPLE_QUERIES.map((s) => (
              <button key={s} type="button" onClick={() => setQuery(s)} className="ui-press rounded-full bg-[#f3f4f5] px-3 py-1 text-xs text-[#666668] transition-colors hover:bg-[#0071e3]/10 hover:text-[#0062c4]">{s}</button>
            ))}
          </div>
        )}
        {!loading && searched && expandedTerms.length > 0 && (
          <div className="ui-fade-in flex flex-wrap items-center gap-1.5 text-xs text-[#666668]">
            <Sparkles className="h-3.5 w-3.5 text-[#0071e3]" strokeWidth={1.75} />
            <span>也搜了这些相关词：</span>
            {expandedTerms.map((t) => <Badge key={t} tone="purple" className="text-[11px]">{t}</Badge>)}
          </div>
        )}
      </div>
      {error && !loading && (
        <div className="ui-fade-in flex items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          <span className="flex items-center gap-2"><AlertCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} /> {error}</span>
          <Button variant="danger-outline" size="xs" onClick={() => void executeSearch(query, drawerFilter)}>重试</Button>
        </div>
      )}
      {loading ? (
        <Card className="p-5" aria-label="正在检索">
          <div className="mb-4 flex items-center gap-2 text-sm text-[#8e8e93]"><Sparkles className="h-4 w-4 animate-pulse text-[#0071e3]" strokeWidth={1.75} /> 正在搜索…</div>
          <div className="space-y-4">
            {[0, 1, 2].map((i) => (
              <div key={i} className="flex items-start gap-3">
                <Skeleton className="h-10 w-10 shrink-0 rounded-lg" />
                <div className="flex-1 space-y-2"><Skeleton className="h-4 w-1/3" /><Skeleton className="h-3.5 w-full" /><Skeleton className="h-3.5 w-4/5" /></div>
              </div>
            ))}
          </div>
        </Card>
      ) : searched ? (
        <Card className="ui-fade-in p-5">
          <div className="mb-2 text-sm font-medium text-[#666668]">共命中 {hits.length} 条结果<span className="ml-2 text-xs font-normal text-[#8e8e93]">仅展示你在当前权限边界内可访问的内容</span></div>
          {hits.length === 0 ? (
            <EmptyState icon={Search}>未找到匹配结果（请确认对应抽屉文件已上传并触发编译索引）。</EmptyState>
          ) : (
            <div className="divide-y divide-black/[0.05]">
              {hits.map((h, i) => (
                <div key={`${h.hit_type}-${i}`} className="ui-row -mx-2 flex flex-wrap items-start justify-between gap-4 px-2 py-3.5">
                  <div className="flex min-w-0 flex-1 items-start gap-3">
                    <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-lg bg-[#f3f4f5]">
                      {h.hit_type === "wiki_page" ? <BookOpen className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
                        : h.has_thumbnail && h.asset_id ? <img src={api.assetThumbUrl(h)} alt={h.title} className="h-full w-full rounded-lg object-cover" />
                        : <FileText className="h-4 w-4 text-[#666668]" strokeWidth={1.75} />}
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-[#111112]">{h.title}</span>
                        <Badge tone="indigo" className="text-[11px]">{HIT_LABELS[h.hit_type] || h.hit_type}</Badge>
                        <Badge tone="gray" className="text-[11px]">来自：{h.drawer_name}</Badge>
                        {h.origin_uploader_name && <span className="text-[11px] text-[#8e8e93]">源头上传：{h.origin_uploader_name}</span>}
                      </div>
                      <p className="mt-1.5 whitespace-pre-line text-xs leading-relaxed text-[#666668]">{h.excerpt}</p>
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <Button variant="outline" icon={<ExternalLink className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => onOpenDrawer(h.drawer_id)}>进入抽屉</Button>
                    {h.asset_id && h.can_download && (
                      <a href={api.assetDownloadUrl(h) || undefined} target="_blank" rel="noreferrer" className={btnClass("primary-soft", "sm")}>
                        <Download className="h-3.5 w-3.5" strokeWidth={1.75} /> 下载原件
                      </a>
                    )}
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>
      ) : null}
    </div>
  );
}
