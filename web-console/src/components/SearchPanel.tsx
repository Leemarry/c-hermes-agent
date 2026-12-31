"use client";
import React, { useState } from "react";
import { AlertCircle, BookOpen, Download, ExternalLink, FileText, Search, Sparkles, X } from "lucide-react";
import { Badge, Button, Card, EmptyState, Input, Select, Skeleton, btnClass, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { Drawer, SearchHit } from "@/lib/types";
interface Props {
  token: string;
  accessibleDrawers: Drawer[];
  onOpenDrawer: (drawerId: string) => void;
}
const HIT_LABELS: Record<string, string> = {
  wiki_page: "LLM Wiki 专题",
  chunk: "正文/图库 OCR 切片",
  asset: "文件/图库语义命中",
  asset_share: "单文件临时分享",
};
const EXAMPLE_QUERIES = ["应收账款逾期", "客户拜访纪要", "产品发布会现场"];
export function SearchPanel({ token, accessibleDrawers, onOpenDrawer }: Props) {
  const toast = useToast();
  const [query, setQuery] = useState("");
  const [drawerFilter, setDrawerFilter] = useState("");
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [expandedTerms, setExpandedTerms] = useState<string[]>([]);
  const [searched, setSearched] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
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
    <div className="ui-fade-in v5">
      <Card className="p-6">
        <h2 className="f ic g2 text-lg f7 c9">
          <Search className="h-5 w-5 cb" /> 权限强一致跨词语义模糊检索（Wiki + 向量/扩展词 + 图库 OCR）
        </h2>
        <p className="m1 tx c5">
          支持跨词同义联想（如搜“应收账款逾期”自动匹配“货款未结清”）、图库画面及图片 OCR
          文字检索；被屏蔽子分类与无权抽屉在 SQL 层彻底隔离。
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void executeSearch(query, drawerFilter);
          }}
          className="m4 f fw g2"
        >
          <div className="relative min-w-[240px] f1">
            <Search className="pe absolute left-3.5 top-3 hx wx c4" />
            <Input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              aria-label="搜索关键词"
              placeholder="输入语义描述、客户名、图库画面内容或图片内文字..."
              className="r3 py-2.5 pl-10 pr-9"
            />
            {query && (
              <button
                type="button"
                aria-label="清空搜索关键词"
                onClick={() => setQuery("")}
                className="ui-press absolute right-2.5 top-2.5 r1 p-1 c4 transition hb1 ht6"
              >
                <X className="h3 w3" />
              </button>
            )}
          </div>
          <Select
            value={drawerFilter}
            onChange={(e) => setDrawerFilter(e.target.value)}
            aria-label="限定抽屉范围"
            disabled={loading}
            className="w-auto r3 py-2.5"
          >
            <option value="">全部有权限抽屉</option>
            {accessibleDrawers.map((d) => (
              <option key={d.id} value={d.id}>
                {d.name}
              </option>
            ))}
          </Select>
          <Button type="submit" size="lg" loading={loading} disabled={!query.trim()} className="r3 px-6 f6">
            {loading ? "智能扩展与检索中…" : "立即检索"}
          </Button>
        </form>
        {!searched && !loading && !error && (
          <div className="m4 r3 b border-dashed b2 p-4">
            <div className="tx fm c5">试试这些搜索：</div>
            <div className="m2 f fw g2">
              {EXAMPLE_QUERIES.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setQuery(s)}
                  className="ui-press rf b b2 s50 p3 py-1 tx c6 hover:border-blue-300 hbb hover:text-blue-700"
                >
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {!loading && searched && expandedTerms.length > 0 && (
          <div className="ui-fade-in mt-3 f fw ic g5 tx c6">
            <Sparkles className="h3 w3 text-purple-600" />
            <span>语义扩展检索词：</span>
            {expandedTerms.map((t) => (
              <Badge key={t} tone="purple" className="text-[11px]">
                {t}
              </Badge>
            ))}
          </div>
        )}
      </Card>
      {error && !loading && (
        <div className="ui-fade-in f ic jb g3 r3 b border-red-200 br50 px-4 y3 tm text-red-700">
          <span className="f ic g2">
            <AlertCircle className="hx wx s0" /> {error}
          </span>
          <Button variant="danger-outline" size="xs" onClick={() => void executeSearch(query, drawerFilter)}>
            重试
          </Button>
        </div>
      )}
      {loading ? (
        <Card className="p-5" aria-label="正在检索">
          <div className="mb-4 f ic g2 tm c5">
            <Sparkles className="hx wx animate-pulse text-purple-500" /> 正在做语义扩展与权限内混合检索…
          </div>
          <div className="space-y-4">
            {[0, 1, 2].map((i) => (
              <div key={i} className="f is g3">
                <Skeleton className="h-10 w-10 s0 r2" />
                <div className="f1 v2">
                  <Skeleton className="hx w-1/3" />
                  <Skeleton className="hy wf" />
                  <Skeleton className="hy w-4/5" />
                </div>
              </div>
            ))}
          </div>
        </Card>
      ) : searched ? (
        <Card className="ui-fade-in p-5">
          <div className="mb-3 tm f6 c7">
            共命中 {hits.length} 条结果
            <span className="ml-2 tx font-normal c4">仅展示你在当前权限边界内可访问的内容</span>
          </div>
          {hits.length === 0 ? (
            <EmptyState icon={Search}>未找到匹配结果（请确认对应抽屉文件已上传并触发编译索引）。</EmptyState>
          ) : (
            <div className="dv ds1">
              {hits.map((h, i) => (
                <div key={`${h.hit_type}-${i}`} className="-mx-2 f fw is jb gap-4 r2 p2 py-3.5 tc hb7">
                  <div className="f min-w-0 f1 is g3">
                    <div className="mt-0.5 f h-10 w-10 s0 ic jc oh r2 s1">
                      {h.hit_type === "wiki_page" ? (
                        <BookOpen className="hx wx ci6" />
                      ) : h.has_thumbnail && h.asset_id ? (
                        <img src={api.assetThumbUrl(h)} alt={h.title} className="h-full wf r2 object-cover" />
                      ) : (
                        <FileText className="hx wx c6" />
                      )}
                    </div>
                    <div className="min-w-0 f1">
                      <div className="f fw ic g2">
                        <span className="f6 c9">{h.title}</span>
                        <Badge tone="indigo" className="text-[11px]">
                          {HIT_LABELS[h.hit_type] || h.hit_type}
                        </Badge>
                        <Badge tone="gray" className="text-[11px]">
                          来自：{h.drawer_name}
                        </Badge>
                        {h.origin_uploader_name && <span className="t1 c4">源头上传：{h.origin_uploader_name}</span>}
                      </div>
                      <p className="mt-1.5 whitespace-pre-line tx lr c6">{h.excerpt}</p>
                    </div>
                  </div>
                  <div className="f s0 ic g2">
                    <Button
                      variant="outline"
                      icon={<ExternalLink className="h3 w3" />}
                      onClick={() => onOpenDrawer(h.drawer_id)}
                    >
                      进入抽屉
                    </Button>
                    {h.asset_id && h.can_download && (
                      <a
                        href={api.assetDownloadUrl(h) || undefined}
                        target="_blank"
                        rel="noreferrer"
                        className={btnClass("primary-soft", "sm")}
                      >
                        <Download className="h3 w3" /> 下载原件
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
