"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Compass, Search, ShieldCheck, SlidersHorizontal } from "lucide-react";
import { Badge, Button, InfoTip, Input } from "@/components/ui";
import { api } from "@/lib/api";
import type { FeatureCatalogItem } from "@/lib/types";

export function FeatureCatalogCard({
  token,
  onOpenLimits,
}: {
  token: string;
  onOpenLimits?: () => void;
}) {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [categories, setCategories] = useState<string[]>([]);
  const [items, setItems] = useState<FeatureCatalogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async (q: string, cat: string) => {
    setLoading(true);
    try {
      const res = await api.searchFeatureCatalog(token, q, cat);
      setItems(res.items || []);
      setCategories(res.categories || []);
      setTotal(res.total || 0);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    const timer = setTimeout(() => { void load(query, category); }, 150);
    return () => clearTimeout(timer);
  }, [query, category, load]);

  return (
    <section className="admin-panel" aria-labelledby="feature-catalog-title">
      <div className="admin-panel-head flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Compass className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" />
          <h2 id="feature-catalog-title" className="admin-panel-title whitespace-nowrap">
            全站功能快速检索（已验活 {total} 项）
          </h2>
          <InfoTip label="每一项均由防丢失门禁（test_feature_catalog_integrity.py）自动校对真实路由、前端挂载与测试锁，杜绝功能被改丢。">
            自动化防丢失台账
          </InfoTip>
        </div>
        {onOpenLimits && (
          <Button
            size="xs"
            variant="outline"
            icon={<SlidersHorizontal className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={onOpenLimits}
          >
            调整全局参数
          </Button>
        )}
      </div>
      <div className="space-y-3 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8e8e93]" strokeWidth={1.75} />
            <Input
              aria-label="快速检索系统功能"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜功能：微信、配额、上传、血缘、桌面端、压缩、审批、模板…"
              className="ui-input-sm pl-8"
            />
          </div>
          <div className="flex flex-wrap gap-1.5">
            <button
              type="button"
              onClick={() => setCategory("")}
              className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition ${!category ? "bg-[#0071e3] text-white" : "bg-[#f3f4f6] text-[#4e5969] hover:bg-[#e5e7eb]"}`}
            >
              全部 ({total})
            </button>
            {categories.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setCategory(cat === category ? "" : cat)}
                className={`rounded-full px-2.5 py-1 text-[11px] font-medium transition ${category === cat ? "bg-[#0071e3] text-white" : "bg-[#f3f4f6] text-[#4e5969] hover:bg-[#e5e7eb]"}`}
              >
                {cat}
              </button>
            ))}
          </div>
        </div>

        {loading ? (
          <p className="py-4 text-center text-xs text-[#8e8e93]">正在检索功能台账…</p>
        ) : items.length === 0 ? (
          <p className="py-6 text-center text-xs text-[#8e8e93]">未命中匹配功能，可换个关键词（如“配额”“飞书”“审批”“桌面端”）。</p>
        ) : (
          <div className="grid max-h-[420px] gap-2.5 overflow-y-auto pr-1 md:grid-cols-2">
            {items.map((feat) => (
              <div key={feat.id} className="rounded-xl border border-black/[0.06] bg-[#fafafa] p-3">
                <div className="flex flex-wrap items-center justify-between gap-1.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <span className="rounded bg-[#eaf3ff] px-1.5 py-0.5 font-mono text-[10.5px] font-semibold text-[#0071e3]">{feat.id}</span>
                    <span className="truncate text-xs font-semibold text-[#111112]">{feat.name}</span>
                  </div>
                  <Badge tone={feat.status === "live" ? "green" : "amber"}>
                    {feat.status === "live" ? "已上线" : "按配置开启"}
                  </Badge>
                </div>
                <p className="mt-1.5 text-[11.5px] leading-5 text-[#4e5969]">{feat.summary}</p>
                <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-[#6e6e73]">
                  <span>入口：<strong className="font-medium text-[#111112]">{feat.ui_entry}</strong></span>
                  <span className="inline-flex items-center gap-1 text-emerald-700">
                    <ShieldCheck className="h-3 w-3" strokeWidth={1.75} />
                    {feat.backend_routes.length} 路由 · {feat.test_locks.length} 锁测
                  </span>
                </div>
                {feat.related_limits.length > 0 && (
                  <div className="mt-1.5 flex flex-wrap gap-1">
                    {feat.related_limits.map((lk) => (
                      <span key={lk} className="rounded bg-white px-1.5 py-0.5 font-mono text-[10px] text-[#6e6e73] ring-1 ring-black/[0.06]">
                        {lk}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
