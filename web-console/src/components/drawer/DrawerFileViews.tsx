"use client";
import React from "react";
import {
  Download, Eye, FileText, FolderPlus, GitBranch, Image as ImageIcon, Send, Share2, Sparkles, Trash2,
} from "lucide-react";
import { Badge, Button, Select, btnClass, cn } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { canMoveAsset } from "@/components/drawerMoveLogic";
import type { Asset, Collection, Drawer, User } from "@/lib/types";
import { TagChips } from "./DrawerSecondaryModals";

const DERIVATION_LABEL: Record<string, string> = {
  original: "原始上传",
  promoted_to_public: "投递到公共空间",
  shared_copy: "共享副本",
  moved: "移动",
  copied: "副本",
  cloned: "克隆",
  fork: "空间派生 (Fork)",
  offboarding_handover: "离职交接",
};
const STAGE_BADGE: Record<string, [string, string]> = {
  pending_stage1: ["待初审", "amber"],
  pending_stage2: ["待终审", "orange"],
  rejected: ["已驳回", "red"],
  retracted: ["已撤回", "gray"],
};
const verBadge = (n: number) => <Badge tone="gray" className="px-1.5 py-0.5 font-mono text-[11px]">v{n}</Badge>;
const stageBadge = (status: string) => (STAGE_BADGE[status] ? <Badge tone={STAGE_BADGE[status][1]}>{STAGE_BADGE[status][0]}</Badge> : null);

interface DrawerAssetListProps {
  assets: Asset[];
  viewMode: "list" | "gallery";
  drawer: Drawer;
  currentUser: User;
  collections: Collection[];
  colNameById: Map<string, string>;
  canUpload: boolean;
  busy: string | null;
  lineageAssetId: string | null;
  selectedAssetIds: string[];
  onToggleSelect: (assetId: string, checked: boolean) => void;
  onOpenPreview: (asset: Asset) => void;
  onOpenLineage: (assetId: string) => void;
  onOpenMoveModal: (assets: Asset[]) => void;
  onOpenPromoteModal: (asset: Asset) => void;
  onOpenRelayModal: (asset: Asset) => void;
  onOpenWikiRef: (ref: NonNullable<Asset["related_wiki_refs"]>[number]) => void;
  onReclassifyAsset: (asset: Asset, newColId: string) => void;
  onTriggerIngest: (asset: Asset) => void;
  renderVersionUpload: (asset: Asset, isBusy: boolean, label: string, variant?: "outline" | "primary-soft") => React.ReactNode;
}

export function DrawerAssetViews({
  assets, viewMode, drawer, currentUser, collections, colNameById, canUpload, busy, lineageAssetId,
  selectedAssetIds, onToggleSelect, onOpenPreview, onOpenLineage, onOpenMoveModal, onOpenPromoteModal,
  onOpenRelayModal, onOpenWikiRef, onReclassifyAsset, onTriggerIngest, renderVersionUpload,
}: DrawerAssetListProps) {
  if (viewMode === "gallery") {
    return (
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
        {assets.map((a) => (
          <div key={a.id} className="ui-card ui-lift group overflow-hidden">
            <div onClick={() => onOpenPreview(a)} className="relative flex h-36 cursor-pointer items-center justify-center overflow-hidden bg-slate-50">
              {a.has_thumbnail ? <img src={api.assetThumbUrl(a)} alt={a.title} className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.04]" /> : <FileText className="h-10 w-10 text-slate-400 transition-transform duration-300 group-hover:scale-110" strokeWidth={1.75} />}
              <span className="pointer-events-none absolute inset-0 flex items-center justify-center bg-slate-900/0 text-sm font-medium text-white opacity-0 transition-all duration-200 group-hover:bg-slate-900/35 group-hover:opacity-100"><Eye className="mr-1 h-4 w-4" strokeWidth={1.75} /> 点击预览</span>
            </div>
            <div className="p-2.5">
              <p className="truncate text-sm font-medium text-slate-800" title={a.title}>{a.title}</p>
              <div className="mt-1 flex items-center justify-between gap-1">
                <span className="rounded bg-blue-50 px-1.5 py-0.5 text-[11px] text-blue-700">{a.collection_id ? colNameById.get(a.collection_id) || "已归类" : "未分类"}</span>
                <span className="text-[11px] text-slate-500">v{a.current_version_num} · {formatBytes(a.size_bytes)}</span>
              </div>
              {a.tags_json.length > 0 && <TagChips tags={a.tags_json} max={3} className="mt-1.5" />}
              <div className="mt-1.5 flex justify-end">
                {canMoveAsset(a, drawer, currentUser.id) && <button type="button" onClick={() => onOpenMoveModal([a])} className="ui-press rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 transition hover:bg-blue-50">移动</button>}
                <button type="button" onClick={() => onOpenLineage(a.id)} className="ui-press rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 transition hover:bg-blue-50">溯源</button>
              </div>
            </div>
          </div>
        ))}
      </div>
    );
  }

  return (
    <div className="divide-y divide-black/[0.05]">
      {assets.map((a) => {
        const meta = a.extracted_metadata_json, clsMeta = meta?.classification, visComp = meta?.vision_compression;
        const isAutoCls = clsMeta?.mode?.startsWith("ai_") || clsMeta?.mode === "rule_created";
        const colLabel = a.collection_id ? colNameById.get(a.collection_id) || clsMeta?.collection_name || "已归类" : "未分类";
        const moveable = canMoveAsset(a, drawer, currentUser.id);
        return (
          <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl px-2 py-3 transition-colors hover:bg-black/[0.03]">
            <div className="flex min-w-0 items-center gap-3">
              {moveable && <input type="checkbox" aria-label={`选择文件 ${a.title}`} checked={selectedAssetIds.includes(a.id)} onChange={(e) => onToggleSelect(a.id, e.target.checked)} />}
              <div className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-slate-100">
                {a.has_thumbnail ? <img src={api.assetThumbUrl(a)} alt={a.title} className="h-full w-full object-cover" /> : a.mime_type.startsWith("image/") ? <ImageIcon className="h-5 w-5 text-blue-500" strokeWidth={1.75} /> : <FileText className="h-5 w-5 text-slate-500" strokeWidth={1.75} />}
              </div>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate text-[15px] font-medium text-slate-900">{a.title}</span>{verBadge(a.current_version_num)}<Badge tone="blue">分类：{colLabel}</Badge>
                  {isAutoCls && <Badge tone="purple">{clsMeta?.mode === "ai_created" || clsMeta?.mode === "rule_created" ? "AI自动新建分类" : "AI自动归类"}</Badge>}
                  {visComp?.compressed && <Badge tone="green">识图压缩 {formatBytes(visComp.vision_bytes)} (原图 {formatBytes(visComp.original_bytes)})</Badge>}
                  {stageBadge(a.publish_status)}
                </div>
                <p className="text-xs text-slate-500">{formatBytes(a.size_bytes)} · 创建人 {a.creator_name} · 来源 {DERIVATION_LABEL[a.derivation_type] || "文件"}{clsMeta?.reason ? ` · 归类依据：${clsMeta.reason}` : ""}</p>
                {(a.tags_json.length > 0 || meta?.vision_description || meta?.ocr_text || (a.related_wiki_refs?.length || 0) > 0) && (
                  <div className="mt-1 space-y-1">
                    {a.tags_json.length > 0 && <TagChips tags={a.tags_json} />}
                    {(a.related_wiki_refs?.length || 0) > 0 && (
                      <div className="flex flex-wrap gap-1">
                        {(a.related_wiki_refs || []).map((ref) => (
                          <button key={ref.wiki_page_id} type="button" onClick={() => onOpenWikiRef(ref)}
                            className={cn("ui-press rounded px-1.5 py-0.5 text-[11px] font-medium transition-colors", ref.is_same_drawer ? "bg-emerald-50 text-emerald-700 hover:bg-emerald-100" : "bg-[#0071e3]/10 text-[#0062c4] hover:bg-[#0071e3]/15")}
                            title={ref.is_same_drawer ? "点击在本空间打开对应 Wiki 知识页" : `点击跳转到【${ref.drawer_name}】查看已编译的 Wiki，无需重复编译`}>
                            {ref.is_same_drawer ? `已编入本库 Wiki：${ref.title}` : `已在【${ref.drawer_name}】编入 Wiki（点此直达）`}
                          </button>
                        ))}
                      </div>
                    )}
                    {meta?.vision_description && <p className="truncate text-[11px] text-slate-600">AI 识图：{meta.vision_description}</p>}
                    {meta?.ocr_text && <p className="truncate text-[11px] text-[#0062c4]">OCR 文字：{meta.ocr_text}</p>}
                  </div>
                )}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              {canUpload && collections.length > 0 && (
                <Select aria-label="调整分类" title="手动调整所属子分类" value={a.collection_id || ""} disabled={busy === `reclass-${a.id}`} onChange={(e) => onReclassifyAsset(a, e.target.value)} className="ui-input-sm w-auto py-1 text-xs">
                  <option value="">未分类</option>{collections.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </Select>
              )}
              <Button size="xs" variant="outline" icon={<Eye className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenPreview(a)}>预览</Button>
              {a.can_download ? <a href={api.assetDownloadUrl(a) || undefined} target="_blank" rel="noreferrer" className={btnClass("outline", "xs")}><Download className="h-3.5 w-3.5" strokeWidth={1.75} /> 下载</a> : <span className="rounded bg-slate-100 px-2 py-1 text-[11px] text-slate-500">禁下载</span>}
              {canUpload && (
                <>
                  {renderVersionUpload(a, busy === `version-${a.id}`, "传新版")}
                  {a.publish_status === "published" && (a.related_wiki_refs?.some((r) => r.is_same_drawer) ? <span className="rounded bg-emerald-50 px-2 py-1 text-[11px] text-emerald-700">已入编 v{a.current_version_num}</span> : <Button size="xs" variant="purple-soft" loading={busy === `ingest-${a.id}`} icon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onTriggerIngest(a)}>编译 Wiki</Button>)}
                </>
              )}
              {a.can_download && <Button size="xs" variant="primary-soft" icon={<Share2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenPromoteModal(a)}>投递到公共空间</Button>}
              {moveable && <Button size="xs" variant="outline" icon={<FolderPlus className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenMoveModal([a])}>移动</Button>}
              {a.can_download && <Button size="xs" variant="outline" icon={<Send className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenRelayModal(a)}>接力推荐</Button>}
              <Button size="xs" variant="indigo-soft" loading={lineageAssetId === a.id} icon={<GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenLineage(a.id)}>追寻最源头</Button>
            </div>
          </div>
        );
      })}
    </div>
  );
}

export function DrawerSubmissionsSection({
  submissions, showSubmissions, currentUser, drawer, busy,
  onToggleShow, onOpenPreview, onDeleteDraft, renderVersionUpload,
}: {
  submissions: Asset[]; showSubmissions: boolean; currentUser: User; drawer: Drawer; busy: string | null;
  onToggleShow: () => void; onOpenPreview: (asset: Asset) => void; onDeleteDraft: (asset: Asset) => void;
  renderVersionUpload: (asset: Asset, isBusy: boolean, label: string, variant?: "outline" | "primary-soft") => React.ReactNode;
}) {
  if (!submissions.length) return null;
  return (
    <div className="mt-4 border-t border-amber-200/70 pt-3 lg:col-span-4">
      <button type="button" onClick={onToggleShow} className="flex w-full items-center justify-between gap-2 text-left text-sm font-semibold text-amber-900">
        <span>我的投稿 / 审核中与已驳回（{submissions.length}）— 仅上传人与审批管理员可见，不会混入公共列表</span>
        <span className="text-xs">{showSubmissions ? "收起" : "展开"}</span>
      </button>
      {showSubmissions && (
        <div className="mt-2.5 divide-y divide-black/[0.05]">
          {submissions.map((s) => {
            const rev = s.extracted_metadata_json?.review;
            const isAdminOrOwner = currentUser.global_role === "super_admin" || drawer.owner_user_id === currentUser.id;
            const canEditDraft = s.created_by === currentUser.id || isAdminOrOwner;
            const canDeleteDraft = (s.created_by === currentUser.id && ["pending_stage1", "rejected", "retracted"].includes(s.publish_status)) || isAdminOrOwner;
            return (
              <div key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2"><span className="truncate text-[15px] font-medium text-slate-900">{s.title}</span>{verBadge(s.current_version_num)}{stageBadge(s.publish_status)}</div>
                  <p className="mt-1 text-xs text-slate-500">{formatBytes(s.size_bytes)} · 投稿人 {s.creator_name}{rev?.decider_name ? ` · 处理人 ${rev.decider_name}` : ""}{rev?.note ? ` · 备注：${rev.note}` : ""}</p>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="xs" variant="outline" icon={<Eye className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onOpenPreview(s)}>预览</Button>
                  {canEditDraft && renderVersionUpload(s, busy === `version-${s.id}`, "传新版重审", "primary-soft")}
                  {canDeleteDraft && <Button size="xs" variant="danger-outline" loading={busy === `del-${s.id}`} icon={<Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />} onClick={() => onDeleteDraft(s)}>删除草稿</Button>}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
