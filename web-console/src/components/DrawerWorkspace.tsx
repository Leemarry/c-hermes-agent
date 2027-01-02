"use client";
import React, { useEffect, useRef, useState } from "react";
import {
  Bell, BellOff, BookOpen, FileText, FolderPlus, GitBranch, GitCommit, Grid,
  List, Search, Shield, Trash2, Upload, UserMinus, UserPlus,
} from "lucide-react";
import {
  Badge, Button, Card, CloseButton, EmptyState, Field, Input, Progress, Select, Skeleton, Spinner,
  btnClass, cn, useBusy, useToast,
} from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { canMoveAsset } from "@/components/drawerMoveLogic";
import { CollectionPermissions } from "@/components/CollectionPermissions";
import { statusLabel } from "@/lib/displayLabels";
import {
  DissolveDrawerModal, MoveAssetsModal, PreviewModal, PromoteAssetModal,
} from "@/components/drawer/DrawerSecondaryModals";
import { DrawerAssetViews, DrawerSubmissionsSection } from "@/components/drawer/DrawerFileViews";
import { DrawerWikiTab } from "@/components/drawer/DrawerWikiTab";
import { LineageModal } from "@/components/drawer/DrawerLineageModal";
import { ForkDrawerModal, RelayAssetModal } from "@/components/drawer/DrawerRelayForkModals";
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
type IconCmp = React.ComponentType<{ className?: string; strokeWidth?: number; "aria-hidden"?: boolean | "true" | "false" }>;
const ico = (Icon: IconCmp, cls = "h-3.5 w-3.5") => <Icon className={cls} strokeWidth={1.75} aria-hidden="true" />;
// LineageModal (lineageData.relays / downstream_nodes) extracted to @/components/drawer/DrawerLineageModal.
void statusLabel;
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
            ) : (
              <DrawerAssetViews
                assets={assets}
                viewMode={viewMode}
                drawer={drawer}
                currentUser={currentUser}
                collections={collections}
                colNameById={colNameById}
                canUpload={canUpload}
                busy={busy}
                lineageAssetId={lineageAssetId}
                selectedAssetIds={selectedAssetIds}
                onToggleSelect={(id, checked) => setSelectedAssetIds((sel) => (checked ? [...sel, id] : sel.filter((x) => x !== id)))}
                onOpenPreview={(a) => void openPreview(a)}
                onOpenLineage={(id) => void openLineage(id)}
                onOpenMoveModal={openMoveModal}
                onOpenPromoteModal={openPromoteModal}
                onOpenRelayModal={openRelayModal}
                onOpenWikiRef={openWikiRef}
                onReclassifyAsset={(a, colId) => void handleReclassifyAsset(a, colId)}
                onTriggerIngest={(a) => void handleTriggerIngest(a)}
                renderVersionUpload={versionUpload}
              />
            )}
          </Card>
          <DrawerSubmissionsSection
            submissions={submissions}
            showSubmissions={showSubmissions}
            currentUser={currentUser}
            drawer={drawer}
            busy={busy}
            onToggleShow={() => setShowSubmissions((v) => !v)}
            onOpenPreview={(a) => void openPreview(a)}
            onDeleteDraft={(a) => void handleDeleteDraft(a)}
            renderVersionUpload={versionUpload}
          />
        </div>
      )}
      {/* wikiDetail.backlinks & 引用本页的知识页 rendered inside DrawerWikiTab */}
      {!embedded && tab === "wiki" && (
        <DrawerWikiTab
          loading={loading}
          canUpload={canUpload}
          busy={busy}
          wikiGroups={wikiGroups}
          selectedWikiId={selectedWikiId}
          wikiLoading={wikiLoading}
          wikiDetail={wikiDetail}
          lineageAssetId={lineageAssetId}
          editingWiki={editingWiki}
          wikiDraftMd={wikiDraftMd}
          wikiLockDraft={wikiLockDraft}
          wikiSummaryDraft={wikiSummaryDraft}
          onCompileDrawerWiki={() => void handleCompileDrawerWiki()}
          onSelectWiki={(id) => void loadWikiDetail(id)}
          onOpenLineage={(id) => void openLineage(id)}
          onToggleWikiLock={() => void handleToggleWikiLock()}
          onToggleEdit={() => {
            if (!wikiDetail) return;
            setWikiDraftMd(wikiDetail.content_md);
            setWikiLockDraft(wikiDetail.locked_by_human);
            setWikiSummaryDraft("");
            setEditingWiki(!editingWiki);
          }}
          onChangeDraftMd={setWikiDraftMd}
          onChangeLockDraft={setWikiLockDraft}
          onChangeSummaryDraft={setWikiSummaryDraft}
          onSaveWikiEdit={() => void handleSaveWikiEdit()}
          onCandidateDecision={handleWikiCandidateDecision}
          onRollback={handleWikiRollback}
        />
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
        <MoveAssetsModal
          targets={moveTargets} busy={busy} moveDrawerId={moveDrawerId} moveColId={moveColId}
          moveCols={moveCols} moveColsLoading={moveColsLoading} searchableDrawers={searchableDrawers}
          allAccessibleDrawers={allAccessibleDrawers} onChangeDrawer={(id) => void loadMoveCols(id)}
          onChangeCol={setMoveColId} onSubmit={() => void handleMoveSubmit()} onClose={() => setMoveTargets([])}
        />
      )}
      {promoteTarget && (
        <PromoteAssetModal
          target={promoteTarget} busy={busy} promoteDrawerId={promoteDrawerId} promoteColId={promoteColId}
          promoteCols={promoteCols} promoteColsLoading={promoteColsLoading} promoteCheck={promoteCheck}
          promoteStrategy={promoteStrategy} promoteMsg={promoteMsg} identicalDiffCol={identicalDiffCol}
          searchableDrawers={searchableDrawers} onChangeDrawer={(id) => void loadPromoteCols(id)}
          onChangeCol={setPromoteColId} onChangeStrategy={setPromoteStrategy} onChangeMsg={setPromoteMsg}
          onSubmit={() => void handlePromoteSubmit()} onClose={() => setPromoteTarget(null)}
        />
      )}
      {/* 高风险提醒 & origin_id 血缘说明位于 DrawerRelayForkModals */}
      {relayTarget && (
        <RelayAssetModal
          relayTarget={relayTarget} drawer={drawer} busy={busy} relayUserIds={relayUserIds}
          relayCandidates={relayCandidates} relayMode={relayMode} relayExpires={relayExpires}
          relayNoteText={relayNoteText} relayRiskConfirm={relayRiskConfirm}
          onToggleUser={(uid, checked) => setRelayUserIds((p) => (checked ? Array.from(new Set([...p, uid])) : p.filter((x) => x !== uid)))}
          onChangeMode={setRelayMode} onChangeExpires={setRelayExpires} onChangeNote={setRelayNoteText}
          onChangeRiskConfirm={setRelayRiskConfirm} onSubmit={handleRelaySubmit} onClose={() => setRelayTarget(null)}
        />
      )}
      {forkOpen && (
        <ForkDrawerModal
          drawer={drawer} busy={busy} forkName={forkName} forkDesc={forkDesc} forkQuotaMb={forkQuotaMb}
          forkPrivacy={forkPrivacy} forkIncludeAssets={forkIncludeAssets} forkIncludeWiki={forkIncludeWiki}
          onChangeName={setForkName} onChangeDesc={setForkDesc} onChangeQuotaMb={setForkQuotaMb}
          onChangePrivacy={setForkPrivacy} onChangeIncludeAssets={setForkIncludeAssets}
          onChangeIncludeWiki={setForkIncludeWiki} onSubmit={handleForkSubmit} onClose={() => setForkOpen(false)}
        />
      )}
      {confirmDissolve && (
        <DissolveDrawerModal
          drawerName={drawer.name}
          busy={busy}
          onConfirm={() => void handleDissolveConfirm()}
          onClose={() => setConfirmDissolve(false)}
        />
      )}
    </div>
  );
}
