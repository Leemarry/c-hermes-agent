"use client";
import React from "react";
import { Edit3, Lock, Sparkles, Unlock } from "lucide-react";
import { Badge, Button, Card, Input, Skeleton, Textarea, cn } from "@/components/ui";
import { WikiReviewPanel } from "@/components/WikiReviewPanel";
import type { WikiPageDetail, WikiPageSummary } from "@/lib/types";

interface DrawerWikiTabProps {
  loading: boolean;
  canUpload: boolean;
  busy: string | null;
  wikiGroups: Array<{ label: string; items: WikiPageSummary[] }>;
  selectedWikiId: string | null;
  wikiLoading: boolean;
  wikiDetail: WikiPageDetail | null;
  lineageAssetId: string | null;
  editingWiki: boolean;
  wikiDraftMd: string;
  wikiLockDraft: boolean;
  wikiSummaryDraft: string;
  onCompileDrawerWiki: () => void;
  onSelectWiki: (id: string) => void;
  onOpenLineage: (assetId: string) => void;
  onToggleWikiLock: () => void;
  onToggleEdit: () => void;
  onChangeDraftMd: (v: string) => void;
  onChangeLockDraft: (v: boolean) => void;
  onChangeSummaryDraft: (v: string) => void;
  onSaveWikiEdit: () => void;
  onCandidateDecision: (revId: string, decision: "approve" | "reject") => void;
  onRollback: (revId: string) => void;
}

export function DrawerWikiTab({
  loading, canUpload, busy, wikiGroups, selectedWikiId, wikiLoading, wikiDetail, lineageAssetId,
  editingWiki, wikiDraftMd, wikiLockDraft, wikiSummaryDraft,
  onCompileDrawerWiki, onSelectWiki, onOpenLineage, onToggleWikiLock, onToggleEdit,
  onChangeDraftMd, onChangeLockDraft, onChangeSummaryDraft, onSaveWikiEdit, onCandidateDecision, onRollback,
}: DrawerWikiTabProps) {
  return (
    <div className="ui-fade-in grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(12rem,0.29fr)_minmax(0,1fr)]">
      <aside className="min-w-0 space-y-4" aria-label="知识页目录和引用">
        <Card className="p-4">
          <h3 className="ui-group-label">知识页目录</h3>
          {canUpload && <Button variant="purple-soft" className="mt-2.5 w-full" loading={busy === "compile-wiki"} icon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={onCompileDrawerWiki}>一键整理未编译文件</Button>}
          <div className="mt-3 space-y-3">
            {loading ? <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-11 w-full rounded-xl" />)}</div>
              : !wikiGroups.length ? <p className="py-4 text-center text-xs leading-relaxed text-slate-500">{canUpload ? "当前没有知识页。可以整理空间里已发布的文件，按分类生成知识页。" : "当前没有可查看的知识页。"}</p>
              : wikiGroups.map((grp) => (
                <div key={grp.label}>
                  <div className="ui-group-label mb-1 px-1">{grp.label} ({grp.items.length})</div>
                  <div className="space-y-1">
                    {grp.items.map((w) => (
                      <button key={w.id} type="button" aria-current={selectedWikiId === w.id ? "page" : undefined} onClick={() => onSelectWiki(w.id)}
                        className={cn("ui-row flex w-full items-center justify-between gap-2 p-3 text-left text-sm", selectedWikiId === w.id ? "bg-[#0071e3]/10 font-semibold text-[#0062c4]" : "text-slate-700")}>
                        <div className="min-w-0"><div className="truncate">{w.title}</div>{w.collection_name && <div className="text-[11px] text-slate-500">分类：{w.collection_name}</div>}</div>
                        <div className="flex shrink-0 items-center gap-1">{w.locked_by_human && <Lock className="h-3 w-3 text-amber-600" strokeWidth={1.75} />}{w.pending_candidates > 0 && <span className="rounded-full bg-amber-100 px-1.5 text-[11px] font-bold text-amber-800">{w.pending_candidates}</span>}</div>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
          </div>
        </Card>
        {!wikiLoading && wikiDetail && (
          <>
            {(wikiDetail.backlinks?.length || 0) > 0 && (
              <Card className="p-4">
                <h4 className="ui-group-label">引用本页的知识页</h4>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {(wikiDetail.backlinks || []).map((b) => (
                    <button key={b.id} type="button" onClick={() => onSelectWiki(b.id)} className="rounded-full border border-black/[0.06] px-2.5 py-1 text-xs text-slate-700 transition hover:border-[#0071e3]/40 hover:text-[#0062c4]">{b.title} <code className="ml-1 text-[11px] text-slate-500">/{b.slug}</code></button>
                  ))}
                </div>
              </Card>
            )}
            {wikiDetail.citations.length > 0 && (
              <Card className="p-4">
                <h4 className="ui-group-label">溯源引用</h4>
                <div className="mt-2 space-y-2">
                  {wikiDetail.citations.map((c) => (
                    <div key={c.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-black/[0.05] p-2.5 text-xs">
                      <div><span className="font-semibold text-slate-800">《{c.asset_title}》</span><span className="ml-2 text-slate-500">最源头上传人：{c.origin_uploader_name}</span><span className="ml-2 text-[11px] text-slate-500">源头编号 {c.origin_id.slice(0, 8)}</span></div>
                      <Button variant="ghost" size="xs" className="text-[#0062c4] hover:bg-[#0071e3]/10" loading={lineageAssetId === c.asset_id} onClick={() => onOpenLineage(c.asset_id)}>追寻源头链</Button>
                    </div>
                  ))}
                </div>
              </Card>
            )}
          </>
        )}
      </aside>
      <div className="min-w-0 space-y-4">
        {wikiLoading ? (
          <div className="space-y-4" aria-label="正在加载知识页">
            <Card className="space-y-3 p-5">
              <div className="flex items-center justify-between"><Skeleton className="h-5 w-1/3" /><Skeleton className="h-7 w-32" /></div>
              <Skeleton className="h-3 w-40" /><Skeleton className="h-3 w-full" /><Skeleton className="h-3 w-11/12" /><Skeleton className="h-3 w-4/5" /><Skeleton className="h-24 w-full rounded-xl" />
            </Card>
            <Card className="space-y-2 p-4"><Skeleton className="h-3 w-24" /><Skeleton className="h-10 w-full" /></Card>
          </div>
        ) : !wikiDetail ? <Card className="p-12 text-center text-sm text-slate-500">请从目录选择一篇知识页。</Card> : (
          <>
            <Card className="ui-fade-in p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-lg font-semibold text-slate-900">{wikiDetail.title}</h3><code className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">/{wikiDetail.slug}</code>
                    {wikiDetail.locked_by_human && <Badge tone="amber"><Lock className="h-3 w-3" strokeWidth={1.75} /> 已人工锁定，助手修订需审校</Badge>}
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500">最近更新：{new Date(wikiDetail.updated_at).toLocaleString()}</p>
                </div>
                {wikiDetail.can_edit && (
                  <div className="flex items-center gap-2">
                    <Button variant="outline" loading={busy === "wiki-lock"} disabled={editingWiki || (busy !== null && busy !== "wiki-lock")} icon={wikiDetail.locked_by_human ? <Unlock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> : <Lock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={onToggleWikiLock}>{wikiDetail.locked_by_human ? "解锁 AI 编译" : "锁定防覆盖"}</Button>
                    <Button variant="dark" icon={<Edit3 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} disabled={busy !== null} onClick={onToggleEdit}>{editingWiki ? "取消编辑" : "在线编辑"}</Button>
                  </div>
                )}
              </div>
            </Card>
            <WikiReviewPanel key={wikiDetail.id} page={wikiDetail} busy={busy} onDecide={onCandidateDecision} onRollback={onRollback}
              editor={editingWiki && wikiDetail.can_edit ? (
                <div className="ui-fade-in space-y-3">
                  <Textarea aria-label="编辑知识页正文" rows={14} value={wikiDraftMd} onChange={(e) => onChangeDraftMd(e.target.value)} className="rounded-xl p-4 font-mono text-sm text-slate-800" />
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="flex flex-wrap items-center gap-3">
                      <label className="flex items-center gap-1.5 text-xs text-slate-700"><input type="checkbox" checked={wikiLockDraft} onChange={(e) => onChangeLockDraft(e.target.checked)} /> 保存并开启人工锁定</label>
                      <Input value={wikiSummaryDraft} onChange={(e) => onChangeSummaryDraft(e.target.value)} aria-label="修订备注" placeholder="修订备注" className="ui-input-sm w-44" />
                    </div>
                    <Button loading={busy === "wiki-save"} onClick={onSaveWikiEdit}>保存新版本</Button>
                  </div>
                </div>
              ) : undefined} />
          </>
        )}
      </div>
    </div>
  );
}
