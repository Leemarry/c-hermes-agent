"use client";
import React, { useEffect, useRef, useState } from "react";
import {
  Archive, Bell, BellOff, BookOpen, Download, Edit3, Eye, FileText, FolderPlus, GitBranch, GitCommit, Grid,
  Image as ImageIcon, List, Lock, Search, Send, Share2, Shield, Sparkles, Trash2, Unlock, Upload, UserMinus, UserPlus,
} from "lucide-react";
import {
  Badge, Button, Card, CloseButton, EmptyState, Field, Input, Modal, Progress, Select, Skeleton, Spinner, Textarea,
  btnClass, cn, useBusy, useToast,
} from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { canMoveAsset } from "@/components/drawerMoveLogic";
import { CollectionPermissions } from "@/components/CollectionPermissions";
import { WikiReviewPanel } from "@/components/WikiReviewPanel";
import { statusLabel } from "@/lib/displayLabels";
import type {
  Asset, Collection, Department, Drawer, DrawerGrant, LineageInfo, PromoteCheckResult, User, UserGroup,
  WikiPageDetail, WikiPageSummary,
} from "@/lib/types";
interface Props {
  token: string; currentUser: User; drawer: Drawer; allAccessibleDrawers: Drawer[]; users: User[]; departments: Department[]; groups: UserGroup[];
  eventTick?: number; initialTab?: "files" | "members" | "wiki"; initialWikiPageId?: string | null;
  onJumpToWiki?: (drawerId: string, wikiPageId: string) => void; initialAssetId?: string | null; onAssetJumpHandled?: () => void;
  onRefreshAll: () => Promise<void>;
  /** 嵌在协作办公页的「空间文件」页签里：隐藏空间大头与三页签，只渲染文件区，不重复导航。 */
  embedded?: boolean;
}
const TYPE_LABEL: Record<string, string> = { personal: "个人私有", collab: "协同办公空间" };
const ROLE_LABELS: Record<string, string> = { owner: "空间主", maintainer: "协管员", editor: "协作者", viewer_download: "只读可下载", viewer_preview: "仅在线预览", collection_scoped: "仅限授权目录" };
const SPACE_ROLE_PRESETS: Array<{ id: "viewer_download" | "editor" | "maintainer"; label: string; desc: string }> = [
  { id: "viewer_download", label: "只读", desc: "可看目录、在线预览、下载资料" },
  { id: "editor", label: "协作", desc: "可上传、改版编辑、在空间内使用 AI 查与协作" },
  { id: "maintainer", label: "管理", desc: "可拉人/踢人、审批加入与内容、管理配额与空间设置" },
];
const roleCategoryLabel = (role: string) =>
  role === "maintainer" ? "管理" : role === "editor" ? "协作" : role === "owner" ? "空间主" : "只读";
const isCustomizedGrant = (g: DrawerGrant) =>
  g.role === "viewer_preview" || g.role === "collection_scoped" || Boolean(g.expires_at);
const PRIVACY: Record<string, [string, string]> = { cloud_allowed: ["AI 隐私：允许云端模型", "sky"], local_only: ["AI 隐私：仅本地模型", "green"], disabled: ["AI 隐私：已停用 AI", "gray"] };
const COLLECTION_KIND_LABEL: Record<string, string> = { general: "通用", gallery: "图库", customer: "客户资源", worklog: "工作记录" };
const DERIVATION_LABEL: Record<string, string> = { original: "原始上传", promoted_to_public: "投递到公共空间", shared_copy: "共享副本", moved: "移动", copied: "副本", cloned: "克隆", fork: "空间派生 (Fork)", offboarding_handover: "离职交接" };
const RELAY_STATUS_TEXT: Record<string, string> = { sent: "待处理", adopted: "已采纳", changes_requested: "已提修改意见", forwarded: "已转发", retracted: "已撤回" };
const RELAY_MODE_LABEL: Record<string, string> = { temp_share: "限时共享（查看/下载受控）", dept_handoff: "部门交接（可下载留存）", public_promote: "推荐入公共库" };
const STAGE_BADGE: Record<string, [string, string]> = { pending_stage1: ["待初审", "amber"], pending_stage2: ["待终审", "orange"], rejected: ["已驳回", "red"], retracted: ["已撤回", "gray"] };
const MODAL_CLS = "max-w-md r4 bw p-6";
type IconCmp = React.ComponentType<{ className?: string; strokeWidth?: number; "aria-hidden"?: boolean | "true" | "false" }>;
const ico = (Icon: IconCmp, cls = "h-3.5 w-3.5") => <Icon className={cls} strokeWidth={1.75} aria-hidden="true" />;
const verBadge = (n: number) => <Badge tone="gray" className="px-1.5 py-0.5 font-mono text-[11px]">v{n}</Badge>;
const stageBadge = (status: string) => (STAGE_BADGE[status] ? <Badge tone={STAGE_BADGE[status][1]}>{STAGE_BADGE[status][0]}</Badge> : null);
const TagChips = ({ tags, max, className }: { tags: string[]; max?: number; className?: string }) => (
  <div className={cn("flex flex-wrap gap-1", className)}>
    {(max ? tags.slice(0, max) : tags).map((tag) => <span key={tag} className="rounded bg-black/[0.055] px-1.5 py-0.5 text-[11px] text-slate-700">#{tag}</span>)}
  </div>
);
const ModalHead = ({ title, label, disabled, onClose }: { title: React.ReactNode; label: string; disabled?: boolean; onClose: () => void }) => (
  <div className="flex items-center justify-between"><h4 className="font-bold text-slate-900">{title}</h4><CloseButton onClick={onClose} disabled={disabled} label={label} /></div>
);
function PreviewModal({ asset, previewText, previewTextLoading, previewImgLoaded, onImgLoad, onClose }: {
  asset: Asset; previewText: string | null; previewTextLoading: boolean; previewImgLoaded: boolean; onImgLoad: () => void; onClose: () => void;
}) {
  const meta = asset.extracted_metadata_json, vc = meta?.vision_compression;
  return (
    <Modal label={`预览 ${asset.title}`} onClose={onClose} className="flex max-h-[90vh] max-w-4xl flex-col overflow-hidden rounded-2xl bg-white">
      <div className="flex items-center justify-between border-b border-black/[0.06] px-5 py-3">
        <div><h4 className="text-[15px] font-semibold text-slate-900">{asset.title}</h4><p className="text-xs text-slate-500">v{asset.current_version_num} · {asset.mime_type}</p></div>
        <CloseButton onClick={onClose} label="关闭预览" />
      </div>
      <div className="flex-1 overflow-auto bg-slate-50 p-5">
        {asset.mime_type.startsWith("image/") ? (
          <div className="space-y-4">
            <div className="relative flex min-h-[240px] items-center justify-center">
              {!previewImgLoaded && <div className="absolute inset-0 flex items-center justify-center"><Spinner className="h-6 w-6 text-slate-500" /></div>}
              <img src={api.assetPreviewUrl(asset)} alt={asset.title} onLoad={onImgLoad} className={cn("mx-auto max-h-[55vh] rounded-xl transition-opacity duration-300", previewImgLoaded ? "opacity-100" : "opacity-0")} />
            </div>
            {(meta?.vision_description || meta?.ocr_text || asset.tags_json.length > 0) && (
              <div className="space-y-2 border-t border-black/[0.06] pt-4 text-xs">
                <div className="font-semibold text-slate-800">AI 视觉理解与 OCR 提取结果（白盒可见）</div>
                {vc && <p className="text-[11px] text-emerald-700"><b>识图传输压缩：</b>原图 {vc.original_dimensions || "-"} ({formatBytes(vc.original_bytes)}) → 送视觉模型副本 {vc.vision_dimensions || "-"} ({formatBytes(vc.vision_bytes)})，MinIO 原图保持无损。</p>}
                {meta?.vision_description && <p className="text-slate-700"><b>画面内容：</b>{meta.vision_description}</p>}
                {meta?.ocr_text && <div className="whitespace-pre-wrap rounded-lg bg-slate-100 p-2.5 text-slate-800"><b>OCR 提取文字：</b>{meta.ocr_text}</div>}
                {asset.tags_json.length > 0 && <TagChips tags={asset.tags_json} />}
              </div>
            )}
          </div>
        ) : previewTextLoading ? <div className="flex items-center justify-center gap-2 py-16 text-sm text-slate-500"><Spinner className="h-5 w-5" /> 正在加载文本预览…</div>
          : previewText !== null ? <pre className="ui-fade-in whitespace-pre-wrap rounded-xl border border-black/[0.06] bg-white p-4 text-xs text-slate-800">{previewText}</pre>
          : asset.mime_type === "application/pdf" ? <iframe src={api.assetPreviewUrl(asset)} className="h-[70vh] w-full rounded-xl border border-black/[0.06]" title={asset.title} />
          : <div className="py-12 text-center text-sm text-slate-500">该格式暂不支持浏览器内嵌渲染，{asset.can_download ? "请点击下载原文件查看。" : "当前角色为仅预览权限。"}</div>}
      </div>
    </Modal>
  );
}
function LineageModal({ loading, lineageData, busy, onRollback, onClose }: {
  loading: boolean; lineageData: LineageInfo | null; busy: string | null; onRollback: (assetId: string, version: number) => void; onClose: () => void;
}) {
  const rowBadge = (t: string) => <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-900 text-sm font-bold text-white">{t}</span>;
  return (
    <Modal label="最源头血缘溯源" onClose={onClose} className="max-h-[90vh] max-w-3xl overflow-auto rounded-2xl bg-white p-6">
      <div className="flex items-center justify-between border-b border-black/[0.06] pb-3">
        <div className="flex items-center gap-2"><GitBranch className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} /><h4 className="text-lg font-bold text-slate-900">最源头血缘溯源 & Git 版本日志</h4></div>
        <CloseButton onClick={onClose} disabled={loading} label="关闭溯源" />
      </div>
      {loading || !lineageData ? (
        <div className="space-y-3 py-6">
          <div className="flex items-center justify-center gap-2 text-sm text-slate-500"><Spinner /> 正在追溯最源头血缘与版本日志…</div>
          <Skeleton className="h-24 w-full rounded-xl" /><Skeleton className="h-12 w-full" /><Skeleton className="h-12 w-full" /><Skeleton className="h-20 w-full rounded-lg" />
        </div>
      ) : (
        <div className="ui-fade-in">
          <div className="mt-4 rounded-xl bg-[#0071e3]/[0.06] p-4">
            <div className="text-xs font-semibold text-[#0062c4]">不可篡改最源头记录（OriginRecord）</div>
            <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-700">
              <div>原始文件：{lineageData.origin_filename}</div><div>最源头上传人：{lineageData.origin_uploader_name}</div>
              <div>最初空间：{lineageData.origin_drawer_name}</div><div>接入通道：{lineageData.origin_channel}</div>
              <div className="col-span-2 font-mono text-[11px] text-slate-500">SHA-256: {lineageData.origin_sha256}</div>
            </div>
          </div>
          <h5 className="mt-5 text-sm font-semibold text-slate-800">跨空间流转血缘链</h5>
          <div className="mt-2 space-y-2">
            {lineageData.ancestry_chain.map((step, i) => (
              <div key={step.asset_id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                {rowBadge(String(i + 1))}
                <div className="min-w-0 flex-1">
                  <div className="font-semibold text-slate-900">{step.drawer_name} / {step.title}</div>
                  <div className="text-slate-500">操作人：{step.actor_name} · 类型：{DERIVATION_LABEL[step.derivation_type] || "文件"} · 当前 v{step.version_num}</div>
                </div>
              </div>
            ))}
          </div>
          {(lineageData.downstream_nodes?.length || 0) > 0 && (
            <>
              <h5 className="mt-5 text-sm font-semibold text-slate-800">向下流转与接力状态（同源下游分支）</h5>
              <div className="mt-2 space-y-2">
                {(lineageData.downstream_nodes || []).map((n) => (
                  <div key={n.asset_id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold text-slate-900">{n.drawer_name} / {n.title} {!n.can_view && <Badge tone="amber">受隐私保护</Badge>}</div>
                      <div className="text-slate-500">操作人：{n.actor_name} · 类型：{DERIVATION_LABEL[n.derivation_type] || "文件"} · v{n.version_num}{n.publish_status ? ` · ${statusLabel(n.publish_status)}` : ""}</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
          {(lineageData.relays?.length || 0) > 0 && (
            <>
              <h5 className="mt-5 text-sm font-semibold text-slate-800">接力推荐记录</h5>
              <div className="mt-2 space-y-2">
                {(lineageData.relays || []).map((r) => (
                  <div key={r.id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                    {rowBadge("#")}
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold text-slate-900">#{r.short_code} · {r.source_asset_title} <Badge tone={r.status === "adopted" || r.status === "forwarded" ? "green" : r.status === "retracted" ? "gray" : "amber"}>{RELAY_STATUS_TEXT[r.status] || r.status}</Badge></div>
                      <div className="text-slate-500">{r.sender_name} → {r.recipient_name} · 风险 {r.risk_level} · {new Date(r.created_at).toLocaleString()}</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
          <h5 className="mt-5 text-sm font-semibold text-slate-800">版本与改动记录</h5>
          <div className="mt-2 space-y-2">
            {lineageData.versions.map((v, idx) => (
              <div key={v.id} className="ui-row p-3 text-xs">
                <div className="flex justify-between font-semibold text-slate-900">
                  <span>v{v.version_num} — {v.commit_message}</span>
                  <span className="font-normal text-slate-500">{v.editor_name} · {new Date(v.created_at).toLocaleString()}</span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2">
                  <p className="text-slate-600">{v.via_agent_id ? "助手代改 · " : ""}{v.diff_summary}</p>
                  {idx === 0 ? <span className="text-slate-500">当前版本</span> : lineageData.can_rollback && (
                    <Button size="xs" variant="outline" disabled={!!busy} loading={busy === `restore-${v.version_num}`} onClick={() => onRollback(lineageData.asset_id, v.version_num)}>恢复为新版本</Button>
                  )}
                </div>
                {v.diff_patch && <pre className="mt-2 max-h-40 oa rd s9 p-2.5 t1 ce3">{v.diff_patch}</pre>}
              </div>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}
export function DrawerWorkspace({
  token, currentUser, drawer, allAccessibleDrawers, users, departments, groups,
  eventTick = 0, initialTab = "files", initialWikiPageId = null, initialAssetId, onAssetJumpHandled, onJumpToWiki, onRefreshAll, embedded = false,
}: Props) {
  const pendingJump = useRef({ assetId: initialAssetId, pageId: initialWikiPageId });
  const toast = useToast(), { busy, run: runBusy } = useBusy();
  const [tab, setTab] = useState<"files" | "members" | "wiki">(embedded ? "files" : initialTab), [viewMode, setViewMode] = useState<"list" | "gallery">("list");
  const [collections, setCollections] = useState<Collection[]>([]), [subId, setSubId] = useState<string | null>(null);
  const [selectedColId, setSelectedColId] = useState<string | null>(null), [assets, setAssets] = useState<Asset[]>([]);
  const [submissions, setSubmissions] = useState<Asset[]>([]), [showSubmissions, setShowSubmissions] = useState(true);
  const [grants, setGrants] = useState<DrawerGrant[]>([]), [searchQ, setSearchQ] = useState("");
  const [loading, setLoading] = useState(true), [refreshing, setRefreshing] = useState(false);
  const workspaceRequest = useRef(0), activeWorkspace = useRef({ token, drawerId: drawer.id, collectionId: selectedColId });
  const [dragOver, setDragOver] = useState(false), [uploadState, setUploadState] = useState<{ total: number; current: number; done: number; name: string } | null>(null);
  const [notifyMode, setNotifyMode] = useState<"silent" | "members" | "groups" | "members_and_groups">("members");
  const uploadingRef = useRef(false), uploadInputRef = useRef<HTMLInputElement>(null), uploading = uploadState !== null;
  const [wikiPages, setWikiPages] = useState<WikiPageSummary[]>([]), [selectedWikiId, setSelectedWikiId] = useState<string | null>(null);
  const [wikiDetail, setWikiDetail] = useState<WikiPageDetail | null>(null), [wikiLoading, setWikiLoading] = useState(false);
  const wikiRequest = useRef({ pageId: initialWikiPageId }), [editingWiki, setEditingWiki] = useState(false);
  const [wikiDraftMd, setWikiDraftMd] = useState(""), [wikiLockDraft, setWikiLockDraft] = useState(false), [wikiSummaryDraft, setWikiSummaryDraft] = useState("人工微调知识页");
  const [previewAsset, setPreviewAsset] = useState<Asset | null>(null), [previewText, setPreviewText] = useState<string | null>(null);
  const [previewTextLoading, setPreviewTextLoading] = useState(false), [previewImgLoaded, setPreviewImgLoaded] = useState(false);
  const [lineageData, setLineageData] = useState<LineageInfo | null>(null), [lineageLoading, setLineageLoading] = useState(false), [lineageAssetId, setLineageAssetId] = useState<string | null>(null);
  const [promoteTarget, setPromoteTarget] = useState<Asset | null>(null), [promoteDrawerId, setPromoteDrawerId] = useState("");
  const [promoteCols, setPromoteCols] = useState<Collection[]>([]), [promoteColId, setPromoteColId] = useState(""), [promoteColsLoading, setPromoteColsLoading] = useState(false);
  const [promoteCheck, setPromoteCheck] = useState<PromoteCheckResult | null>(null), [promoteStrategy, setPromoteStrategy] = useState<"smart" | "merge_version" | "keep_both" | "reclassify_if_identical">("smart");
  const [promoteMsg, setPromoteMsg] = useState("从协同/私有空间推送至目标空间"), [selectedAssetIds, setSelectedAssetIds] = useState<string[]>([]);
  const [moveTargets, setMoveTargets] = useState<Asset[]>([]), [moveDrawerId, setMoveDrawerId] = useState("");
  const [moveCols, setMoveCols] = useState<Collection[]>([]), [moveColId, setMoveColId] = useState(""), [moveColsLoading, setMoveColsLoading] = useState(false);
  const [moveUndo, setMoveUndo] = useState<Asset[] | null>(null), [moveUndoSourceDrawerId, setMoveUndoSourceDrawerId] = useState<string | null>(null);
  const moveUndoTimer = useRef<ReturnType<typeof setTimeout> | null>(null), [confirmDissolve, setConfirmDissolve] = useState(false);
  const [forkOpen, setForkOpen] = useState(false);
  const [forkName, setForkName] = useState("");
  const [forkDesc, setForkDesc] = useState("");
  const [forkQuotaMb, setForkQuotaMb] = useState("256");
  const [forkPrivacy, setForkPrivacy] = useState<Drawer["ai_privacy_mode"]>(drawer.ai_privacy_mode);
  const [forkIncludeAssets, setForkIncludeAssets] = useState(true);
  const [forkIncludeWiki, setForkIncludeWiki] = useState(true);
  const [relayTarget, setRelayTarget] = useState<Asset | null>(null), [relayUserIds, setRelayUserIds] = useState<string[]>([]);
  const [relayMode, setRelayMode] = useState<"temp_share" | "dept_handoff" | "public_promote">("temp_share"), [relayNoteText, setRelayNoteText] = useState("");
  const [relayExpires, setRelayExpires] = useState("7"), [relayRiskConfirm, setRelayRiskConfirm] = useState(false);
  const [newColName, setNewColName] = useState(""), [newColKind, setNewColKind] = useState<"general" | "gallery" | "customer" | "worklog">("general");
  const [subjectType, setSubjectType] = useState<"user" | "department" | "group">("user"), [subjectId, setSubjectId] = useState("");
  const [grantRole, setGrantRole] = useState("editor"), [grantDays, setGrantDays] = useState(""), [collectionRulesRevision, setCollectionRulesRevision] = useState(0);
  const canUpload = drawer.capabilities.includes("upload"), canManageMembers = drawer.capabilities.includes("invite_member");
  const canKick = drawer.capabilities.includes("kick_member"), canManageCol = drawer.capabilities.includes("manage_collection");
  const canConfigureDrawer = drawer.capabilities.includes("manage_quota") || drawer.owner_user_id === currentUser.id;
  const colNameById = new Map(collections.map((c) => [c.id, c.name]));
  const loadWikiDetail = async (pageId: string) => {
    const req = { pageId };
    wikiRequest.current = req; setSelectedWikiId(pageId); setWikiLoading(true);
    try {
      const detail = await api.getWikiPage(token, pageId);
      if (wikiRequest.current !== req) return;
      if (detail.id !== pageId || detail.drawer_id !== drawer.id) throw new Error("知识页不存在或无权访问");
      setWikiDetail(detail); setWikiDraftMd(detail.content_md); setWikiLockDraft(detail.locked_by_human); setEditingWiki(false);
    } catch (e) {
      if (wikiRequest.current !== req) return;
      setWikiDetail(null); toast.error((e as Error).message || "加载知识页失败");
    } finally { if (wikiRequest.current === req) setWikiLoading(false); }
  };
  const loadWorkspace = async (silent = false, searchOverride?: string) => {
    const scope = activeWorkspace.current;
    if (scope.token !== token || scope.drawerId !== drawer.id || scope.collectionId !== selectedColId) return;
    const reqId = ++workspaceRequest.current;
    if (silent) setRefreshing(true); else setLoading(true);
    try {
      const canView = drawer.capabilities.includes("view_meta");
      const [cols, assetList, subList, wikiList, grantList, subs] = await Promise.all([
        api.listCollections(token, drawer.id),
        api.listAssets(token, drawer.id, selectedColId, (searchOverride ?? searchQ) || undefined, "published"),
        api.listAssets(token, drawer.id, selectedColId, undefined, "submissions"),
        api.listDrawerWiki(token, drawer.id),
        canView ? api.listDrawerGrants(token, drawer.id) : Promise.resolve<DrawerGrant[]>([]),
        drawer.drawer_type !== "personal" ? api.listSubscriptions(token) : Promise.resolve([]),
      ]);
      if (workspaceRequest.current !== reqId) return;
      const inView = (a: Asset) => a.drawer_id === drawer.id && (!selectedColId || a.collection_id === selectedColId);
      const published = assetList.filter((a) => inView(a) && a.publish_status === "published");
      setCollections(cols); setAssets(published); setSubmissions(subList.filter((a) => inView(a) && a.publish_status !== "published"));
      const { assetId, pageId } = pendingJump.current;
      if (assetId) {
        pendingJump.current.assetId = null; onAssetJumpHandled?.();
        const target = published.find((a) => a.id === assetId);
        if (target) void openPreview(target); else toast.error("文件不存在或无权访问");
      }
      if (pageId) { pendingJump.current.pageId = null; if (!wikiList.some((w) => w.id === pageId)) toast.error("知识页不存在或无权访问"); }
      setWikiPages(wikiList); setSubId(subs.find((s) => s.drawer_id === drawer.id && s.is_enabled)?.id ?? null);
      if (canView) setGrants(grantList);
      if (wikiList.length > 0) {
        const prev = wikiRequest.current.pageId;
        await loadWikiDetail(prev && wikiList.some((w) => w.id === prev) ? prev : wikiList[0].id);
      } else { wikiRequest.current = { pageId: null }; setSelectedWikiId(null); setWikiDetail(null); setWikiLoading(false); }
    } catch (e) {
      if (workspaceRequest.current !== reqId) return;
      setCollections([]); setAssets([]); setSubmissions([]); setGrants([]); setSubId(null); setSelectedAssetIds([]); setPreviewAsset(null); setWikiPages([]);
      wikiRequest.current = { pageId: null }; setSelectedWikiId(null); setWikiDetail(null); setWikiLoading(false);
      toast.error((e as Error).message || "加载空间内容失败");
    } finally { if (workspaceRequest.current === reqId) { setLoading(false); setRefreshing(false); } }
  };
  useEffect(() => { activeWorkspace.current = { token, drawerId: drawer.id, collectionId: selectedColId }; void loadWorkspace(); return () => { workspaceRequest.current++; }; }, [token, drawer.id, selectedColId]);
  useEffect(() => { setNotifyMode("members"); }, [drawer.id]);
  useEffect(() => { if (eventTick > 0) void loadWorkspace(true); }, [eventTick]);
  useEffect(() => () => { if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current); }, []);
  const reloadAll = async () => { await loadWorkspace(true); await onRefreshAll(); };
  const uploadBatchFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList);
    if (!files.length) return;
    if (uploadingRef.current) return toast.info("上一批文件还在上传中，请稍候");
    uploadingRef.current = true;
    let okCount = 0, autoCreated = false;
    setUploadState({ total: files.length, current: 1, done: 0, name: files[0].name });
    try {
      for (let i = 0; i < files.length; i++) {
        setUploadState({ total: files.length, current: i + 1, done: i, name: files[i].name });
        const created = await api.uploadAsset(token, drawer.id, files[i], selectedColId, "Web 控制台上传", notifyMode);
        if (created.publish_status !== "published") autoCreated = true;
        okCount++;
        setUploadState({ total: files.length, current: i + 1, done: i + 1, name: files[i].name });
      }
      toast.success(autoCreated ? `已提交 ${okCount} 个文件等待审批（后台正在做轻量识图摘要供审批员查阅，未过审不会进入公共列表）` : `已上传 ${okCount} 个文件，后台正在自动分类打标与建立索引`);
      await reloadAll();
    } catch (err) { toast.error((err as Error).message || "上传失败"); if (okCount > 0) await loadWorkspace(true); }
    finally { uploadingRef.current = false; setUploadState(null); }
  };
  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => { if (e.target.files?.length) await uploadBatchFiles(e.target.files); e.target.value = ""; };
  const handleUploadNewVersion = (asset: Asset, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    void runBusy(`version-${asset.id}`, async () => {
      try {
        const updated = await api.uploadAssetVersion(token, asset.id, file, `上传 v${asset.current_version_num + 1} 更新`);
        toast.success(updated.publish_status !== "published" ? `《${asset.title}》已提交新版 v${asset.current_version_num + 1} 并重新进入审批流程` : `《${asset.title}》已更新至 v${asset.current_version_num + 1}，后台正在更新索引`);
        await reloadAll();
      } catch (err) { toast.error((err as Error).message || "上传新版本失败"); } finally { e.target.value = ""; }
    });
  };
  const handleDeleteDraft = (asset: Asset) => runBusy(`del-${asset.id}`, async () => { await api.deleteAsset(token, asset.id); toast.success(`已删除草稿《${asset.title}》并释放空间配额`); await reloadAll(); });
  const handleTriggerIngest = (asset: Asset) => runBusy(`ingest-${asset.id}`, async () => {
    const res = await api.triggerIngest(token, asset.id, true); toast.success(`《${asset.title}》已完成分类索引与 Wiki 编译（生成 ${res.chunks_created} 个切片）`); await loadWorkspace(true);
  });
  const handleReclassifyAsset = (asset: Asset, newColId: string) => runBusy(`reclass-${asset.id}`, async () => {
    await api.updateAsset(token, asset.id, { collection_id: newColId || null });
    toast.success(`已调整《${asset.title}》所属分类${newColId ? ` → ${colNameById.get(newColId) || ""}` : " → 未分类"}`); await loadWorkspace(true);
  });
  const handleToggleAutoWiki = () => runBusy("auto-wiki", async () => {
    const next = !drawer.auto_compile_wiki;
    await api.updateDrawer(token, drawer.id, { auto_compile_wiki: next });
    toast.success(next ? "已开启「上传自动编译 Wiki」：后续上传将自动同步增量更新百科页" : "已切换为「轻量省流模式」：上传仅执行自动分类+打标+压缩识图+索引，按需再编译 Wiki"); await onRefreshAll();
  });
  const handleCompileDrawerWiki = () => runBusy("compile-wiki", async () => {
    const res = await api.compileDrawerWiki(token, drawer.id, false);
    toast.success(`Wiki 增量编译完成：新编译 ${res.compiled_count} 个文件，跳过已入编 ${res.skipped_count} 个文件`); await loadWorkspace(true);
  });
  const openPreview = async (asset: Asset) => {
    setPreviewAsset(asset); setPreviewText(null); setPreviewImgLoaded(false);
    if (asset.mime_type.startsWith("text/") || asset.mime_type === "application/json" || asset.title.endsWith(".md")) {
      setPreviewTextLoading(true);
      try { const res = await fetch(api.assetPreviewUrl(asset)); if (!res.ok) throw new Error(`HTTP ${res.status}`); setPreviewText((await res.text()).slice(0, 50_000)); }
      catch { setPreviewText("文本预览加载失败，请稍后重试"); } finally { setPreviewTextLoading(false); }
    }
  };
  const openLineage = async (assetId: string) => {
    setLineageAssetId(assetId); setLineageLoading(true);
    try { setLineageData(await api.traceLineage(token, assetId)); }
    catch (err) { toast.error((err as Error).message || "血缘溯源加载失败"); }
    finally { setLineageLoading(false); setLineageAssetId(null); }
  };
  const loadPromoteCols = async (targetDrawerId: string, sourceAssetId?: string) => {
    setPromoteDrawerId(targetDrawerId); setPromoteCols([]); setPromoteColId(""); setPromoteCheck(null); setPromoteStrategy("smart");
    const assetId = sourceAssetId || promoteTarget?.id;
    if (!targetDrawerId) return;
    setPromoteColsLoading(true);
    try {
      const [cols, chk] = await Promise.all([api.listCollections(token, targetDrawerId), assetId ? api.checkPromoteConflict(token, assetId, targetDrawerId) : Promise.resolve(null)]);
      setPromoteCols(cols); setPromoteColId(chk?.existing_collection_id || cols[0]?.id || ""); setPromoteCheck(chk);
      if (chk?.status === "title_conflict") setPromoteStrategy("merge_version");
    } catch (err) { toast.error((err as Error).message || "加载目标分类失败"); } finally { setPromoteColsLoading(false); }
  };
  const loadMoveCols = async (targetDrawerId: string) => {
    setMoveDrawerId(targetDrawerId); setMoveCols([]); setMoveColId("");
    if (!targetDrawerId) return;
    setMoveColsLoading(true);
    try { setMoveCols((await api.listCollections(token, targetDrawerId)).filter((c) => c.has_access)); }
    catch (err) { toast.error((err as Error).message || "加载目标分类失败"); } finally { setMoveColsLoading(false); }
  };
  const runBatchMove = async (items: Asset[], targetDrawerId: (a: Asset) => string, sourceDrawerId: (a: Asset) => string, colId: (a: Asset) => string | null, errLabel: string) => {
    const ok: Asset[] = [], failed: string[] = [];
    for (const a of items) {
      try { await api.moveAsset(token, a.id, { expected_source_drawer_id: sourceDrawerId(a), target_drawer_id: targetDrawerId(a), target_collection_id: colId(a) }); ok.push(a); }
      catch (err) { failed.push(`${a.title}: ${(err as Error).message || errLabel}`); }
    }
    return { ok, failed };
  };
  const openMoveModal = (targets: Asset[]) => {
    const eligible = targets.filter((a) => canMoveAsset(a, drawer, currentUser.id));
    if (!eligible.length) return;
    setMoveTargets(eligible); setMoveDrawerId(""); setMoveCols([]); setMoveColId("");
    const candidate = allAccessibleDrawers.find((d) => d.id !== drawer.id && d.capabilities.includes("upload"));
    if (candidate) void loadMoveCols(candidate.id);
  };
  const handleMoveSubmit = () => runBusy("move-assets", async () => {
    const target = allAccessibleDrawers.find((d) => d.id === moveDrawerId);
    if (!target || !moveTargets.length) return;
    const { ok, failed } = await runBatchMove(moveTargets, () => target.id, (a) => a.drawer_id, () => moveColId || null, "移动失败");
    setMoveTargets([]); setSelectedAssetIds((sel) => sel.filter((id) => !ok.some((a) => a.id === id)));
    if (ok.length) {
      if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current);
      if (target.publish_policy === "pre_audit") { setMoveUndo(null); setMoveUndoSourceDrawerId(null); toast.success(`已移动 ${ok.length} 个文件，目标空间会先进入审批流程，审批期间无法撤销。`); }
      else {
        setMoveUndo(ok); setMoveUndoSourceDrawerId(target.id);
        moveUndoTimer.current = setTimeout(() => { setMoveUndo(null); setMoveUndoSourceDrawerId(null); }, 8000);
        toast.success(`已移动 ${ok.length} 个文件，可在 8 秒内撤销。`);
      }
      await reloadAll();
    }
    if (failed.length) toast.error(`${failed.length} 个文件未移动：${failed.join("；")}`);
  });
  const handleUndoMove = () => runBusy("undo-move", async () => {
    const snapshots = moveUndo, expectedSource = moveUndoSourceDrawerId;
    if (!snapshots?.length || !expectedSource) return;
    if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current);
    setMoveUndo(null); setMoveUndoSourceDrawerId(null);
    const { ok, failed } = await runBatchMove(snapshots, () => drawer.id, () => expectedSource, (a) => a.collection_id, "撤销失败");
    if (ok.length) { toast.success(`已撤销 ${ok.length} 个文件的移动。`); await reloadAll(); }
    if (failed.length) toast.error(`${failed.length} 个文件无法撤销：${failed.join("；")}`);
  });
  const openPromoteModal = (asset: Asset) => {
    setPromoteTarget(asset); setPromoteDrawerId(""); setPromoteCols([]); setPromoteColId(""); setPromoteCheck(null); setPromoteStrategy("smart");
    const candidate = allAccessibleDrawers.find((d) => d.id !== drawer.id && d.capabilities.includes("upload"));
    if (candidate) void loadPromoteCols(candidate.id, asset.id);
  };
  const handlePromoteSubmit = () => runBusy("promote", async () => {
    if (!promoteTarget) return;
    const strategy = promoteCheck?.status === "identical_exists" && promoteColId && promoteColId !== promoteCheck.existing_collection_id ? "reclassify_if_identical" : promoteStrategy;
    const forked = await api.promoteAsset(token, promoteTarget.id, { target_drawer_id: promoteDrawerId, target_collection_id: promoteColId || null, conflict_strategy: strategy, commit_message: promoteMsg });
    if (strategy !== "reclassify_if_identical") await api.triggerIngest(token, forked.id);
    toast.success(strategy === "reclassify_if_identical" ? `已将目标空间现有《${promoteTarget.title}》移动至新子分类`
      : promoteCheck?.status === "origin_upgradeable" ? `已将《${promoteTarget.title}》同源升版为 v${forked.current_version_num}（含 Git Diff，复用 AI 缓存）`
      : `已将《${promoteTarget.title}》投递至目标空间，完整保留最源头血缘并零成本复用 AI 提取缓存`);
    setPromoteTarget(null); await reloadAll();
  });
  const openRelayModal = (asset: Asset) => { setRelayTarget(asset); setRelayUserIds([]); setRelayMode("temp_share"); setRelayNoteText(""); setRelayExpires("7"); setRelayRiskConfirm(false); };
  const handleRelaySubmit = () => {
    if (!relayTarget) return;
    if (!relayUserIds.length) return toast.info("请至少选择一位接收同事");
    if (drawer.drawer_type === "personal" && !relayRiskConfirm) return toast.info("个人私有空间接力属于高风险操作，请先确认风险提示");
    void runBusy("relay", async () => {
      const res = await api.createRelay(token, { asset_id: relayTarget.id, recipient_user_ids: relayUserIds, relay_mode: relayMode, recommendation_note: relayNoteText.trim(), expires_days: Number(relayExpires) || 7, confirm_risk: relayRiskConfirm });
      toast.success(`已向 ${res.count} 位同事发出接力推荐（短码 #${res.items[0]?.short_code || ""}），对方可在待办/飞书卡片采纳、反馈或转发`);
      setRelayTarget(null); await onRefreshAll();
    });
  };
  const handleCreateCollection = (e: React.FormEvent) => {
    e.preventDefault(); if (!newColName.trim()) return toast.info("请输入新分类名称");
    void runBusy("new-col", async () => { await api.createCollection(token, drawer.id, { name: newColName.trim(), collection_kind: newColKind }); setNewColName(""); toast.success(`已创建分类【${newColName.trim()}】`); await loadWorkspace(true); });
  };
  const handleGrantSubmit = (e: React.FormEvent) => {
    e.preventDefault(); if (!subjectId) return toast.info("请选择要授权的对象");
    void runBusy("grant", async () => {
      await api.upsertDrawerGrant(token, drawer.id, { subject_type: subjectType, subject_id: subjectId, role: grantRole, expires_days: grantDays ? Number(grantDays) : null });
      toast.success("成员/组织授权已更新，权限即时生效"); setSubjectId(""); setGrantDays(""); await loadWorkspace(true);
    });
  };
  const handleKick = (g: DrawerGrant) => runBusy(`kick-${g.id}`, async () => {
    await api.kickMember(token, drawer.id, g.id); setCollectionRulesRevision((r) => r + 1); toast.success(`已撤销【${g.subject_label}】的空间授权及分类放行`); await loadWorkspace(true);
  });
  const handleDissolveConfirm = () => runBusy("dissolve", async () => {
    const res = await api.dissolveDrawer(token, drawer.id); setConfirmDissolve(false); toast.success(`空间已解散，已回收 ${formatBytes(res.reclaimed_bytes)} 空间`); await onRefreshAll();
  });
  const openForkModal = () => {
    setForkName(`${drawer.name} · 派生`);
    setForkDesc(`派生自「${drawer.name}」`);
    setForkQuotaMb("256");
    setForkPrivacy(drawer.ai_privacy_mode);
    setForkIncludeAssets(true);
    setForkIncludeWiki(true);
    setForkOpen(true);
  };
  const handleForkSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!forkName.trim()) return toast.info("请输入新空间名称");
    void runBusy("fork-drawer", async () => {
      const res = await api.forkDrawer(token, drawer.id, {
        name: forkName.trim(),
        description: forkDesc.trim(),
        carve_quota_mb: Math.max(10, Number(forkQuotaMb) || 256),
        ai_privacy_mode: forkPrivacy,
        include_assets: forkIncludeAssets,
        include_wiki: forkIncludeWiki,
      });
      setForkOpen(false);
      toast.success(`已派生空间【${res.drawer.name}】，继承 ${res.copied_assets} 份文件（保留最源头 Origin 血缘）`);
      await onRefreshAll();
    });
  };
  const handleSaveWikiEdit = () => runBusy("wiki-save", async () => {
    if (!wikiDetail) return; await api.editWikiPage(token, wikiDetail.id, { content_md: wikiDraftMd, locked_by_human: wikiLockDraft, change_summary: wikiSummaryDraft });
    toast.success("Wiki 页面已保存新修订并刷新索引"); await loadWorkspace(true);
  });
  const handleToggleWikiLock = () => runBusy("wiki-lock", async () => {
    if (!wikiDetail) return; const next = !wikiDetail.locked_by_human;
    await api.editWikiPage(token, wikiDetail.id, { content_md: wikiDetail.content_md, locked_by_human: next, change_summary: next ? "开启人工锁定保护" : "解除人工锁定" });
    toast.success(next ? "已开启人工锁定：AI 后续仅能提交候选修订" : "已解除人工锁定：AI 可直接增量编译本页"); await loadWikiDetail(wikiDetail.id);
  });
  const handleWikiCandidateDecision = (revId: string, decision: "approve" | "reject") => runBusy(`cand-${revId}-${decision}`, async () => {
    if (!wikiDetail?.can_review || !wikiDetail.revisions.some((r) => r.id === revId && r.status === "candidate_pending")) return;
    await api.decideWikiCandidate(token, revId, decision, `Web 端${decision === "approve" ? "合入" : "驳回"}候选修订`);
    toast.success(decision === "approve" ? "已合入 AI 候选修订" : "已驳回候选修订"); await loadWorkspace(true);
  });
  const rollbackAsset = (assetId: string, version: number) => runBusy(`restore-${version}`, async () => {
    const updated = await api.rollbackAssetVersion(token, assetId, version);
    toast.success(updated.publish_status === "published" ? `已将 v${version} 恢复为新版本 v${updated.current_version_num}` : "已从历史版本恢复，等待审批");
    await Promise.all([openLineage(assetId), loadWorkspace(true), onRefreshAll()]);
  });
  const handleWikiRollback = (revId: string) => runBusy(`rollback-${revId}`, async () => {
    if (!wikiDetail?.can_rollback || revId === wikiDetail.current_revision_id || !wikiDetail.revisions.some((r) => r.id === revId && r.status === "committed")) return;
    await api.rollbackWikiPage(token, wikiDetail.id, revId); toast.success("已回滚至所选历史修订"); await loadWorkspace(true);
  });
  const runSearch = () => void runBusy("search", async () => void (await loadWorkspace(true)));
  const quotaPct = Math.min(100, Math.round(((drawer.quota.used_bytes + drawer.quota.allocated_to_children_bytes) / Math.max(1, drawer.quota.quota_limit_bytes)) * 100));
  const privacy = PRIVACY[drawer.ai_privacy_mode] || [`AI 隐私: ${drawer.ai_privacy_mode}`, "gray"];
  const searchableDrawers = allAccessibleDrawers.filter((d) => d.id !== drawer.id && d.capabilities.includes("upload"));
  const selectableAssetIds = assets.filter((a) => canMoveAsset(a, drawer, currentUser.id)).map((a) => a.id);
  const selectedAssets = assets.filter((a) => selectedAssetIds.includes(a.id) && canMoveAsset(a, drawer, currentUser.id));
  const relayCandidates = users.filter((u) => u.id !== currentUser.id && u.status !== "disabled");
  const tabs = [
    { key: "files", label: "文件与图库", count: assets.length, Icon: FileText },
    { key: "wiki", label: "LLM Wiki 知识页", count: wikiPages.length, Icon: BookOpen },
    { key: "members", label: "成员与动态权限", count: grants.length, Icon: Shield },
  ] as const;
  const wikiGroups = [
    { label: "按子分类目录专题页", items: wikiPages.filter((w) => w.page_type !== "index" && w.page_type !== "log" && w.collection_id) },
    { label: "通用/未分类知识页", items: wikiPages.filter((w) => w.page_type !== "index" && w.page_type !== "log" && !w.collection_id) },
    { label: "总目录与变更时间线", items: wikiPages.filter((w) => w.page_type === "index" || w.page_type === "log") },
  ].filter((g) => g.items.length > 0);
  const subjectOptions: Array<[string, string]> = subjectType === "user" ? users.map((u) => [u.id, `${u.display_name} (@${u.username})`])
    : subjectType === "department" ? departments.map((d) => [d.id, d.name]) : groups.map((g) => [g.id, g.name]);
  const openWikiRef = (ref: NonNullable<Asset["related_wiki_refs"]>[number]) => {
    if (ref.is_same_drawer && !embedded) { setTab("wiki"); setSelectedWikiId(ref.wiki_page_id); void loadWikiDetail(ref.wiki_page_id); }
    else onJumpToWiki?.(ref.drawer_id, ref.wiki_page_id);
  };
  const versionUpload = (asset: Asset, isBusy: boolean, label: string, variant: "outline" | "primary-soft" = "outline") => (
    <label className={cn(btnClass(variant, "xs"), isBusy && "pointer-events-none opacity-55")}>
      {isBusy ? <Spinner className="h-3.5 w-3.5" /> : ico(GitCommit)}{isBusy ? "上传中…" : label}
      <input type="file" className="hidden" disabled={isBusy} onChange={(e) => handleUploadNewVersion(asset, e)} />
    </label>
  );
  const identicalDiffCol = promoteCheck?.status === "identical_exists" && promoteColId && promoteColId !== promoteCheck.existing_collection_id;
  return (
    <div className={embedded ? "space-y-3" : "space-y-4"}>
      {!embedded && (
      <header>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-semibold tracking-tight text-slate-900">{drawer.name}</h2>
              <Badge tone="blue">{TYPE_LABEL[drawer.drawer_type] || "公司公共空间"}</Badge>
              {drawer.forked_from_drawer_id && <Badge tone="purple"><GitBranch className="h-3 w-3" strokeWidth={1.75} /> 派生空间</Badge>}
              <Badge tone={privacy[1]}>{privacy[0]}</Badge>
              <Badge tone="green">我的角色: {ROLE_LABELS[drawer.effective_role || ""] || "受限角色"}</Badge>
              <Badge tone={drawer.auto_compile_wiki ? "indigo" : "amber"}>{drawer.auto_compile_wiki ? "Wiki: 上传自动编译" : "省流模式: 自动分类+打标 (按需Wiki)"}</Badge>
              {canConfigureDrawer && <Button variant="outline" size="xs" className="rounded-full" loading={busy === "auto-wiki"} onClick={() => void handleToggleAutoWiki()}>{drawer.auto_compile_wiki ? "切回省流按需" : "开启自动编Wiki"}</Button>}
              {(drawer.drawer_type !== "personal" || drawer.owner_user_id === currentUser.id) && (
                <Button variant="outline" size="xs" className="rounded-full" icon={ico(GitBranch)} onClick={openForkModal}>派生空间 (Fork)</Button>
              )}
              {drawer.drawer_type !== "personal" && (
                <Button variant={subId ? "primary" : "outline"} size="xs" className="rounded-full" loading={busy === "sub-drawer"} icon={subId ? ico(Bell) : ico(BellOff)}
                  onClick={() => void runBusy("sub-drawer", async () => {
                    if (subId) { await api.deleteSubscription(token, subId); setSubId(null); toast.info(`已取消关注【${drawer.name}】的动态`); }
                    else { setSubId((await api.createSubscription(token, { drawer_id: drawer.id })).id); toast.success(`已关注【${drawer.name}】的动态`); }
                  })}>
                  {subId ? "已关注动态" : "关注动态"}
                </Button>
              )}
            </div>
            <p className="mt-1 text-sm text-slate-500">{drawer.description || "暂无空间说明"}</p>
          </div>
          <div className="min-w-[220px] sm:w-[240px]">
            <div className="flex justify-between text-xs text-slate-600"><span>空间配额</span><span className="font-semibold text-slate-900">{formatBytes(drawer.quota.used_bytes)} / {formatBytes(drawer.quota.quota_limit_bytes)}</span></div>
            <Progress value={quotaPct} tone={quotaPct >= 90 ? "red" : quotaPct >= 70 ? "amber" : "blue"} className="mt-1.5" label="空间配额已使用比例" />
            <div className="mt-1 text-right text-[11px] text-slate-500">已使用 {quotaPct}%</div>
          </div>
        </div>
        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-black/[0.05] pt-3">
          <div className="ui-tabs" role="tablist" aria-label="空间内容视图">
            {tabs.map(({ key, label, count, Icon }) => (
              <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)} className={cn("ui-tab flex items-center gap-1.5", tab === key && "ui-tab-active")}>
                <Icon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /> {label}
                <span className={cn("rounded-full px-1.5 text-[11px] font-semibold leading-none tabular-nums", tab === key ? "bg-black/[0.06] text-slate-900" : "text-slate-500")}>{count}</span>
              </button>
            ))}
          </div>
          {drawer.drawer_type === "collab" && drawer.owner_user_id === currentUser.id && <Button variant="danger-outline" icon={ico(Trash2)} onClick={() => setConfirmDissolve(true)}>解散并回收空间</Button>}
        </div>
      </header>
      )}
      {uploadState && (
        <div className="ui-slide-up rounded-xl border border-blue-200/70 bg-blue-50/70 px-4 py-3">
          <div className="flex items-center justify-between gap-3 text-xs text-blue-800">
            <span className="flex min-w-0 items-center gap-2"><Spinner className="h-3.5 w-3.5" /><span className="truncate">正在上传并自动分类 / 压缩识图 / 打标 ({uploadState.current}/{uploadState.total})：{uploadState.name}</span></span>
            <span className="shrink-0 font-semibold">{Math.round((uploadState.done / uploadState.total) * 100)}%</span>
          </div>
          <Progress value={Math.max(4, Math.round((uploadState.done / uploadState.total) * 100))} className="mt-2 h-1.5" />
          <div className="mt-1 text-[11px] text-blue-600">上传完成后将自动触发 AI 分类、打标、检索切片与血缘建档，请勿关闭页面…</div>
        </div>
      )}
      {tab === "files" && (
        <div className="ui-fade-in grid grid-cols-1 gap-4 lg:grid-cols-4">
          <Card className="h-fit p-3">
            <h3 className="ui-group-label px-1">子分类目录</h3>
            <div className="mt-2 space-y-1">
              {[{ id: null, name: "全部文件" }, ...collections].map((c) => {
                const isAuto = Boolean((c as Collection).custom_schema_json?.auto_created), selected = selectedColId === c.id;
                return (
                  <button key={c.id ?? "all"} type="button" onClick={() => { if (!selected) { setAssets([]); setSubmissions([]); setSelectedAssetIds([]); setSelectedColId(c.id); } }}
                    className={cn("ui-row flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-sm", selected ? "bg-black/[0.05] font-semibold text-slate-900" : "text-slate-700")}>
                    <span className="truncate">{c.name}</span>
                    {"collection_kind" in c && (
                      <div className="flex shrink-0 items-center gap-1">{isAuto && <Badge tone="purple" className="rounded px-1 py-0.5 text-[11px]">AI自动</Badge>}<span className="text-[11px] text-slate-500">{COLLECTION_KIND_LABEL[c.collection_kind] || "分类"}</span></div>
                    )}
                  </button>
                );
              })}
            </div>
            {canManageCol && (
              <form onSubmit={handleCreateCollection} className="mt-4 space-y-2 border-t border-black/[0.05] pt-3">
                <div className="flex items-center gap-1.5 text-xs font-medium text-slate-600"><FolderPlus className="h-3.5 w-3.5" strokeWidth={1.75} /> 自定义新分类</div>
                <Input value={newColName} onChange={(e) => setNewColName(e.target.value)} placeholder="如：华东客户资料" disabled={busy === "new-col"} className="ui-input-sm" />
                <div className="flex gap-1.5">
                  <Select value={newColKind} onChange={(e) => setNewColKind(e.target.value as typeof newColKind)} disabled={busy === "new-col"} className="ui-input-sm flex-1">
                    {Object.entries(COLLECTION_KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                  </Select>
                  <Button type="submit" variant="dark" size="xs" loading={busy === "new-col"}>添加</Button>
                </div>
              </form>
            )}
          </Card>
          <Card
            onDragEnter={(e) => { if (canUpload) { e.preventDefault(); setDragOver(true); } }}
            onDragOver={(e) => { if (canUpload) { e.preventDefault(); e.dataTransfer.dropEffect = "copy"; } }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false); }}
            onDrop={(e) => { if (!canUpload) return; e.preventDefault(); setDragOver(false); if (e.dataTransfer.files?.length) void uploadBatchFiles(e.dataTransfer.files); }}
            className={cn("relative p-4 transition-all lg:col-span-3", dragOver && "border-blue-400 bg-blue-50/40 ring-2 ring-blue-300/60")}>
            {dragOver && <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-[18px] bg-blue-50/80 text-sm font-semibold text-blue-700"><Upload className="mr-2 h-5 w-5" strokeWidth={1.75} /> 松开鼠标，上传到当前空间</div>}
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-1 items-center gap-2">
                <div className="relative max-w-sm flex-1">
                  <Search className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" strokeWidth={1.75} />
                  <Input value={searchQ} onChange={(e) => setSearchQ(e.target.value)} placeholder="按文件名筛选（回车搜索）" onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); runSearch(); } }} className="py-1.5 pl-8 pr-8" />
                  {searchQ && <CloseButton className="absolute right-1.5 top-1.5 p-1 [&>svg]:h-3.5 [&>svg]:w-3.5" label="清空搜索关键词" onClick={() => { setSearchQ(""); void runBusy("search", async () => void (await loadWorkspace(true, ""))); }} />}
                </div>
                <Button variant="outline" loading={busy === "search"} onClick={runSearch}>搜索</Button>
                {refreshing && <span className="flex items-center gap-1 text-xs text-slate-500"><Spinner className="h-3 w-3" /> 同步中…</span>}
              </div>
              <div className="flex items-center gap-2">
                <div className="ui-tabs">
                  {([["list", List, "列表视图"], ["gallery", Grid, "图库瀑布流"]] as const).map(([mode, Icon, label]) => (
                    <button key={mode} type="button" onClick={() => setViewMode(mode)} aria-label={label} title={label} className={cn("ui-tab ui-press p-1.5", viewMode === mode && "ui-tab-active")}><Icon className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /></button>
                  ))}
                </div>
                {canUpload && (
                  <>
                    <input ref={uploadInputRef} type="file" multiple className="hidden" onChange={handleUpload} />
                    <Select aria-label="审批通过后通知" title="若空间需要审批，将先只通知审批管理层；审批通过发布后才按此选项分发" value={notifyMode} onChange={(e) => setNotifyMode(e.target.value as typeof notifyMode)} disabled={uploading} className="ui-input-sm w-auto">
                      <option value="members">通过后通知：管理与已订阅成员</option>
                      <option value="silent">通过后通知：静默归档（不打扰）</option>
                      {drawer.drawer_type !== "personal" && <><option value="groups">通过后通知：已授权群</option><option value="members_and_groups">通过后通知：全公司成员与已授权群</option></>}
                    </Select>
                    <Button variant="primary" size="md" loading={uploading} icon={ico(Upload, "h-4 w-4")} onClick={() => uploadInputRef.current?.click()}>{uploading ? `正在上传 ${uploadState?.current}/${uploadState?.total}…` : "上传图片 / 文档（支持多选）"}</Button>
                  </>
                )}
              </div>
            </div>
            {viewMode === "list" && selectableAssetIds.length > 0 && (
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.05] pt-3">
                <label className="flex items-center gap-2 text-xs text-slate-700">
                  <input type="checkbox" aria-label="全选可移动文件" checked={selectableAssetIds.every((id) => selectedAssetIds.includes(id))} onChange={(e) => setSelectedAssetIds((sel) => (e.target.checked ? Array.from(new Set([...sel, ...selectableAssetIds])) : sel.filter((id) => !selectableAssetIds.includes(id))))} />
                  可移动文件 {selectedAssets.length} / {selectableAssetIds.length} 已选
                </label>
                <div className="flex items-center gap-2">
                  <Button size="xs" variant="primary-soft" disabled={!selectedAssets.length} icon={ico(FolderPlus)} onClick={() => openMoveModal(selectedAssets)}>移动所选文件</Button>
                  {selectedAssetIds.length > 0 && <Button size="xs" variant="soft" onClick={() => setSelectedAssetIds([])}>清除选择</Button>}
                </div>
              </div>
            )}
            {moveUndo && (
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                <span>刚移动了 {moveUndo.length} 个文件。</span><Button size="xs" variant="outline" disabled={!!busy} onClick={() => void handleUndoMove()}>撤销移动</Button>
              </div>
            )}
            {loading ? (
              <div className="space-y-3 py-1" aria-label="正在加载资产">
                {[0, 1, 2, 3].map((i) => <div key={i} className="flex items-center gap-3 rounded-xl p-3"><Skeleton className="h-10 w-10 rounded-xl" /><div className="flex-1 space-y-2"><Skeleton className="h-3 w-1/3" /><Skeleton className="h-3 w-1/2" /></div><Skeleton className="h-6 w-16" /></div>)}
              </div>
            ) : !assets.length ? (
              <EmptyState icon={FileText} className="ui-fade-in">
                <div className="text-sm text-slate-500">{canUpload ? "当前分类暂无文件，可直接拖拽或点击右上角“上传图片 / 文档”。" : "当前分类暂无文件（你当前只有查看权限）。"}</div>
                {!drawer.auto_compile_wiki && <div className="mt-1 text-xs text-slate-500">（默认开启轻量省流：自动压缩大图送 AI 识图 + 自动分类/新建子分类 + 自动打标，不自动消耗 Token 编译 Wiki）</div>}
              </EmptyState>
            ) : viewMode === "gallery" ? (
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 md:grid-cols-4">
                {assets.map((a) => (
                  <div key={a.id} className="ui-card ui-lift group overflow-hidden">
                    <div onClick={() => void openPreview(a)} className="relative flex h-36 cursor-pointer items-center justify-center overflow-hidden bg-slate-50">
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
                        {canMoveAsset(a, drawer, currentUser.id) && <button type="button" onClick={() => openMoveModal([a])} className="ui-press rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 transition hover:bg-blue-50">移动</button>}
                        <button type="button" onClick={() => void openLineage(a.id)} className="ui-press rounded px-1.5 py-0.5 text-[11px] font-medium text-blue-600 transition hover:bg-blue-50">溯源</button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="divide-y divide-black/[0.05]">
                {assets.map((a) => {
                  const meta = a.extracted_metadata_json, clsMeta = meta?.classification, visComp = meta?.vision_compression;
                  const isAutoCls = clsMeta?.mode?.startsWith("ai_") || clsMeta?.mode === "rule_created";
                  const colLabel = a.collection_id ? colNameById.get(a.collection_id) || clsMeta?.collection_name || "已归类" : "未分类";
                  const moveable = canMoveAsset(a, drawer, currentUser.id);
                  return (
                    <div key={a.id} className="flex flex-wrap items-center justify-between gap-3 rounded-xl px-2 py-3 transition-colors hover:bg-black/[0.03]">
                      <div className="flex min-w-0 items-center gap-3">
                        {moveable && <input type="checkbox" aria-label={`选择文件 ${a.title}`} checked={selectedAssetIds.includes(a.id)} onChange={(e) => setSelectedAssetIds((sel) => (e.target.checked ? [...sel, a.id] : sel.filter((id) => id !== a.id)))} />}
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
                                    <button key={ref.wiki_page_id} type="button" onClick={() => openWikiRef(ref)}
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
                          <Select aria-label="调整分类" title="手动调整所属子分类" value={a.collection_id || ""} disabled={busy === `reclass-${a.id}`} onChange={(e) => void handleReclassifyAsset(a, e.target.value)} className="ui-input-sm w-auto py-1 text-xs">
                            <option value="">未分类</option>{collections.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                          </Select>
                        )}
                        <Button size="xs" variant="outline" icon={ico(Eye)} onClick={() => void openPreview(a)}>预览</Button>
                        {a.can_download ? <a href={api.assetDownloadUrl(a) || undefined} target="_blank" rel="noreferrer" className={btnClass("outline", "xs")}><Download className="h-3.5 w-3.5" strokeWidth={1.75} /> 下载</a> : <span className="rounded bg-slate-100 px-2 py-1 text-[11px] text-slate-500">禁下载</span>}
                        {canUpload && (
                          <>
                            {versionUpload(a, busy === `version-${a.id}`, "传新版")}
                            {a.publish_status === "published" && (a.related_wiki_refs?.some((r) => r.is_same_drawer) ? <span className="rounded bg-emerald-50 px-2 py-1 text-[11px] text-emerald-700">已入编 v{a.current_version_num}</span> : <Button size="xs" variant="purple-soft" loading={busy === `ingest-${a.id}`} icon={ico(Sparkles)} onClick={() => void handleTriggerIngest(a)}>编译 Wiki</Button>)}
                          </>
                        )}
                        {a.can_download && <Button size="xs" variant="primary-soft" icon={ico(Share2)} onClick={() => openPromoteModal(a)}>投递到公共空间</Button>}
                        {moveable && <Button size="xs" variant="outline" icon={ico(FolderPlus)} onClick={() => openMoveModal([a])}>移动</Button>}
                        {a.can_download && <Button size="xs" variant="outline" icon={ico(Send)} onClick={() => openRelayModal(a)}>接力推荐</Button>}
                        <Button size="xs" variant="indigo-soft" loading={lineageAssetId === a.id} icon={ico(GitBranch)} onClick={() => void openLineage(a.id)}>追寻最源头</Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
          {submissions.length > 0 && (
            <div className="mt-4 border-t border-amber-200/70 pt-3 lg:col-span-4">
              <button type="button" onClick={() => setShowSubmissions((v) => !v)} className="flex w-full items-center justify-between gap-2 text-left text-sm font-semibold text-amber-900">
                <span>我的投稿 / 审核中与已驳回（{submissions.length}）— 仅上传人与审批管理员可见，不会混入公共列表</span>
                <span className="text-xs">{showSubmissions ? "收起" : "展开"}</span>
              </button>
              {showSubmissions && (
                <div className="mt-2.5 divide-y divide-black/[0.05]">
                  {submissions.map((s) => {
                    const rev = s.extracted_metadata_json?.review, isAdminOrOwner = currentUser.global_role === "super_admin" || drawer.owner_user_id === currentUser.id;
                    const canEditDraft = s.created_by === currentUser.id || isAdminOrOwner;
                    const canDeleteDraft = (s.created_by === currentUser.id && ["pending_stage1", "rejected", "retracted"].includes(s.publish_status)) || isAdminOrOwner;
                    return (
                      <div key={s.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-2"><span className="truncate text-[15px] font-medium text-slate-900">{s.title}</span>{verBadge(s.current_version_num)}{stageBadge(s.publish_status)}</div>
                          <p className="mt-1 text-xs text-slate-500">{formatBytes(s.size_bytes)} · 投稿人 {s.creator_name}{rev?.decider_name ? ` · 处理人 ${rev.decider_name}` : ""}{rev?.note ? ` · 备注：${rev.note}` : ""}</p>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <Button size="xs" variant="outline" icon={ico(Eye)} onClick={() => void openPreview(s)}>预览</Button>
                          {canEditDraft && versionUpload(s, busy === `version-${s.id}`, "传新版重审", "primary-soft")}
                          {canDeleteDraft && <Button size="xs" variant="danger-outline" loading={busy === `del-${s.id}`} icon={ico(Trash2)} onClick={() => void handleDeleteDraft(s)}>删除草稿</Button>}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </div>
      )}
      {!embedded && tab === "wiki" && (
        <div className="ui-fade-in grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(12rem,0.29fr)_minmax(0,1fr)]">
          <aside className="min-w-0 space-y-4" aria-label="知识页目录和引用">
            <Card className="p-4">
              <h3 className="ui-group-label">知识页目录</h3>
              {canUpload && <Button variant="purple-soft" className="mt-2.5 w-full" loading={busy === "compile-wiki"} icon={ico(Sparkles)} onClick={() => void handleCompileDrawerWiki()}>一键整理未编译文件</Button>}
              <div className="mt-3 space-y-3">
                {loading ? <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-11 w-full rounded-xl" />)}</div>
                  : !wikiGroups.length ? <p className="py-4 text-center text-xs leading-relaxed text-slate-500">{canUpload ? "当前没有知识页。可以整理空间里已发布的文件，按分类生成知识页。" : "当前没有可查看的知识页。"}</p>
                  : wikiGroups.map((grp) => (
                    <div key={grp.label}>
                      <div className="ui-group-label mb-1 px-1">{grp.label} ({grp.items.length})</div>
                      <div className="space-y-1">
                        {grp.items.map((w) => (
                          <button key={w.id} type="button" aria-current={selectedWikiId === w.id ? "page" : undefined} onClick={() => void loadWikiDetail(w.id)}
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
                        <button key={b.id} type="button" onClick={() => void loadWikiDetail(b.id)} className="rounded-full border border-black/[0.06] px-2.5 py-1 text-xs text-slate-700 transition hover:border-[#0071e3]/40 hover:text-[#0062c4]">{b.title} <code className="ml-1 text-[11px] text-slate-500">/{b.slug}</code></button>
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
                          <Button variant="ghost" size="xs" className="text-[#0062c4] hover:bg-[#0071e3]/10" loading={lineageAssetId === c.asset_id} onClick={() => void openLineage(c.asset_id)}>追寻源头链</Button>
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
                        <Button variant="outline" loading={busy === "wiki-lock"} disabled={editingWiki || (busy !== null && busy !== "wiki-lock")} icon={wikiDetail.locked_by_human ? ico(Unlock) : ico(Lock)} onClick={() => void handleToggleWikiLock()}>{wikiDetail.locked_by_human ? "解锁 AI 编译" : "锁定防覆盖"}</Button>
                        <Button variant="dark" icon={ico(Edit3)} disabled={busy !== null} onClick={() => { setWikiDraftMd(wikiDetail.content_md); setWikiLockDraft(wikiDetail.locked_by_human); setWikiSummaryDraft(""); setEditingWiki(!editingWiki); }}>{editingWiki ? "取消编辑" : "在线编辑"}</Button>
                      </div>
                    )}
                  </div>
                </Card>
                <WikiReviewPanel key={wikiDetail.id} page={wikiDetail} busy={busy} onDecide={handleWikiCandidateDecision} onRollback={handleWikiRollback}
                  editor={editingWiki && wikiDetail.can_edit ? (
                    <div className="ui-fade-in space-y-3">
                      <Textarea aria-label="编辑知识页正文" rows={14} value={wikiDraftMd} onChange={(e) => setWikiDraftMd(e.target.value)} className="rounded-xl p-4 font-mono text-sm text-slate-800" />
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-3">
                          <label className="flex items-center gap-1.5 text-xs text-slate-700"><input type="checkbox" checked={wikiLockDraft} onChange={(e) => setWikiLockDraft(e.target.checked)} /> 保存并开启人工锁定</label>
                          <Input value={wikiSummaryDraft} onChange={(e) => setWikiSummaryDraft(e.target.value)} aria-label="修订备注" placeholder="修订备注" className="ui-input-sm w-44" />
                        </div>
                        <Button loading={busy === "wiki-save"} onClick={() => void handleSaveWikiEdit()}>保存新版本</Button>
                      </div>
                    </div>
                  ) : undefined} />
              </>
            )}
          </div>
        </div>
      )}
      {!embedded && tab === "members" && (
        <div className="ui-fade-in grid grid-cols-1 gap-4 lg:grid-cols-3">
          <Card className="p-4 lg:col-span-2">
            <h3 className="text-[15px] font-semibold text-slate-900">空间动态授权清单（支持个人 / 部门 / 用户组）</h3>
            <p className="mt-1 text-xs text-slate-500">移除时同步撤销同一对象的分类放行。公开策略和其他对象提供的有效授权仍然有效。</p>
            <div className="mt-4 divide-y divide-black/[0.05]">
              <div className="flex items-center justify-between py-2.5 text-sm">
                <div><span className="font-semibold text-slate-900">{drawer.owner_name}</span><Badge tone="blue" className="ml-2">创建者 / Owner</Badge></div>
                <span className="text-xs text-slate-500">永久完全控制</span>
              </div>
              {loading ? <div className="space-y-2 py-3"><Skeleton className="h-8 w-full" /><Skeleton className="h-8 w-full" /></div>
                : !grants.length ? <div className="py-6 text-center text-xs text-slate-500">暂无其他成员授权，可在右侧邀请成员加入。</div>
                : grants.map((g) => (
                  <div key={g.id} className="ui-row flex items-center justify-between gap-2 px-2 py-2.5 text-sm">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="font-medium text-slate-800">{g.subject_label}</span>
                      <Badge tone="gray">{roleCategoryLabel(g.role)} · {ROLE_LABELS[g.role] || "受限角色"}</Badge>
                      {isCustomizedGrant(g) && <Badge tone="amber">已微调</Badge>}
                      {g.expires_at && <span className="text-xs text-amber-600">到期: {new Date(g.expires_at).toLocaleDateString()}</span>}
                    </div>
                    {canKick && <Button size="xs" variant="danger-outline" loading={busy === `kick-${g.id}`} icon={ico(UserMinus)} onClick={() => void handleKick(g)}>踢除</Button>}
                  </div>
                ))}
            </div>
          </Card>
          {canManageMembers && (
            <>
              <Card className="p-4">
                <form onSubmit={handleGrantSubmit} className="space-y-3">
                  <div className="flex items-center gap-1.5 text-[15px] font-semibold text-slate-900"><UserPlus className="h-4 w-4 text-blue-600" strokeWidth={1.75} /> 邀请成员 / 部门 / 群组</div>
                  <Field label="授权主体类型">
                    <Select value={subjectType} disabled={busy === "grant"} onChange={(e) => { setSubjectType(e.target.value as typeof subjectType); setSubjectId(""); }}>
                      <option value="user">指定员工账号</option><option value="department">整个部门（新人自动获权）</option><option value="group">自定义标签用户组</option>
                    </Select>
                  </Field>
                  <Field label="选择对象">
                    <Select value={subjectId} disabled={busy === "grant"} onChange={(e) => setSubjectId(e.target.value)} required>
                      <option value="">-- 请选择 --</option>{subjectOptions.map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                    </Select>
                  </Field>
                  <Field label="权限档位（一勾即用）">
                    <div className="grid gap-2 sm:grid-cols-3" role="radiogroup" aria-label="空间成员权限三大块">
                      {SPACE_ROLE_PRESETS.map((preset) => {
                        const active = grantRole === preset.id || (preset.id === "viewer_download" && (grantRole === "viewer_preview" || grantRole === "collection_scoped"));
                        const fineTuned = preset.id === "viewer_download" && (grantRole === "viewer_preview" || grantRole === "collection_scoped");
                        return (
                          <button
                            key={preset.id}
                            type="button"
                            role="radio"
                            aria-checked={active}
                            disabled={busy === "grant"}
                            onClick={() => setGrantRole(preset.id)}
                            className={cn(
                              "rounded-xl border p-2.5 text-left transition",
                              active ? "border-[#0071e3]/50 bg-[#0071e3]/[0.07]" : "border-black/[0.08] bg-white hover:border-black/[0.16]",
                            )}
                          >
                            <div className="flex items-center justify-between gap-1 text-xs font-semibold text-slate-900">
                              <span>{preset.label}</span>
                              {fineTuned && <Badge tone="amber">已微调</Badge>}
                            </div>
                            <p className="mt-1 text-[11px] leading-relaxed text-slate-500">{preset.desc}</p>
                          </button>
                        );
                      })}
                    </div>
                  </Field>
                  <details className="rounded-xl border border-black/[0.06] bg-black/[0.015] px-3 py-2">
                    <summary className="cursor-pointer select-none text-xs font-medium text-slate-600 hover:text-slate-900">
                      高级微调（仅在线预览防下载 / 指定子目录 / 过期天数 / 子目录单独覆写）
                    </summary>
                    <div className="mt-3 space-y-3">
                      <Field label="精细角色微调">
                        <Select value={grantRole} disabled={busy === "grant"} onChange={(e) => setGrantRole(e.target.value)}>
                          <option value="viewer_download">只读 · 可读可下载（默认）</option>
                          <option value="viewer_preview">只读微调 · 仅在线预览（水印防下载）</option>
                          <option value="collection_scoped">只读微调 · 仅限指定子目录</option>
                          <option value="editor">协作 · 可上传与改版</option>
                          <option value="maintainer">管理 · 协管员（可邀请/踢人/批申请）</option>
                        </Select>
                      </Field>
                      <Field label="授权有效天数（留空表示长期有效）">
                        <Input type="number" min={1} value={grantDays} disabled={busy === "grant"} onChange={(e) => setGrantDays(e.target.value)} placeholder="例如: 30" />
                      </Field>
                    </div>
                  </details>
                  <Button type="submit" size="md" loading={busy === "grant"} className="w-full">确认授权加入</Button>
                </form>
              </Card>
              <details className="rounded-2xl border border-black/[0.06] bg-white px-4 py-3">
                <summary className="cursor-pointer select-none text-xs font-semibold text-slate-700 hover:text-slate-900">
                  高级微调：子目录（CollectionGrant）单独放行与屏蔽覆写
                </summary>
                <div className="mt-3">
                  <CollectionPermissions token={token} collections={collections} selectedCollectionId={selectedColId} currentUser={currentUser} ownerId={drawer.owner_user_id} users={users} departments={departments} groups={groups} capabilities={drawer.capabilities} revision={collectionRulesRevision} />
                </div>
              </details>
            </>
          )}
        </div>
      )}
      {previewAsset && <PreviewModal asset={previewAsset} previewText={previewText} previewTextLoading={previewTextLoading} previewImgLoaded={previewImgLoaded} onImgLoad={() => setPreviewImgLoaded(true)} onClose={() => setPreviewAsset(null)} />}
      {(lineageLoading || lineageData) && <LineageModal loading={lineageLoading} lineageData={lineageData} busy={busy} onRollback={rollbackAsset} onClose={() => { if (!lineageLoading) setLineageData(null); }} />}
      {moveTargets.length > 0 && (
        <Modal label="移动文件到其他空间" onClose={() => { if (busy !== "move-assets") setMoveTargets([]); }} className={MODAL_CLS}>
          <ModalHead title="移动到其他空间" label="关闭移动窗口" disabled={busy === "move-assets"} onClose={() => setMoveTargets([])} />
          <p className="mt-1 text-xs leading-relaxed text-slate-500">将移动 {moveTargets.length} 个文件并保留原始血缘。原分享授权会失效。目标空间设有内容审批时，文件会进入待审状态。</p>
          <div className="mt-3 max-h-24 space-y-1 overflow-auto text-xs text-slate-600">{moveTargets.map((a) => <div key={a.id} className="truncate">{a.title}</div>)}</div>
          <div className="space-y-3">
            <Field label="目标空间">
              <Select value={moveDrawerId} disabled={busy === "move-assets" || moveColsLoading} onChange={(e) => void loadMoveCols(e.target.value)}>
                <option value="">选择有写入权限的目标空间</option>{searchableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}（{d.drawer_type}）</option>)}
              </Select>
            </Field>
            {allAccessibleDrawers.find((d) => d.id === moveDrawerId)?.publish_policy === "pre_audit" && <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">目标空间需要审批。移动后文件进入待审队列，审批期间不能撤销，也不会参与知识库检索。</div>}
            <Field label="目标子分类">
              <Select value={moveColId} disabled={!moveDrawerId || moveColsLoading || busy === "move-assets"} onChange={(e) => setMoveColId(e.target.value)}>
                {moveColsLoading ? <option value="">正在加载分类…</option> : <><option value="">未分类</option>{moveCols.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</>}
              </Select>
            </Field>
            <Button variant="primary" size="md" className="w-full" loading={busy === "move-assets"} disabled={!moveDrawerId || moveColsLoading || !moveTargets.length} icon={ico(FolderPlus, "h-4 w-4")} onClick={() => void handleMoveSubmit()}>确认移动</Button>
          </div>
        </Modal>
      )}
      {promoteTarget && (
        <Modal label="投递分支快照" onClose={() => { if (busy !== "promote") setPromoteTarget(null); }} className={MODAL_CLS}>
          <ModalHead title="投递分支快照到公共/其他空间" label="关闭投递" disabled={busy === "promote"} onClose={() => setPromoteTarget(null)} />
          <p className="mt-1 text-xs leading-relaxed text-slate-500">文件《{promoteTarget.title}》将作为独立分支快照流转，保留原始源头血缘，之后在原空间改草稿不会误覆盖公共版。</p>
          <div className="mt-4 space-y-3">
            <Field label="目标空间">
              <Select value={promoteDrawerId} disabled={busy === "promote"} onChange={(e) => void loadPromoteCols(e.target.value)}>
                <option value="">-- 选择有上传权限的目标空间 --</option>{searchableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.drawer_type})</option>)}
              </Select>
            </Field>
            {promoteCheck && promoteCheck.status !== "clear" && (
              <div className={cn("rounded-xl border p-3 text-xs leading-relaxed", promoteCheck.status === "origin_upgradeable" ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-amber-200 bg-amber-50 text-amber-800")}>
                {promoteCheck.status === "identical_exists" && (
                  <div><b>防重复提醒：</b>目标空间已存在完全相同的《{promoteCheck.existing_title}》v{promoteCheck.existing_version_num}（位于【{promoteCheck.existing_collection_name || "未分类"}】）。{identicalDiffCol ? "当前修改了目标分类，点击下方按钮将仅移动现有文件分类，不新建重复卡片。" : "请勿重复投递；如需调整归类，可在下方选择不同子分类。"}</div>
                )}
                {promoteCheck.status === "origin_upgradeable" && <div><b>同源升版提示：</b>检测到目标空间已存在同源旧版 v{promoteCheck.existing_version_num}。本次投递将自动合并升版为 v{(promoteCheck.existing_version_num || 1) + 1} 并保留 Git Diff！</div>}
                {promoteCheck.status === "title_conflict" && (
                  <div className="space-y-1.5">
                    <div><b>同名不同源冲突：</b>目标空间已有同名《{promoteCheck.existing_title}》v{promoteCheck.existing_version_num}，请选择处理策略：</div>
                    <div className="flex gap-3">
                      <label className="flex cursor-pointer items-center gap-1"><input type="radio" name="pstrat" checked={promoteStrategy === "merge_version"} onChange={() => setPromoteStrategy("merge_version")} /> 合并为现有文件新版</label>
                      <label className="flex cursor-pointer items-center gap-1"><input type="radio" name="pstrat" checked={promoteStrategy === "keep_both"} onChange={() => setPromoteStrategy("keep_both")} /> 另存独立副本（加来源后缀）</label>
                    </div>
                  </div>
                )}
              </div>
            )}
            <Field label="目标子分类">
              <Select value={promoteColId} disabled={promoteColsLoading || busy === "promote"} onChange={(e) => setPromoteColId(e.target.value)}>
                {promoteColsLoading ? <option value="">正在加载分类…</option> : promoteCols.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </Select>
            </Field>
            <Field label="提交说明（Commit Message）"><Input value={promoteMsg} disabled={busy === "promote"} onChange={(e) => setPromoteMsg(e.target.value)} /></Field>
            <Button variant="primary" size="md" className="w-full" loading={busy === "promote"} disabled={!promoteDrawerId || promoteColsLoading || (promoteCheck?.status === "identical_exists" && !identicalDiffCol)} icon={ico(Archive, "h-4 w-4")} onClick={() => void handlePromoteSubmit()}>
              {busy === "promote" ? "正在处理投递…" : promoteCheck?.status === "identical_exists" ? (identicalDiffCol ? "仅将目标现有文件移至此分类" : "目标已存在相同文件（防重复）") : promoteCheck?.status === "origin_upgradeable" ? "确认同源合并升版" : "确认投递"}
            </Button>
          </div>
        </Modal>
      )}
      {relayTarget && (
        <Modal label="接力推荐" onClose={() => { if (busy !== "relay") setRelayTarget(null); }} className="max-h-[90vh] max-w-lg overflow-y-auto rounded-2xl bg-white p-6">
          <ModalHead title={<span className="text-base">接力推荐《{relayTarget.title}》</span>} label="关闭接力推荐" disabled={busy === "relay"} onClose={() => setRelayTarget(null)} />
          <p className="mt-1 text-xs text-slate-500">发送后生成唯一短码与限时分享，接收人可采纳、反馈修改意见或一键转发到本部门空间；转发始终保留最源头 Origin 血缘。</p>
          {drawer.drawer_type === "personal" && (
            <div className="mt-2 rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">
              <b>高风险提醒：</b>当前是个人私有空间。推荐给他人会创建限时访问分享，请确认文件不含敏感信息；撤回后分享立即失效。
              <label className="mt-1.5 flex items-center gap-1.5 font-semibold"><input type="checkbox" checked={relayRiskConfirm} onChange={(e) => setRelayRiskConfirm(e.target.checked)} /> 我已确认风险并授权本次接力</label>
            </div>
          )}
          <div className="mt-3 space-y-3">
            <Field label={`选择接收人（${relayUserIds.length} 人已选）`}>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded-xl border border-black/[0.08] p-2">
                {!relayCandidates.length ? <p className="text-xs text-slate-500">暂无可选同事</p> : relayCandidates.map((u) => (
                  <label key={u.id} className="ui-row flex cursor-pointer items-center gap-2 px-1 py-0.5 text-xs text-slate-700">
                    <input type="checkbox" checked={relayUserIds.includes(u.id)} onChange={(e) => setRelayUserIds((p) => (e.target.checked ? Array.from(new Set([...p, u.id])) : p.filter((x) => x !== u.id)))} />
                    <span className="truncate">{u.display_name} (@{u.username})</span>
                  </label>
                ))}
              </div>
            </Field>
            <div className="grid gap-2 sm:grid-cols-2">
              <Field label="接力方式">
                <Select className="ui-input-sm" value={relayMode} disabled={busy === "relay"} onChange={(e) => setRelayMode(e.target.value as typeof relayMode)}>
                  {Object.entries(RELAY_MODE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </Select>
              </Field>
              <Field label="限时有效天数（1–90）"><Input className="ui-input-sm" type="number" min={1} max={90} value={relayExpires} onChange={(e) => setRelayExpires(e.target.value)} disabled={busy === "relay"} /></Field>
            </div>
            <Field label="推荐语（可选，最多 500 字）"><Textarea className="ui-input-sm min-h-[64px] w-full" maxLength={500} value={relayNoteText} onChange={(e) => setRelayNoteText(e.target.value)} placeholder="说明为什么推荐给对方，例如：请查收最新报价，重点看付款条款。" disabled={busy === "relay"} /></Field>
            <Button className="w-full" size="md" loading={busy === "relay"} icon={ico(Send, "h-4 w-4")} disabled={!relayUserIds.length || (drawer.drawer_type === "personal" && !relayRiskConfirm)} onClick={handleRelaySubmit}>确认发出接力推荐</Button>
          </div>
        </Modal>
      )}
      {forkOpen && (
        <Modal label="派生空间 (Fork)" onClose={() => { if (busy !== "fork-drawer") setForkOpen(false); }} className="max-w-md rounded-2xl bg-white p-6">
          <ModalHead title={<span className="text-base">派生空间 (Fork)：{drawer.name}</span>} label="关闭派生空间" disabled={busy === "fork-drawer"} onClose={() => setForkOpen(false)} />
          <p className="mt-1 text-xs leading-relaxed text-slate-500">基于当前空间派生独立协同空间，从您的个人主配额池划拨独立容量；已发布资料的复制自动保留不可变 <code>origin_id</code> 血缘，支持独立成员权限与隐私模式。</p>
          <form onSubmit={handleForkSubmit} className="mt-3 space-y-3">
            <Field label="新空间名称"><Input value={forkName} onChange={(e) => setForkName(e.target.value)} required disabled={busy === "fork-drawer"} /></Field>
            <Field label="空间说明"><Input value={forkDesc} onChange={(e) => setForkDesc(e.target.value)} disabled={busy === "fork-drawer"} /></Field>
            <div className="grid grid-cols-2 gap-2">
              <Field label="划拨配额 (MB)"><Input type="number" min={10} value={forkQuotaMb} onChange={(e) => setForkQuotaMb(e.target.value)} disabled={busy === "fork-drawer"} /></Field>
              <Field label="AI 隐私模式">
                <Select value={forkPrivacy} onChange={(e) => setForkPrivacy(e.target.value as Drawer["ai_privacy_mode"])} disabled={busy === "fork-drawer"}>
                  <option value="cloud_allowed">允许云端模型</option>
                  <option value="local_only">仅本地模型</option>
                  <option value="disabled">停用 AI</option>
                </Select>
              </Field>
            </div>
            <div className="flex flex-wrap gap-4 text-xs text-slate-700">
              <label className="flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={forkIncludeAssets} onChange={(e) => setForkIncludeAssets(e.target.checked)} disabled={busy === "fork-drawer"} /> 派生已发布文件（保留 Origin）</label>
              <label className="flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={forkIncludeWiki} onChange={(e) => setForkIncludeWiki(e.target.checked)} disabled={busy === "fork-drawer"} /> 派生知识页</label>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" variant="outline" disabled={busy === "fork-drawer"} onClick={() => setForkOpen(false)}>取消</Button>
              <Button type="submit" variant="primary" loading={busy === "fork-drawer"} icon={ico(GitBranch)}>确认派生空间</Button>
            </div>
          </form>
        </Modal>
      )}
      {confirmDissolve && (
        <Modal label="确认解散协同空间" onClose={() => { if (busy !== "dissolve") setConfirmDissolve(false); }} className="max-w-sm rounded-2xl bg-white p-6">
          <div className="flex items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 className="h-5 w-5" strokeWidth={1.75} /></div>
            <div><h4 className="font-bold text-slate-900">解散协同空间？</h4><p className="mt-1 text-xs leading-relaxed text-slate-500">确定解散【{drawer.name}】并将划拨空间退回您的个人主池吗？解散后成员将立即失去访问权限，此操作不可撤销。</p></div>
          </div>
          <div className="mt-5 flex justify-end gap-2">
            <Button variant="outline" disabled={busy === "dissolve"} onClick={() => setConfirmDissolve(false)}>再想想</Button>
            <Button variant="danger" loading={busy === "dissolve"} onClick={() => void handleDissolveConfirm()}>确认解散并回收</Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
