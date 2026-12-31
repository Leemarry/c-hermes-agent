"use client";
import React, { useEffect, useRef, useState } from "react";
import {
  Archive,
  Bell,
  BellOff,
  BookOpen,
  Download,
  Edit3,
  Eye,
  FileText,
  FolderPlus,
  GitBranch,
  GitCommit,
  Grid,
  Image as ImageIcon,
  List,
  Lock,
  Search,
  Send,
  Share2,
  Shield,
  Sparkles,
  Trash2,
  Unlock,
  Upload,
  UserMinus,
  UserPlus,
} from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CloseButton,
  Field,
  Input,
  Modal,
  Progress,
  Select,
  Skeleton,
  Spinner,
  Textarea,
  btnClass,
  cn,
  useBusy,
  useToast,
} from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import { canMoveAsset } from "@/components/drawerMoveLogic";
import { CollectionPermissions } from "@/components/CollectionPermissions";
import { WikiReviewPanel } from "@/components/WikiReviewPanel";
import type {
  Asset,
  Collection,
  Department,
  Drawer,
  DrawerGrant,
  LineageInfo,
  PromoteCheckResult,
  User,
  UserGroup,
  WikiPageDetail,
  WikiPageSummary,
} from "@/lib/types";
interface Props {
  token: string;
  currentUser: User;
  drawer: Drawer;
  allAccessibleDrawers: Drawer[];
  users: User[];
  departments: Department[];
  groups: UserGroup[];
  eventTick?: number;
  initialTab?: "files" | "members" | "wiki";
  initialWikiPageId?: string | null;
  onJumpToWiki?: (drawerId: string, wikiPageId: string) => void;
  initialAssetId?: string | null;
  onAssetJumpHandled?: () => void;
  onRefreshAll: () => Promise<void>;
}
const TYPE_LABEL: Record<string, string> = { personal: "个人私有", collab: "协同办公抽屉" };
const ROLE_LABELS: Record<string, string> = {
  owner: "抽屉主 (Owner)",
  maintainer: "协管员 (Maintainer)",
  editor: "协作者 (Editor)",
  viewer_download: "只读可下载",
  viewer_preview: "仅在线预览 (禁下载)",
  collection_scoped: "仅限授权目录",
};
const PRIVACY: Record<string, [label: string, tone: string]> = {
  cloud_allowed: ["AI 隐私: 允许云端模型", "sky"],
  local_only: ["AI 隐私: 仅本地模型", "green"],
  disabled: ["AI 隐私: 已停用 AI", "gray"],
};
const CODE_BLOCK_CLS = "max-h-36 oa rd s9 p-2 t1 ce3";
const MODAL_CLS = "max-w-md r4 bw p-6";
const RELAY_STATUS_TEXT: Record<string, string> = {
  sent: "待处理",
  adopted: "已采纳",
  changes_requested: "已提修改意见",
  forwarded: "已转发",
  retracted: "已撤回",
};
const RELAY_MODE_LABEL: Record<string, string> = {
  temp_share: "限时共享（查看/下载受控）",
  dept_handoff: "部门交接（可下载留存）",
  public_promote: "推荐入公共库",
};
export function DrawerWorkspace({
  token,
  currentUser,
  drawer,
  allAccessibleDrawers,
  users,
  departments,
  groups,
  eventTick = 0,
  initialTab = "files",
  initialWikiPageId = null,
  initialAssetId,
  onAssetJumpHandled,
  onJumpToWiki,
  onRefreshAll,
}: Props) {
  const pendingJump = useRef({ assetId: initialAssetId, pageId: initialWikiPageId });
  const toast = useToast();
  const { busy, run: runBusy } = useBusy();
  const [tab, setTab] = useState<"files" | "members" | "wiki">(initialTab);
  const [viewMode, setViewMode] = useState<"list" | "gallery">("list");
  const [collections, setCollections] = useState<Collection[]>([]);
  const [subId, setSubId] = useState<string | null>(null);
  const [selectedColId, setSelectedColId] = useState<string | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [submissions, setSubmissions] = useState<Asset[]>([]);
  const [showSubmissions, setShowSubmissions] = useState(true);
  const [grants, setGrants] = useState<DrawerGrant[]>([]);
  const [searchQ, setSearchQ] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const workspaceRequest = useRef(0);
  const activeWorkspace = useRef({ token, drawerId: drawer.id, collectionId: selectedColId });
  const [dragOver, setDragOver] = useState(false);
  const [uploadState, setUploadState] = useState<{ total: number; current: number; done: number; name: string } | null>(
    null,
  );
  const [notifyMode, setNotifyMode] = useState<"silent" | "members" | "groups" | "members_and_groups">("members");
  const uploadingRef = useRef(false);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const uploading = uploadState !== null;
  // Wiki
  const [wikiPages, setWikiPages] = useState<WikiPageSummary[]>([]);
  const [selectedWikiId, setSelectedWikiId] = useState<string | null>(null);
  const [wikiDetail, setWikiDetail] = useState<WikiPageDetail | null>(null);
  const [wikiLoading, setWikiLoading] = useState(false);
  const wikiRequest = useRef({ pageId: initialWikiPageId });
  const [editingWiki, setEditingWiki] = useState(false);
  const [wikiDraftMd, setWikiDraftMd] = useState("");
  const [wikiLockDraft, setWikiLockDraft] = useState(false);
  const [wikiSummaryDraft, setWikiSummaryDraft] = useState("人工微调知识页");
  // Modals & forms
  const [previewAsset, setPreviewAsset] = useState<Asset | null>(null);
  const [previewText, setPreviewText] = useState<string | null>(null);
  const [previewTextLoading, setPreviewTextLoading] = useState(false);
  const [previewImgLoaded, setPreviewImgLoaded] = useState(false);
  const [lineageData, setLineageData] = useState<LineageInfo | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);
  const [lineageAssetId, setLineageAssetId] = useState<string | null>(null);
  const [promoteTarget, setPromoteTarget] = useState<Asset | null>(null);
  const [promoteDrawerId, setPromoteDrawerId] = useState("");
  const [promoteCols, setPromoteCols] = useState<Collection[]>([]);
  const [promoteColId, setPromoteColId] = useState("");
  const [promoteColsLoading, setPromoteColsLoading] = useState(false);
  const [promoteCheck, setPromoteCheck] = useState<PromoteCheckResult | null>(null);
  const [promoteStrategy, setPromoteStrategy] = useState<
    "smart" | "merge_version" | "keep_both" | "reclassify_if_identical"
  >("smart");
  const [promoteMsg, setPromoteMsg] = useState("从协同/私有抽屉推送至目标抽屉");
  const [selectedAssetIds, setSelectedAssetIds] = useState<string[]>([]);
  const [moveTargets, setMoveTargets] = useState<Asset[]>([]);
  const [moveDrawerId, setMoveDrawerId] = useState("");
  const [moveCols, setMoveCols] = useState<Collection[]>([]);
  const [moveColId, setMoveColId] = useState("");
  const [moveColsLoading, setMoveColsLoading] = useState(false);
  const [moveUndo, setMoveUndo] = useState<Asset[] | null>(null);
  const [moveUndoSourceDrawerId, setMoveUndoSourceDrawerId] = useState<string | null>(null);
  const moveUndoTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [confirmDissolve, setConfirmDissolve] = useState(false);
  const [relayTarget, setRelayTarget] = useState<Asset | null>(null);
  const [relayUserIds, setRelayUserIds] = useState<string[]>([]);
  const [relayMode, setRelayMode] = useState<"temp_share" | "dept_handoff" | "public_promote">("temp_share");
  const [relayNoteText, setRelayNoteText] = useState("");
  const [relayExpires, setRelayExpires] = useState("7");
  const [relayRiskConfirm, setRelayRiskConfirm] = useState(false);
  const [newColName, setNewColName] = useState("");
  const [newColKind, setNewColKind] = useState<"general" | "gallery" | "customer" | "worklog">("general");
  const [subjectType, setSubjectType] = useState<"user" | "department" | "group">("user");
  const [subjectId, setSubjectId] = useState("");
  const [grantRole, setGrantRole] = useState("editor");
  const [grantDays, setGrantDays] = useState("");
  const [collectionRulesRevision, setCollectionRulesRevision] = useState(0);
  const canUpload = drawer.capabilities.includes("upload");
  const canManageMembers = drawer.capabilities.includes("invite_member");
  const canKick = drawer.capabilities.includes("kick_member");
  const canManageCol = drawer.capabilities.includes("manage_collection");
  const canConfigureDrawer = drawer.capabilities.includes("manage_quota") || drawer.owner_user_id === currentUser.id;
  const colNameById = new Map(collections.map((c) => [c.id, c.name]));
  const loadWikiDetail = async (pageId: string) => {
    const request = { pageId };
    wikiRequest.current = request;
    setSelectedWikiId(pageId);
    setWikiLoading(true);
    try {
      const detail = await api.getWikiPage(token, pageId);
      if (wikiRequest.current !== request) return;
      if (detail.id !== pageId || detail.drawer_id !== drawer.id) throw new Error("知识页不存在或无权访问");
      setWikiDetail(detail);
      setWikiDraftMd(detail.content_md);
      setWikiLockDraft(detail.locked_by_human);
      setEditingWiki(false);
    } catch (e) {
      if (wikiRequest.current !== request) return;
      setWikiDetail(null);
      toast.error((e as Error).message || "加载知识页失败");
    } finally {
      if (wikiRequest.current === request) setWikiLoading(false);
    }
  };
  const loadWorkspace = async (silent = false, searchOverride?: string) => {
    const scope = activeWorkspace.current;
    if (scope.token !== token || scope.drawerId !== drawer.id || scope.collectionId !== selectedColId) return;
    const request = ++workspaceRequest.current;
    if (silent) setRefreshing(true);
    else setLoading(true);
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
      if (workspaceRequest.current !== request) return;
      const belongsToView = (asset: Asset) =>
        asset.drawer_id === drawer.id && (!selectedColId || asset.collection_id === selectedColId);
      const published = assetList.filter((asset) => belongsToView(asset) && asset.publish_status === "published");
      setCollections(cols);
      setAssets(published);
      setSubmissions(subList.filter((asset) => belongsToView(asset) && asset.publish_status !== "published"));
      const { assetId, pageId } = pendingJump.current;
      if (assetId) {
        pendingJump.current.assetId = null;
        onAssetJumpHandled?.();
        const target = published.find((a) => a.id === assetId);
        if (target) void openPreview(target);
        else toast.error("文件不存在或无权访问");
      }
      if (pageId) {
        pendingJump.current.pageId = null;
        if (!wikiList.some((w) => w.id === pageId)) toast.error("知识页不存在或无权访问");
      }
      setWikiPages(wikiList);
      setSubId(subs.find((s) => s.drawer_id === drawer.id && s.is_enabled)?.id ?? null);
      if (canView) setGrants(grantList);
      if (wikiList.length > 0) {
        const previousPage = wikiRequest.current.pageId;
        const targetId = previousPage && wikiList.some((w) => w.id === previousPage) ? previousPage : wikiList[0].id;
        await loadWikiDetail(targetId);
      } else {
        wikiRequest.current = { pageId: null };
        setSelectedWikiId(null);
        setWikiDetail(null);
        setWikiLoading(false);
      }
    } catch (e) {
      if (workspaceRequest.current !== request) return;
      setCollections([]);
      setAssets([]);
      setSubmissions([]);
      setGrants([]);
      setSubId(null);
      setSelectedAssetIds([]);
      setPreviewAsset(null);
      setWikiPages([]);
      wikiRequest.current = { pageId: null };
      setSelectedWikiId(null);
      setWikiDetail(null);
      setWikiLoading(false);
      toast.error((e as Error).message || "加载抽屉内容失败");
    } finally {
      if (workspaceRequest.current === request) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  };
  useEffect(() => {
    activeWorkspace.current = { token, drawerId: drawer.id, collectionId: selectedColId };
    void loadWorkspace();
    return () => { workspaceRequest.current++; };
  }, [token, drawer.id, selectedColId]);
  useEffect(() => {
    setNotifyMode("members");
  }, [drawer.id]);
  useEffect(() => {
    if (eventTick > 0) void loadWorkspace(true);
  }, [eventTick]);
  const uploadBatchFiles = async (fileList: FileList | File[]) => {
    const files = Array.from(fileList);
    if (files.length === 0) return;
    if (uploadingRef.current) return toast.info("上一批文件还在上传中，请稍候");
    uploadingRef.current = true;
    let okCount = 0,
      autoCreated = false;
    setUploadState({ total: files.length, current: 1, done: 0, name: files[0].name });
    try {
      for (let i = 0; i < files.length; i++) {
        const file = files[i];
        setUploadState({ total: files.length, current: i + 1, done: i, name: file.name });
        const created = await api.uploadAsset(token, drawer.id, file, selectedColId, "Web 控制台上传", notifyMode);
        if (created.publish_status !== "published") autoCreated = true;
        okCount++;
        setUploadState({ total: files.length, current: i + 1, done: i + 1, name: file.name });
      }
      toast.success(
        autoCreated
          ? `已提交 ${okCount} 个文件等待审批（后台正在做轻量识图摘要供审批员查阅，未过审不会进入公共列表）`
          : `已上传 ${okCount} 个文件，后台正在自动分类打标与建立索引`,
      );
      await loadWorkspace(true);
      await onRefreshAll();
    } catch (err) {
      toast.error((err as Error).message || "上传失败");
      if (okCount > 0) await loadWorkspace(true);
    } finally {
      uploadingRef.current = false;
      setUploadState(null);
    }
  };
  const handleUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (e.target.files?.length) await uploadBatchFiles(e.target.files);
    e.target.value = "";
  };
  const handleUploadNewVersion = (asset: Asset, e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    void runBusy(`version-${asset.id}`, async () => {
      try {
        const updated = await api.uploadAssetVersion(
          token,
          asset.id,
          file,
          `上传 v${asset.current_version_num + 1} 更新`,
        );
        toast.success(
          updated.publish_status !== "published"
            ? `《${asset.title}》已提交新版 v${asset.current_version_num + 1} 并重新进入审批流程`
            : `《${asset.title}》已更新至 v${asset.current_version_num + 1}，后台正在更新索引`,
        );
        await loadWorkspace(true);
        await onRefreshAll();
      } catch (err) {
        toast.error((err as Error).message || "上传新版本失败");
      } finally {
        e.target.value = "";
      }
    });
  };
  const handleDeleteDraft = (asset: Asset) =>
    runBusy(`del-${asset.id}`, async () => {
      await api.deleteAsset(token, asset.id);
      toast.success(`已删除草稿《${asset.title}》并释放空间配额`);
      await loadWorkspace(true);
      await onRefreshAll();
    });
  const handleTriggerIngest = (asset: Asset) =>
    runBusy(`ingest-${asset.id}`, async () => {
      const res = await api.triggerIngest(token, asset.id, true);
      toast.success(`《${asset.title}》已完成分类索引与 Wiki 编译（生成 ${res.chunks_created} 个切片）`);
      await loadWorkspace(true);
    });
  const handleReclassifyAsset = (asset: Asset, newCollectionId: string) =>
    runBusy(`reclass-${asset.id}`, async () => {
      await api.updateAsset(token, asset.id, { collection_id: newCollectionId || null });
      toast.success(
        `已调整《${asset.title}》所属分类${newCollectionId ? ` → ${colNameById.get(newCollectionId) || ""}` : " → 未分类"}`,
      );
      await loadWorkspace(true);
    });
  const handleToggleAutoWiki = () =>
    runBusy("auto-wiki", async () => {
      const next = !drawer.auto_compile_wiki;
      await api.updateDrawer(token, drawer.id, { auto_compile_wiki: next });
      toast.success(
        next
          ? "已开启「上传自动编译 Wiki」：后续上传将自动同步增量更新百科页"
          : "已切换为「轻量省流模式」：上传仅执行自动分类+打标+压缩识图+索引，按需再编译 Wiki",
      );
      await onRefreshAll();
    });
  const handleCompileDrawerWiki = () =>
    runBusy("compile-wiki", async () => {
      const res = await api.compileDrawerWiki(token, drawer.id, false);
      toast.success(`Wiki 增量编译完成：新编译 ${res.compiled_count} 个文件，跳过已入编 ${res.skipped_count} 个文件`);
      await loadWorkspace(true);
    });
  const openPreview = async (asset: Asset) => {
    setPreviewAsset(asset);
    setPreviewText(null);
    setPreviewImgLoaded(false);
    if (asset.mime_type.startsWith("text/") || asset.mime_type === "application/json" || asset.title.endsWith(".md")) {
      setPreviewTextLoading(true);
      try {
        const res = await fetch(api.assetPreviewUrl(asset));
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        setPreviewText((await res.text()).slice(0, 50_000));
      } catch {
        setPreviewText("文本预览加载失败，请稍后重试");
      } finally {
        setPreviewTextLoading(false);
      }
    }
  };
  const openLineage = async (assetId: string) => {
    setLineageAssetId(assetId);
    setLineageLoading(true);
    try {
      setLineageData(await api.traceLineage(token, assetId));
    } catch (err) {
      toast.error((err as Error).message || "血缘溯源加载失败");
    } finally {
      setLineageLoading(false);
      setLineageAssetId(null);
    }
  };
  const loadPromoteCols = async (targetDrawerId: string, sourceAssetId?: string) => {
    setPromoteDrawerId(targetDrawerId);
    setPromoteCols([]);
    setPromoteColId("");
    setPromoteCheck(null);
    setPromoteStrategy("smart");
    const assetIdToCheck = sourceAssetId || promoteTarget?.id;
    if (!targetDrawerId) return;
    setPromoteColsLoading(true);
    try {
      const [cols, chk] = await Promise.all([
        api.listCollections(token, targetDrawerId),
        assetIdToCheck ? api.checkPromoteConflict(token, assetIdToCheck, targetDrawerId) : Promise.resolve(null),
      ]);
      setPromoteCols(cols);
      setPromoteColId(chk?.existing_collection_id || cols[0]?.id || "");
      setPromoteCheck(chk);
      if (chk?.status === "title_conflict") setPromoteStrategy("merge_version");
    } catch (err) {
      toast.error((err as Error).message || "加载目标分类失败");
    } finally {
      setPromoteColsLoading(false);
    }
  };
  const loadMoveCols = async (targetDrawerId: string) => {
    setMoveDrawerId(targetDrawerId);
    setMoveCols([]);
    setMoveColId("");
    if (!targetDrawerId) return;
    setMoveColsLoading(true);
    try {
      setMoveCols((await api.listCollections(token, targetDrawerId)).filter((collection) => collection.has_access));
    } catch (err) {
      toast.error((err as Error).message || "加载目标分类失败");
    } finally {
      setMoveColsLoading(false);
    }
  };
  const openMoveModal = (targets: Asset[]) => {
    const eligible = targets.filter((asset) => canMoveAsset(asset, drawer, currentUser.id));
    if (!eligible.length) return;
    setMoveTargets(eligible);
    setMoveDrawerId("");
    setMoveCols([]);
    setMoveColId("");
    const candidate = allAccessibleDrawers.find((item) => item.id !== drawer.id && item.capabilities.includes("upload"));
    if (candidate) void loadMoveCols(candidate.id);
  };
  const handleMoveSubmit = () =>
    runBusy("move-assets", async () => {
      const target = allAccessibleDrawers.find((item) => item.id === moveDrawerId);
      if (!target || moveTargets.length === 0) return;
      const moved: Asset[] = [];
      const failed: string[] = [];
      for (const asset of moveTargets) {
        try {
          await api.moveAsset(token, asset.id, {
            expected_source_drawer_id: asset.drawer_id,
            target_drawer_id: target.id,
            target_collection_id: moveColId || null,
          });
          moved.push(asset);
        } catch (error) {
          failed.push(`${asset.title}: ${(error as Error).message || "移动失败"}`);
        }
      }
      setMoveTargets([]);
      setSelectedAssetIds((selected) => selected.filter((id) => !moved.some((asset) => asset.id === id)));
      if (moved.length > 0) {
        if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current);
        if (target.publish_policy === "pre_audit") {
          setMoveUndo(null);
          setMoveUndoSourceDrawerId(null);
          toast.success(`已移动 ${moved.length} 个文件，目标抽屉会先进入审批流程，审批期间无法撤销。`);
        } else {
          setMoveUndo(moved);
          setMoveUndoSourceDrawerId(target.id);
          moveUndoTimer.current = setTimeout(() => {
            setMoveUndo(null);
            setMoveUndoSourceDrawerId(null);
          }, 8000);
          toast.success(`已移动 ${moved.length} 个文件，可在 8 秒内撤销。`);
        }
        await loadWorkspace(true);
        await onRefreshAll();
      }
      if (failed.length > 0) toast.error(`${failed.length} 个文件未移动：${failed.join("；")}`);
    });
  const handleUndoMove = () =>
    runBusy("undo-move", async () => {
      const snapshots = moveUndo;
      const expectedSourceDrawerId = moveUndoSourceDrawerId;
      if (!snapshots?.length || !expectedSourceDrawerId) return;
      if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current);
      setMoveUndo(null);
      setMoveUndoSourceDrawerId(null);
      const restored: string[] = [];
      const failed: string[] = [];
      for (const asset of snapshots) {
        try {
          await api.moveAsset(token, asset.id, {
            expected_source_drawer_id: expectedSourceDrawerId,
            target_drawer_id: drawer.id,
            target_collection_id: asset.collection_id,
          });
          restored.push(asset.id);
        } catch (error) {
          failed.push(`${asset.title}: ${(error as Error).message || "撤销失败"}`);
        }
      }
      if (restored.length > 0) {
        toast.success(`已撤销 ${restored.length} 个文件的移动。`);
        await loadWorkspace(true);
        await onRefreshAll();
      }
      if (failed.length > 0) toast.error(`${failed.length} 个文件无法撤销：${failed.join("；")}`);
    });
  useEffect(
    () => () => {
      if (moveUndoTimer.current) clearTimeout(moveUndoTimer.current);
    },
    [],
  );
  const openPromoteModal = (asset: Asset) => {
    setPromoteTarget(asset);
    setPromoteDrawerId("");
    setPromoteCols([]);
    setPromoteColId("");
    setPromoteCheck(null);
    setPromoteStrategy("smart");
    const candidate = allAccessibleDrawers.find((d) => d.id !== drawer.id && d.capabilities.includes("upload"));
    if (candidate) void loadPromoteCols(candidate.id, asset.id);
  };
  const handlePromoteSubmit = () =>
    runBusy("promote", async () => {
      if (!promoteTarget) return;
      const strategy =
        promoteCheck?.status === "identical_exists" &&
        promoteColId &&
        promoteColId !== promoteCheck.existing_collection_id
          ? "reclassify_if_identical"
          : promoteStrategy;
      const forked = await api.promoteAsset(token, promoteTarget.id, {
        target_drawer_id: promoteDrawerId,
        target_collection_id: promoteColId || null,
        conflict_strategy: strategy,
        commit_message: promoteMsg,
      });
      if (strategy !== "reclassify_if_identical") {
        await api.triggerIngest(token, forked.id);
      }
      toast.success(
        strategy === "reclassify_if_identical"
          ? `已将目标抽屉现有《${promoteTarget.title}》移动至新子分类`
          : promoteCheck?.status === "origin_upgradeable"
            ? `已将《${promoteTarget.title}》同源升版为 v${forked.current_version_num}（含 Git Diff，复用 AI 缓存）`
            : `已将《${promoteTarget.title}》投递至目标抽屉，完整保留最源头血缘并零成本复用 AI 提取缓存`,
      );
      setPromoteTarget(null);
      await loadWorkspace(true);
      await onRefreshAll();
    });
  const openRelayModal = (asset: Asset) => {
    setRelayTarget(asset);
    setRelayUserIds([]);
    setRelayMode("temp_share");
    setRelayNoteText("");
    setRelayExpires("7");
    setRelayRiskConfirm(false);
  };
  const handleRelaySubmit = () => {
    if (!relayTarget) return;
    if (relayUserIds.length === 0) {
      toast.info("请至少选择一位接收同事");
      return;
    }
    if (drawer.drawer_type === "personal" && !relayRiskConfirm) {
      toast.info("个人私有抽屉接力属于高风险操作，请先确认风险提示");
      return;
    }
    void runBusy("relay", async () => {
      const res = await api.createRelay(token, {
        asset_id: relayTarget.id,
        recipient_user_ids: relayUserIds,
        relay_mode: relayMode,
        recommendation_note: relayNoteText.trim(),
        expires_days: Number(relayExpires) || 7,
        confirm_risk: relayRiskConfirm,
      });
      toast.success(
        `已向 ${res.count} 位同事发出接力推荐（短码 #${res.items[0]?.short_code || ""}），对方可在待办/飞书卡片采纳、反馈或转发`,
      );
      setRelayTarget(null);
      await onRefreshAll();
    });
  };
  const handleCreateCollection = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newColName.trim()) return toast.info("请输入新分类名称");
    void runBusy("new-col", async () => {
      await api.createCollection(token, drawer.id, { name: newColName.trim(), collection_kind: newColKind });
      setNewColName("");
      toast.success(`已创建分类【${newColName.trim()}】`);
      await loadWorkspace(true);
    });
  };
  const handleGrantSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!subjectId) return toast.info("请选择要授权的对象");
    void runBusy("grant", async () => {
      await api.upsertDrawerGrant(token, drawer.id, {
        subject_type: subjectType,
        subject_id: subjectId,
        role: grantRole,
        expires_days: grantDays ? Number(grantDays) : null,
      });
      toast.success("成员/组织授权已更新，权限即时生效");
      setSubjectId("");
      setGrantDays("");
      await loadWorkspace(true);
    });
  };
  const handleKick = (grant: DrawerGrant) =>
    runBusy(`kick-${grant.id}`, async () => {
      await api.kickMember(token, drawer.id, grant.id);
      setCollectionRulesRevision((revision) => revision + 1);
      toast.success(`已撤销【${grant.subject_label}】的抽屉授权及分类放行`);
      await loadWorkspace(true);
    });
  const handleDissolveConfirm = () =>
    runBusy("dissolve", async () => {
      const res = await api.dissolveDrawer(token, drawer.id);
      setConfirmDissolve(false);
      toast.success(`抽屉已解散，已回收 ${formatBytes(res.reclaimed_bytes)} 空间`);
      await onRefreshAll();
    });
  const handleSaveWikiEdit = () =>
    runBusy("wiki-save", async () => {
      if (!wikiDetail) return;
      await api.editWikiPage(token, wikiDetail.id, {
        content_md: wikiDraftMd,
        locked_by_human: wikiLockDraft,
        change_summary: wikiSummaryDraft,
      });
      toast.success("Wiki 页面已保存新修订并刷新索引");
      await loadWorkspace(true);
    });
  const handleToggleWikiLock = () =>
    runBusy("wiki-lock", async () => {
      if (!wikiDetail) return;
      const nextLock = !wikiDetail.locked_by_human;
      await api.editWikiPage(token, wikiDetail.id, {
        content_md: wikiDetail.content_md,
        locked_by_human: nextLock,
        change_summary: nextLock ? "开启人工锁定保护" : "解除人工锁定",
      });
      toast.success(nextLock ? "已开启人工锁定：AI 后续仅能提交候选修订" : "已解除人工锁定：AI 可直接增量编译本页");
      await loadWikiDetail(wikiDetail.id);
    });
  const handleWikiCandidateDecision = (revId: string, decision: "approve" | "reject") =>
    runBusy(`cand-${revId}-${decision}`, async () => {
      if (!wikiDetail?.can_review || !wikiDetail.revisions.some((revision) => revision.id === revId && revision.status === "candidate_pending")) return;
      await api.decideWikiCandidate(
        token,
        revId,
        decision,
        `Web 端${decision === "approve" ? "合入" : "驳回"}候选修订`,
      );
      toast.success(decision === "approve" ? "已合入 AI 候选修订" : "已驳回候选修订");
      await loadWorkspace(true);
    });
  const rollbackAsset = (assetId: string, version: number) =>
    runBusy(`restore-${version}`, async () => {
      const updated = await api.rollbackAssetVersion(token, assetId, version);
      toast.success(updated.publish_status === "published"
        ? `已将 v${version} 恢复为新版本 v${updated.current_version_num}`
        : "已从历史版本恢复，等待审批");
      await Promise.all([openLineage(assetId), loadWorkspace(true), onRefreshAll()]);
    });
  const handleWikiRollback = (revId: string) =>
    runBusy(`rollback-${revId}`, async () => {
      if (!wikiDetail?.can_rollback || revId === wikiDetail.current_revision_id || !wikiDetail.revisions.some((revision) => revision.id === revId && revision.status === "committed")) return;
      await api.rollbackWikiPage(token, wikiDetail.id, revId);
      toast.success("已回滚至所选历史修订");
      await loadWorkspace(true);
    });
  const runSearch = () => void runBusy("search", async () => void (await loadWorkspace(true)));
  const quotaPct = Math.min(
    100,
    Math.round(
      ((drawer.quota.used_bytes + drawer.quota.allocated_to_children_bytes) /
        Math.max(1, drawer.quota.quota_limit_bytes)) *
        100,
    ),
  );
  const privacy = PRIVACY[drawer.ai_privacy_mode] || [`AI 隐私: ${drawer.ai_privacy_mode}`, "gray"];
  const searchableDrawers = allAccessibleDrawers.filter((d) => d.id !== drawer.id && d.capabilities.includes("upload"));
  const selectableAssetIds = assets.filter((asset) => canMoveAsset(asset, drawer, currentUser.id)).map((asset) => asset.id);
  const selectedAssets = assets.filter((asset) => selectedAssetIds.includes(asset.id) && canMoveAsset(asset, drawer, currentUser.id));
  const wikiGroups = [
    {
      label: "按子分类目录专题页",
      items: wikiPages.filter((w) => w.page_type !== "index" && w.page_type !== "log" && w.collection_id),
    },
    {
      label: "通用/未分类知识页",
      items: wikiPages.filter((w) => w.page_type !== "index" && w.page_type !== "log" && !w.collection_id),
    },
    { label: "总目录与变更时间线", items: wikiPages.filter((w) => w.page_type === "index" || w.page_type === "log") },
  ].filter((g) => g.items.length > 0);
  const tabBtnCls = (active: boolean) =>
    cn("f ic g5 r2 p3 pv tm fm ta d1 active:scale-[0.98]", active ? "s9 cw ss shadow-slate-900/20" : "c6 hb1 ht9");
  const subjectOptions =
    subjectType === "user"
      ? users.map((u) => [u.id, `${u.display_name} (@${u.username})`])
      : subjectType === "department"
        ? departments.map((d) => [d.id, d.name])
        : groups.map((g) => [g.id, g.name]);
  return (
    <div className="space-y-4">
      <Card className="p-5">
        <div className="f fw is jb gap-4">
          <div>
            <div className="f fw ic g2">
              <h2 className="text-xl f7 c9">{drawer.name}</h2>
              <Badge tone="blue">{TYPE_LABEL[drawer.drawer_type] || "公司公共大抽屉"}</Badge>
              <Badge tone={privacy[1]}>{privacy[0]}</Badge>
              <Badge tone="green">我的角色: {ROLE_LABELS[drawer.effective_role || ""] || "受限角色"}</Badge>
              <Badge tone={drawer.auto_compile_wiki ? "indigo" : "amber"}>
                {drawer.auto_compile_wiki ? "Wiki: 上传自动编译" : "省流模式: 自动分类+打标 (按需Wiki)"}
              </Badge>
              {canConfigureDrawer && (
                <Button
                  variant="outline"
                  size="xs"
                  className="rounded-full"
                  loading={busy === "auto-wiki"}
                  onClick={() => void handleToggleAutoWiki()}
                >
                  {drawer.auto_compile_wiki ? "切回省流按需" : "开启自动编Wiki"}
                </Button>
              )}
              {drawer.drawer_type !== "personal" && (
                <Button
                  variant={subId ? "primary" : "outline"}
                  size="xs"
                  className="rounded-full"
                  loading={busy === "sub-drawer"}
                  icon={subId ? <Bell className="hy wy" /> : <BellOff className="hy wy" />}
                  onClick={() =>
                    void runBusy("sub-drawer", async () => {
                      if (subId) {
                        await api.deleteSubscription(token, subId);
                        setSubId(null);
                        toast.info(`已取消关注【${drawer.name}】实时动态`);
                      } else {
                        const res = await api.createSubscription(token, { drawer_id: drawer.id });
                        setSubId(res.id);
                        toast.success(`已订阅【${drawer.name}】实时变动推送`);
                      }
                    })
                  }
                >
                  {subId ? "已关注推送" : "关注动态推送"}
                </Button>
              )}
            </div>
            <p className="m1 tm c5">{drawer.description || "暂无抽屉说明"}</p>
          </div>
          <div className="min-w-[230px] r2 b b1 s50 p-3">
            <div className="f jb tx c6">
              <span>抽屉空间配额</span>
              <span className="font-semibold">
                {formatBytes(drawer.quota.used_bytes)} / {formatBytes(drawer.quota.quota_limit_bytes)}
              </span>
            </div>
            <Progress
              value={quotaPct}
              tone={quotaPct >= 90 ? "red" : quotaPct >= 70 ? "amber" : "blue"}
              className="mt-1.5"
              label="抽屉空间配额已使用比例"
            />
            <div className="m1 text-right t1 c4">已使用 {quotaPct}%</div>
          </div>
        </div>
        <div className="m4 f fw ic jb g3 border-t b1 pt-3">
          <div className="f fw g2" role="tablist" aria-label="抽屉内容视图">
            {(
              [
                { key: "files", label: "文件与图库", count: assets.length, Icon: FileText },
                { key: "wiki", label: "LLM Wiki 知识页", count: wikiPages.length, Icon: BookOpen },
                { key: "members", label: "成员与动态权限", count: grants.length, Icon: Shield },
              ] as const
            ).map(({ key, label, count, Icon }) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={tab === key}
                onClick={() => setTab(key)}
                className={tabBtnCls(tab === key)}
              >
                <Icon className="hx wx" /> {label}
                <span
                  className={cn(
                    "rf p1 y1 t1 f6 leading-none tabular-nums tc",
                    tab === key ? "bg-white/15 cw" : "s1 c5",
                  )}
                >
                  {count}
                </span>
              </button>
            ))}
          </div>
          {drawer.drawer_type === "collab" && drawer.owner_user_id === currentUser.id && (
            <Button
              variant="danger-outline"
              icon={<Trash2 className="h3 w3" />}
              onClick={() => setConfirmDissolve(true)}
            >
              解散并回收空间
            </Button>
          )}
        </div>
      </Card>
      {uploadState && (
        <div className="ui-slide-up r3 b border-blue-200 bg-blue-50/70 px-4 y3">
          <div className="f ic jb g3 tx text-blue-800">
            <span className="f min-w-0 ic g2">
              <Spinner className="h3 w3" />
              <span className="truncate">
                正在上传并自动分类 / 压缩识图 / 打标 ({uploadState.current}/{uploadState.total})：{uploadState.name}
              </span>
            </span>
            <span className="s0 f6">{Math.round((uploadState.done / uploadState.total) * 100)}%</span>
          </div>
          <Progress
            value={Math.max(4, Math.round((uploadState.done / uploadState.total) * 100))}
            className="m2 h-1.5"
          />
          <div className="m1 t1 cb">上传完成后将自动触发 AI 分类、打标、检索切片与血缘建档，请勿关闭页面…</div>
        </div>
      )}
      {tab === "files" && (
        <div className="ui-fade-in gd gc gap-4 lg:grid-cols-4">
          <Card className="p-4">
            <h3 className="tx f6 up tw c5">子分类目录</h3>
            <div className="m2 v1">
              {[{ id: null, name: "全部文件" }, ...collections].map((c) => {
                const isAuto = Boolean((c as Collection).custom_schema_json?.auto_created);
                const selected = selectedColId === c.id;
                return (
                  <button
                    key={c.id ?? "all"}
                    type="button"
                    onClick={() => {
                      if (selected) return;
                      setAssets([]);
                      setSubmissions([]);
                      setSelectedAssetIds([]);
                      setSelectedColId(c.id);
                    }}
                    className={cn(
                      "f wf ic jb g2 r2 p3 y2 tl tm ta d1 active:scale-[0.99]",
                      selected ? "bb f6 cb7" : "c7 hb0",
                    )}
                  >
                    <span className="truncate">{c.name}</span>
                    {"collection_kind" in c && (
                      <div className="f s0 ic g1">
                        {isAuto && (
                          <Badge tone="purple" className="rd px-1 y1 t0">
                            AI自动
                          </Badge>
                        )}
                        <span className="t1 c4">{c.collection_kind}</span>
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
            {canManageCol && (
              <form onSubmit={handleCreateCollection} className="m4 v2 border-t b1 pt-3">
                <div className="f ic g1 tx fm c6">
                  <FolderPlus className="h3 w3" /> 自定义新分类
                </div>
                <Input
                  value={newColName}
                  onChange={(e) => setNewColName(e.target.value)}
                  placeholder="如：华东客户资料"
                  disabled={busy === "new-col"}
                  className="ui-input-sm"
                />
                <div className="f g5">
                  <Select
                    value={newColKind}
                    onChange={(e) => setNewColKind(e.target.value as typeof newColKind)}
                    disabled={busy === "new-col"}
                    className="ui-input-sm f1"
                  >
                    <option value="general">通用</option>
                    <option value="gallery">图库</option>
                    <option value="customer">客户资源</option>
                    <option value="worklog">工作记录</option>
                  </Select>
                  <Button type="submit" variant="dark" size="xs" loading={busy === "new-col"}>
                    添加
                  </Button>
                </div>
              </form>
            )}
          </Card>
          <div
            onDragEnter={(e) => {
              if (canUpload) {
                e.preventDefault();
                setDragOver(true);
              }
            }}
            onDragOver={(e) => {
              if (canUpload) {
                e.preventDefault();
                e.dataTransfer.dropEffect = "copy";
              }
            }}
            onDragLeave={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false);
            }}
            onDrop={(e) => {
              if (!canUpload) return;
              e.preventDefault();
              setDragOver(false);
              if (e.dataTransfer.files?.length) void uploadBatchFiles(e.dataTransfer.files);
            }}
            className={cn(
              "relative r3 b bw p-4 ss ta d2 lg:col-span-3",
              dragOver ? "border-blue-400 bg-blue-50/40 ring-2 ring-blue-300/60" : "border-slate-200",
            )}
          >
            {dragOver && (
              <div className="pe absolute inset-0 z-10 f ic jc r3 bg-blue-50/80 tm f6 cb7">
                <Upload className="mr-2 h-5 w-5" /> 松开鼠标，上传到当前抽屉
              </div>
            )}
            <div className="mb-4 f fw ic jb g2">
              <div className="f f1 ic g2">
                <div className="relative max-w-sm f1">
                  <Search className="pe absolute left-2.5 top-2.5 hx wx c4" />
                  <Input
                    value={searchQ}
                    onChange={(e) => setSearchQ(e.target.value)}
                    placeholder="按文件名筛选（回车搜索）"
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        runSearch();
                      }
                    }}
                    className="pv pl-8 pr-8"
                  />
                  {searchQ && (
                    <CloseButton
                      className="absolute right-1.5 top-1.5 p-1 [&>svg]:h-3.5 [&>svg]:w-3.5"
                      label="清空搜索关键词"
                      onClick={() => {
                        setSearchQ("");
                        void runBusy("search", async () => void (await loadWorkspace(true, "")));
                      }}
                    />
                  )}
                </div>
                <Button variant="outline" loading={busy === "search"} onClick={runSearch}>
                  搜索
                </Button>
                {refreshing && (
                  <span className="f ic g1 tx c4">
                    <Spinner className="hy wy" /> 同步中…
                  </span>
                )}
              </div>
              <div className="f ic g2">
                <div className="f r2 b b2 p-0.5">
                  {(
                    [
                      ["list", List, "列表视图"],
                      ["gallery", Grid, "图库瀑布流"],
                    ] as const
                  ).map(([mode, Icon, label]) => (
                    <button
                      key={mode}
                      type="button"
                      onClick={() => setViewMode(mode)}
                      aria-label={label}
                      title={label}
                      className={cn("ui-press r1 p-1.5 ta d1", viewMode === mode ? "s9 cw ss" : "c5 hb1 ht8")}
                    >
                      <Icon className="hx wx" />
                    </button>
                  ))}
                </div>
                {canUpload && (
                  <>
                    <input ref={uploadInputRef} type="file" multiple className="hidden" onChange={handleUpload} />
                    <Select
                      aria-label="审批通过后通知"
                      title="若抽屉需要审批，将先只通知审批管理层；审批通过发布后才按此选项分发"
                      value={notifyMode}
                      onChange={(e) =>
                        setNotifyMode(e.target.value as "silent" | "members" | "groups" | "members_and_groups")
                      }
                      disabled={uploading}
                      className="ui-input-sm w-auto"
                    >
                      <option value="members">通过后通知：管理与已订阅成员</option>
                      <option value="silent">通过后通知：静默归档（不打扰）</option>
                      {drawer.drawer_type !== "personal" && (
                        <>
                          <option value="groups">通过后通知：已授权群</option>
                          <option value="members_and_groups">通过后通知：全公司成员与已授权群</option>
                        </>
                      )}
                    </Select>
                    <Button
                      variant="primary"
                      size="md"
                      loading={uploading}
                      icon={<Upload className="hx wx" />}
                      onClick={() => uploadInputRef.current?.click()}
                    >
                      {uploading
                        ? `正在上传 ${uploadState?.current}/${uploadState?.total}…`
                        : "上传图片 / 文档（支持多选）"}
                    </Button>
                  </>
                )}
              </div>
            </div>
            {viewMode === "list" && selectableAssetIds.length > 0 && (
              <div className="mb-3 f fw ic jb g2 r2 b b1 bg-slate-50 px-3 py-2">
                <label className="f ic g2 tx c7">
                  <input
                    type="checkbox"
                    aria-label="全选可移动文件"
                    checked={selectableAssetIds.every((id) => selectedAssetIds.includes(id))}
                    onChange={(event) =>
                      setSelectedAssetIds((selected) =>
                        event.target.checked
                          ? Array.from(new Set([...selected, ...selectableAssetIds]))
                          : selected.filter((id) => !selectableAssetIds.includes(id)),
                      )
                    }
                  />
                  可移动文件 {selectedAssets.length} / {selectableAssetIds.length} 已选
                </label>
                <div className="f ic g2">
                  <Button
                    size="xs"
                    variant="primary-soft"
                    disabled={selectedAssets.length === 0}
                    icon={<FolderPlus className="h3 w3" />}
                    onClick={() => openMoveModal(selectedAssets)}
                  >
                    移动所选文件
                  </Button>
                  {selectedAssetIds.length > 0 && (
                    <Button size="xs" variant="soft" onClick={() => setSelectedAssetIds([])}>
                      清除选择
                    </Button>
                  )}
                </div>
              </div>
            )}
            {moveUndo && (
              <div className="mb-3 f fw ic jb g2 r2 b border-emerald-200 bg-emerald-50 px-3 py-2 tx text-emerald-800">
                <span>刚移动了 {moveUndo.length} 个文件。</span>
                <Button size="xs" variant="outline" disabled={!!busy} onClick={() => void handleUndoMove()}>
                  撤销移动
                </Button>
              </div>
            )}
            {loading ? (
              <div className="v3 py-1" aria-label="正在加载资产">
                {[0, 1, 2, 3].map((i) => (
                  <div key={i} className="f ic g3 r2 b b1 p-3">
                    <Skeleton className="h-10 w-10 s0 r2" />
                    <div className="f1 v2">
                      <Skeleton className="h3 w-1/3" />
                      <Skeleton className="hy w-1/2" />
                    </div>
                    <Skeleton className="h-6 w-16 s0" />
                  </div>
                ))}
              </div>
            ) : assets.length === 0 ? (
              <div className="ui-fade-in r3 b border-dashed b2 py-14 tcc">
                <FileText className="mx-auto mb-2 h-8 w-8 c3" />
                <div className="tm c4">
                  {canUpload
                    ? "当前分类暂无文件，可直接拖拽或点击右上角“上传图片 / 文档”。"
                    : "当前分类暂无文件（你当前只有查看权限）。"}
                </div>
                {!drawer.auto_compile_wiki && (
                  <div className="m1 tx c4">
                    （默认开启轻量省流：自动压缩大图送 AI 识图 + 自动分类/新建子分类 + 自动打标，不自动消耗 Token 编译
                    Wiki）
                  </div>
                )}
              </div>
            ) : viewMode === "gallery" ? (
              <div className="gd grid-cols-2 g3 sm:grid-cols-3 md:grid-cols-4">
                {assets.map((a) => (
                  <div key={a.id} className="ui-lift group oh r3 b b2 s50">
                    <div onClick={() => void openPreview(a)} className="relative f h-36 cp ic jc oh s1">
                      {a.has_thumbnail ? (
                        <img
                          src={api.assetThumbUrl(a)}
                          alt={a.title}
                          className="h-full wf object-cover tt duration-300 group-hover:scale-[1.04]"
                        />
                      ) : (
                        <FileText className="h-10 w-10 c4 tt duration-300 group-hover:scale-110" />
                      )}
                      <span className="pe absolute inset-0 f ic jc bg-slate-900/0 tx fm cw opacity-0 ta d2 group-hover:bg-slate-900/35 group-hover:opacity-100">
                        <Eye className="mr-1 hx wx" /> 点击预览
                      </span>
                    </div>
                    <div className="p-2.5">
                      <p className="tr tx f6 c8" title={a.title}>
                        {a.title}
                      </p>
                      <div className="m1 f ic jb g1 t0">
                        <span className="tr rd bb p1 y1 cb7">
                          {a.collection_id ? colNameById.get(a.collection_id) || "已归类" : "未分类"}
                        </span>
                        <span className="s0 c5">
                          v{a.current_version_num} · {formatBytes(a.size_bytes)}
                        </span>
                      </div>
                      {a.tags_json.length > 0 && (
                        <div className="mt-1.5 f fw g1">
                          {a.tags_json.slice(0, 3).map((tag) => (
                            <span key={tag} className="rd bg-purple-50 px-1 y1 t0 cp7">
                              #{tag}
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="mt-1.5 f justify-end">
                        {canMoveAsset(a, drawer, currentUser.id) && (
                          <button
                            type="button"
                            onClick={() => openMoveModal([a])}
                            className="ui-press rd p1 y1 t1 fm cb transition hbb"
                          >
                            移动
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => void openLineage(a.id)}
                          className="ui-press rd p1 y1 t1 fm cb transition hbb"
                        >
                          溯源
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="dv ds1">
                {assets.map((a) => {
                  const meta = a.extracted_metadata_json;
                  const clsMeta = meta?.classification;
                  const visComp = meta?.vision_compression;
                  const isAutoCls = clsMeta?.mode?.startsWith("ai_") || clsMeta?.mode === "rule_created";
                  const colLabel = a.collection_id
                    ? colNameById.get(a.collection_id) || clsMeta?.collection_name || "已归类"
                    : "未分类";
                  const busyVersion = busy === `version-${a.id}`;
                  return (
                    <div key={a.id} className="-mx-2 f fw ic jb g3 r2 p2 y3 tc hover:bg-slate-50/80">
                      <div className="f min-w-0 ic g3">
                        {canMoveAsset(a, drawer, currentUser.id) && (
                          <input
                            type="checkbox"
                            aria-label={`选择文件 ${a.title}`}
                            checked={selectedAssetIds.includes(a.id)}
                            onChange={(event) =>
                              setSelectedAssetIds((selected) =>
                                event.target.checked ? [...selected, a.id] : selected.filter((id) => id !== a.id),
                              )
                            }
                          />
                        )}
                        <div className="f h-10 w-10 s0 ic jc oh r2 s1">
                          {a.has_thumbnail ? (
                            <img src={api.assetThumbUrl(a)} alt={a.title} className="h-full wf object-cover" />
                          ) : a.mime_type.startsWith("image/") ? (
                            <ImageIcon className="h-5 w-5 text-blue-500" />
                          ) : (
                            <FileText className="h-5 w-5 c5" />
                          )}
                        </div>
                        <div className="min-w-0">
                          <div className="f fw ic g2">
                            <span className="tr fm c9">{a.title}</span>
                            <Badge tone="gray" className="rd p1 y1 f0 t1">
                              v{a.current_version_num}
                            </Badge>
                            <Badge tone="blue" className="rd p1 y1 t1">
                              分类：{colLabel}
                            </Badge>
                            {isAutoCls && (
                              <Badge tone="purple" className="rd p1 y1 t0">
                                {clsMeta?.mode === "ai_created" || clsMeta?.mode === "rule_created"
                                  ? "AI自动新建分类"
                                  : "AI自动归类"}
                              </Badge>
                            )}
                            {visComp?.compressed && (
                              <Badge tone="green" className="rd p1 y1 t0">
                                识图压缩 {formatBytes(visComp.vision_bytes)} (原图 {formatBytes(visComp.original_bytes)}
                                )
                              </Badge>
                            )}
                            {a.publish_status === "pending_stage1" && (
                              <Badge tone="amber" className="rd p1 y1 t1">
                                待初审
                              </Badge>
                            )}
                            {a.publish_status === "pending_stage2" && (
                              <Badge tone="orange" className="rd p1 y1 t1">
                                待终审
                              </Badge>
                            )}
                            {a.publish_status === "rejected" && (
                              <Badge tone="red" className="rd p1 y1 t1">
                                已驳回
                              </Badge>
                            )}
                            {a.publish_status === "retracted" && (
                              <Badge tone="gray" className="rd p1 y1 t1">
                                已撤回
                              </Badge>
                            )}
                          </div>
                          <p className="tx c5">
                            {formatBytes(a.size_bytes)} · 创建人 {a.creator_name} · 来源 {a.derivation_type}
                            {clsMeta?.reason ? ` · 归类依据：${clsMeta.reason}` : ""}
                          </p>
                          {(a.tags_json.length > 0 ||
                            meta?.vision_description ||
                            meta?.ocr_text ||
                            (a.related_wiki_refs && a.related_wiki_refs.length > 0)) && (
                            <div className="m1 v1">
                              {a.tags_json.length > 0 && (
                                <div className="f fw g1">
                                  {a.tags_json.map((tag) => (
                                    <span key={tag} className="rd bg-purple-50 p1 y1 t0 cp7">
                                      #{tag}
                                    </span>
                                  ))}
                                </div>
                              )}
                              {a.related_wiki_refs && a.related_wiki_refs.length > 0 && (
                                <div className="f fw g1">
                                  {a.related_wiki_refs.map((ref) => (
                                    <button
                                      key={ref.wiki_page_id}
                                      type="button"
                                      onClick={() => {
                                        if (ref.is_same_drawer) {
                                          setTab("wiki");
                                          setSelectedWikiId(ref.wiki_page_id);
                                          void loadWikiDetail(ref.wiki_page_id);
                                        } else if (onJumpToWiki) {
                                          onJumpToWiki(ref.drawer_id, ref.wiki_page_id);
                                        }
                                      }}
                                      className={cn(
                                        "ui-press rd p1 y1 t0 fm tc",
                                        ref.is_same_drawer
                                          ? "bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                          : "bg-indigo-50 text-indigo-700 hover:bg-indigo-100",
                                      )}
                                      title={
                                        ref.is_same_drawer
                                          ? "点击在本抽屉打开对应 Wiki 知识页"
                                          : `点击跳转到【${ref.drawer_name}】查看已编译的 Wiki，无需重复编译`
                                      }
                                    >
                                      {ref.is_same_drawer
                                        ? `已编入本库 Wiki：${ref.title}`
                                        : `已在【${ref.drawer_name}】编入 Wiki（点此直达）`}
                                    </button>
                                  ))}
                                </div>
                              )}
                              {meta?.vision_description && (
                                <p className="tr t1 c6">AI 识图：{meta.vision_description}</p>
                              )}
                              {meta?.ocr_text && <p className="tr t1 ci7">OCR 文字：{meta.ocr_text}</p>}
                            </div>
                          )}
                        </div>
                      </div>
                      <div className="f fw ic g5">
                        {canUpload && collections.length > 0 && (
                          <Select
                            aria-label="调整分类"
                            title="手动调整所属子分类"
                            value={a.collection_id || ""}
                            disabled={busy === `reclass-${a.id}`}
                            onChange={(e) => void handleReclassifyAsset(a, e.target.value)}
                            className="ui-input-sm w-auto py-1 tx"
                          >
                            <option value="">未分类</option>
                            {collections.map((c) => (
                              <option key={c.id} value={c.id}>
                                {c.name}
                              </option>
                            ))}
                          </Select>
                        )}
                        <Button
                          size="xs"
                          variant="outline"
                          icon={<Eye className="h3 w3" />}
                          onClick={() => void openPreview(a)}
                        >
                          预览
                        </Button>
                        {a.can_download ? (
                          <a
                            href={api.assetDownloadUrl(a) || undefined}
                            target="_blank"
                            rel="noreferrer"
                            className={btnClass("outline", "xs")}
                          >
                            <Download className="h3 w3" /> 下载
                          </a>
                        ) : (
                          <span className="r1 s1 p2 py-1 t1 c4">禁下载</span>
                        )}
                        {canUpload && (
                          <>
                            <label className={cn(btnClass("outline", "xs"), busyVersion && "pe opacity-55")}>
                              {busyVersion ? <Spinner className="h3 w3" /> : <GitCommit className="h3 w3" />}
                              {busyVersion ? "上传中…" : "传新版"}
                              <input
                                type="file"
                                className="hidden"
                                disabled={busyVersion}
                                onChange={(e) => handleUploadNewVersion(a, e)}
                              />
                            </label>
                            {a.publish_status === "published" &&
                              (a.related_wiki_refs?.some((r) => r.is_same_drawer) ? (
                                <span className="r1 bg-emerald-50 p2 py-1 t1 text-emerald-700">
                                  已入编 v{a.current_version_num}
                                </span>
                              ) : (
                                <Button
                                  size="xs"
                                  variant="purple-soft"
                                  loading={busy === `ingest-${a.id}`}
                                  icon={<Sparkles className="h3 w3" />}
                                  onClick={() => void handleTriggerIngest(a)}
                                >
                                  编译 Wiki
                                </Button>
                              ))}
                          </>
                        )}
                        {a.can_download && (
                          <Button
                            size="xs"
                            variant="primary-soft"
                            icon={<Share2 className="h3 w3" />}
                            onClick={() => openPromoteModal(a)}
                          >
                            投递到大抽屉
                          </Button>
                        )}
                        {canMoveAsset(a, drawer, currentUser.id) && (
                          <Button
                            size="xs"
                            variant="outline"
                            icon={<FolderPlus className="h3 w3" />}
                            onClick={() => openMoveModal([a])}
                          >
                            移动
                          </Button>
                        )}
                        {a.can_download && (
                          <Button
                            size="xs"
                            variant="outline"
                            icon={<Send className="h3 w3" />}
                            onClick={() => openRelayModal(a)}
                          >
                            接力推荐
                          </Button>
                        )}
                        <Button
                          size="xs"
                          variant="indigo-soft"
                          loading={lineageAssetId === a.id}
                          icon={<GitBranch className="h3 w3" />}
                          onClick={() => void openLineage(a.id)}
                        >
                          追寻最源头
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
          {submissions.length > 0 && (
            <div className="mt-4 r3 b border-amber-200 bg-amber-50/40 p-3.5">
              <button
                type="button"
                onClick={() => setShowSubmissions((v) => !v)}
                className="f wf ic jb g2 tl tx f6 text-amber-900"
              >
                <span>
                  我的投稿 / 审核中与已驳回（{submissions.length}）— 仅上传人与审批管理员可见，不会混入公共列表
                </span>
                <span className="t1">{showSubmissions ? "收起" : "展开"}</span>
              </button>
              {showSubmissions && (
                <div className="mt-2.5 dv ds1">
                  {submissions.map((s) => {
                    const revNote = s.extracted_metadata_json?.review?.note;
                    const revBy = s.extracted_metadata_json?.review?.decider_name;
                    const busyVer = busy === `version-${s.id}`;
                    const canEditDraft =
                      s.created_by === currentUser.id ||
                      currentUser.global_role === "super_admin" ||
                      drawer.owner_user_id === currentUser.id;
                    const canDeleteDraft =
                      (s.created_by === currentUser.id &&
                        ["pending_stage1", "rejected", "retracted"].includes(s.publish_status)) ||
                      currentUser.global_role === "super_admin" ||
                      drawer.owner_user_id === currentUser.id;
                    return (
                      <div key={s.id} className="f fw ic jb g3 py-2.5">
                        <div className="min-w-0 flex-1">
                          <div className="f fw ic g2">
                            <span className="tr fm c9">{s.title}</span>
                            <Badge tone="gray" className="rd p1 y1 f0 t1">
                              v{s.current_version_num}
                            </Badge>
                            {s.publish_status === "pending_stage1" && <Badge tone="amber">待初审</Badge>}
                            {s.publish_status === "pending_stage2" && <Badge tone="orange">待终审</Badge>}
                            {s.publish_status === "rejected" && <Badge tone="red">已驳回</Badge>}
                            {s.publish_status === "retracted" && <Badge tone="gray">已撤回</Badge>}
                          </div>
                          <p className="m1 tx c5">
                            {formatBytes(s.size_bytes)} · 投稿人 {s.creator_name}
                            {revBy ? ` · 处理人 ${revBy}` : ""}
                            {revNote ? ` · 备注：${revNote}` : ""}
                          </p>
                        </div>
                        <div className="f fw ic g2">
                          <Button
                            size="xs"
                            variant="outline"
                            icon={<Eye className="h3 w3" />}
                            onClick={() => void openPreview(s)}
                          >
                            预览
                          </Button>
                          {canEditDraft && (
                            <label className={cn(btnClass("primary-soft", "xs"), busyVer && "pe opacity-55")}>
                              {busyVer ? <Spinner className="h3 w3" /> : <GitCommit className="h3 w3" />}
                              {busyVer ? "上传中…" : "传新版重审"}
                              <input
                                type="file"
                                className="hidden"
                                disabled={busyVer}
                                onChange={(e) => handleUploadNewVersion(s, e)}
                              />
                            </label>
                          )}
                          {canDeleteDraft && (
                            <Button
                              size="xs"
                              variant="danger-outline"
                              loading={busy === `del-${s.id}`}
                              icon={<Trash2 className="h3 w3" />}
                              onClick={() => void handleDeleteDraft(s)}
                            >
                              删除草稿
                            </Button>
                          )}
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
      {tab === "wiki" && (
        <div className="ui-fade-in grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(12rem,0.29fr)_minmax(0,1fr)]">
          <aside className="min-w-0 space-y-4" aria-label="知识页目录和引用">
            <Card className="p-4">
              <h3 className="tx f6 up tw c5">知识页目录</h3>
              {canUpload && (
                <Button
                  variant="purple-soft"
                  className="mt-2.5 wf"
                  loading={busy === "compile-wiki"}
                  icon={<Sparkles className="h3 w3" />}
                  onClick={() => void handleCompileDrawerWiki()}
                >
                  一键整理未编译文件
                </Button>
              )}
              <div className="mt-3 v3">
                {loading ? (
                  <div className="space-y-2">
                    {[0, 1, 2].map((i) => (
                      <Skeleton key={i} className="h-11 wf r2" />
                    ))}
                  </div>
                ) : wikiGroups.length === 0 ? (
                  <p className="py-4 tx lr c4">
                    {canUpload ? "当前没有知识页。可以整理抽屉里已发布的文件，按分类生成知识页。" : "当前没有可查看的知识页。"}
                  </p>
                ) : (
                  wikiGroups.map((grp) => (
                    <div key={grp.label}>
                      <div className="mb-1 px-1 t0 f6 up tw c4">
                        {grp.label} ({grp.items.length})
                      </div>
                      <div className="space-y-1">
                        {grp.items.map((w) => (
                          <button
                            key={w.id}
                            type="button"
                            aria-current={selectedWikiId === w.id ? "page" : undefined}
                            onClick={() => void loadWikiDetail(w.id)}
                            className={cn(
                              "f wf ic jb g2 r2 p3 y2 tl tm ta d1 active:scale-[0.99]",
                              selectedWikiId === w.id ? "bi50 f6 ci8" : "c7 hb0",
                            )}
                          >
                            <div className="min-w-0">
                              <div className="truncate">{w.title}</div>
                              {w.collection_name && <div className="t0 c4">分类：{w.collection_name}</div>}
                            </div>
                            <div className="f s0 ic g1">
                              {w.locked_by_human && <Lock className="hy wy ca6" />}
                              {w.pending_candidates > 0 && (
                                <span className="rf bg-amber-100 p1 t0 f7 ca8">{w.pending_candidates}</span>
                              )}
                            </div>
                          </button>
                        ))}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </Card>
            {!wikiLoading && wikiDetail && (
              <>
                {(wikiDetail.backlinks?.length || 0) > 0 && (
                  <Card className="p-4">
                    <h4 className="tx f6 up tw c5">引用本页的知识页</h4>
                    <div className="m2 flex flex-wrap gap-1.5">
                      {(wikiDetail.backlinks || []).map((b) => (
                        <button
                          key={b.id}
                          type="button"
                          onClick={() => void loadWikiDetail(b.id)}
                          className="rounded-lg border b1 s50 px-2.5 py-1 text-xs text-slate-700 transition hover:border-indigo-300 hover:text-indigo-700"
                        >
                          {b.title} <code className="ml-1 text-[10px] text-slate-400">/{b.slug}</code>
                        </button>
                      ))}
                    </div>
                  </Card>
                )}
                {wikiDetail.citations.length > 0 && (
                  <Card className="p-4">
                    <h4 className="tx f6 up tw c5">溯源引用</h4>
                    <div className="m2 v2">
                      {wikiDetail.citations.map((c) => (
                        <div key={c.id} className="f fw ic jb g2 r2 b b1 s50 p-2.5 tx tc hb2">
                          <div>
                            <span className="f6 c8">《{c.asset_title}》</span>
                            <span className="ml-2 c5">最源头上传人：{c.origin_uploader_name}</span>
                            <span className="ml-2 f0 t1 c4">源头编号 {c.origin_id.slice(0, 8)}</span>
                          </div>
                          <Button
                            variant="ghost"
                            size="xs"
                            className="ci6 hbi hover:text-indigo-700"
                            loading={lineageAssetId === c.asset_id}
                            onClick={() => void openLineage(c.asset_id)}
                          >
                            追寻源头链
                          </Button>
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
                <Card className="v3 p-5">
                  <div className="f ic jb">
                    <Skeleton className="h-5 w-1/3" />
                    <Skeleton className="h-7 w-32" />
                  </div>
                  <Skeleton className="hy w-40" />
                  <Skeleton className="hy wf" />
                  <Skeleton className="hy w-11/12" />
                  <Skeleton className="hy w-4/5" />
                  <Skeleton className="h-24 wf r3" />
                </Card>
                <Card className="v2 p-4">
                  <Skeleton className="hy w-24" />
                  <Skeleton className="h-10 wf" />
                </Card>
              </div>
            ) : !wikiDetail ? (
              <Card className="p-12 tcc tm c4">请从目录选择一篇知识页。</Card>
            ) : (
              <>
                <Card className="ui-fade-in p-5">
                  <div className="f fw ic jb g3">
                    <div>
                      <div className="f fw ic g2">
                        <h3 className="text-lg f7 c9">{wikiDetail.title}</h3>
                        <code className="rd s1 p2 y1 tx c6">/{wikiDetail.slug}</code>
                        {wikiDetail.locked_by_human && (
                          <Badge tone="amber" className="rounded">
                            <Lock className="hy wy" /> 已人工锁定，助手修订需审校
                          </Badge>
                        )}
                      </div>
                      <p className="mt-0.5 tx c5">最近更新：{new Date(wikiDetail.updated_at).toLocaleString()}</p>
                    </div>
                    {wikiDetail.can_edit && (
                      <div className="f ic g2">
                        <Button
                          variant="outline"
                          loading={busy === "wiki-lock"}
                          disabled={editingWiki || (busy !== null && busy !== "wiki-lock")}
                          icon={wikiDetail.locked_by_human ? <Unlock className="h3 w3" /> : <Lock className="h3 w3" />}
                          onClick={() => void handleToggleWikiLock()}
                        >
                          {wikiDetail.locked_by_human ? "解锁 AI 编译" : "锁定防覆盖"}
                        </Button>
                        <Button
                          variant="dark"
                          icon={<Edit3 className="h3 w3" />}
                          disabled={busy !== null}
                          onClick={() => {
                            setWikiDraftMd(wikiDetail.content_md);
                            setWikiLockDraft(wikiDetail.locked_by_human);
                            setWikiSummaryDraft("");
                            setEditingWiki(!editingWiki);
                          }}
                        >
                          {editingWiki ? "取消编辑" : "在线编辑"}
                        </Button>
                      </div>
                    )}
                  </div>
                </Card>
                <WikiReviewPanel
                  key={wikiDetail.id}
                  page={wikiDetail}
                  busy={busy}
                  onDecide={handleWikiCandidateDecision}
                  onRollback={handleWikiRollback}
                  editor={editingWiki && wikiDetail.can_edit ? (
                    <div className="ui-fade-in v3">
                      <Textarea
                        aria-label="编辑知识页正文"
                        rows={14}
                        value={wikiDraftMd}
                        onChange={(e) => setWikiDraftMd(e.target.value)}
                        className="r3 p-4 f0 tx c8"
                      />
                      <div className="f fw ic jb g3">
                        <div className="f fw ic g3">
                          <label className="f ic g5 tx c7">
                            <input
                              type="checkbox"
                              checked={wikiLockDraft}
                              onChange={(e) => setWikiLockDraft(e.target.checked)}
                            />{" "}
                            保存并开启人工锁定
                          </label>
                          <Input
                            value={wikiSummaryDraft}
                            onChange={(e) => setWikiSummaryDraft(e.target.value)}
                            aria-label="修订备注"
                            placeholder="修订备注"
                            className="ui-input-sm w-44"
                          />
                        </div>
                        <Button loading={busy === "wiki-save"} onClick={() => void handleSaveWikiEdit()}>
                          保存新版本
                        </Button>
                      </div>
                    </div>
                  ) : undefined}
                />
              </>
            )}
          </div>
        </div>
      )}
      {tab === "members" && (
        <div className="ui-fade-in gd gc gap-4 lg:grid-cols-3">
          <Card className="p-4 lg:col-span-2">
            <h3 className="f6 c9">抽屉动态授权清单（支持个人 / 部门 / 用户组）</h3>
            <p className="m1 tx c5">
              移除时同步撤销同一对象的分类放行。公开策略和其他对象提供的有效授权仍然有效。
            </p>
            <div className="m4 dv ds1">
              <div className="f ic jb py-2.5 tm">
                <div>
                  <span className="f6 c9">{drawer.owner_name}</span>
                  <Badge tone="blue" className="ml-2">
                    创建者 / Owner
                  </Badge>
                </div>
                <span className="tx c4">永久完全控制</span>
              </div>
              {loading ? (
                <div className="v2 y3">
                  <Skeleton className="h-8 wf" />
                  <Skeleton className="h-8 wf" />
                </div>
              ) : grants.length === 0 ? (
                <div className="py-6 tcc tx c4">暂无其他成员授权，可在右侧邀请成员加入。</div>
              ) : (
                grants.map((g) => (
                  <div key={g.id} className="-mx-2 f ic jb g2 r2 p2 py-2.5 tm tc hover:bg-slate-50/80">
                    <div>
                      <span className="fm c8">{g.subject_label}</span>
                      <Badge tone="gray" className="ml-2">
                        {ROLE_LABELS[g.role] || "受限角色"}
                      </Badge>
                      {g.expires_at && (
                        <span className="ml-2 tx ca6">到期: {new Date(g.expires_at).toLocaleDateString()}</span>
                      )}
                    </div>
                    {canKick && (
                      <Button
                        size="xs"
                        variant="danger-outline"
                        loading={busy === `kick-${g.id}`}
                        icon={<UserMinus className="h3 w3" />}
                        onClick={() => void handleKick(g)}
                      >
                        踢除
                      </Button>
                    )}
                  </div>
                ))
              )}
            </div>
          </Card>
          {canManageMembers && (
            <Card className="p-4">
              <form onSubmit={handleGrantSubmit} className="space-y-3">
                <div className="f ic g5 f6 c9">
                  <UserPlus className="hx wx cb" /> 邀请成员 / 部门 / 群组
                </div>
                <Field label="授权主体类型">
                  <Select
                    value={subjectType}
                    disabled={busy === "grant"}
                    onChange={(e) => {
                      setSubjectType(e.target.value as typeof subjectType);
                      setSubjectId("");
                    }}
                  >
                    <option value="user">指定员工账号</option>
                    <option value="department">整个部门（新人自动获权）</option>
                    <option value="group">自定义标签用户组</option>
                  </Select>
                </Field>
                <Field label="选择对象">
                  <Select
                    value={subjectId}
                    disabled={busy === "grant"}
                    onChange={(e) => setSubjectId(e.target.value)}
                    required
                  >
                    <option value="">-- 请选择 --</option>
                    {subjectOptions.map(([id, label]) => (
                      <option key={id} value={id}>
                        {label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="角色权限">
                  <Select value={grantRole} disabled={busy === "grant"} onChange={(e) => setGrantRole(e.target.value)}>
                    <option value="viewer_preview">仅在线预览（防下载）</option>
                    <option value="viewer_download">可读可下载</option>
                    <option value="editor">协作者（可上传与改版）</option>
                    <option value="maintainer">协管员（可邀请/踢人/批申请）</option>
                  </Select>
                </Field>
                <Field label="有效天数（留空表示长期有效）">
                  <Input
                    type="number"
                    min={1}
                    value={grantDays}
                    disabled={busy === "grant"}
                    onChange={(e) => setGrantDays(e.target.value)}
                    placeholder="例如: 30"
                  />
                </Field>
                <Button type="submit" size="md" loading={busy === "grant"} className="w-full">
                  确认授权加入
                </Button>
              </form>
            </Card>
          )}
          {canManageMembers && (
            <CollectionPermissions token={token} collections={collections} selectedCollectionId={selectedColId}
              currentUser={currentUser} ownerId={drawer.owner_user_id} users={users} departments={departments}
              groups={groups} capabilities={drawer.capabilities} revision={collectionRulesRevision} />
          )}
        </div>
      )}
      {previewAsset && (
        <Modal
          label={`预览 ${previewAsset.title}`}
          onClose={() => setPreviewAsset(null)}
          className="f max-h-[90vh] max-w-4xl flex-col oh r4 bw"
        >
          <div className="f ic jb border-b b2 px-5 y3">
            <div>
              <h4 className="f6 c9">{previewAsset.title}</h4>
              <p className="tx c5">
                v{previewAsset.current_version_num} · {previewAsset.mime_type}
              </p>
            </div>
            <CloseButton onClick={() => setPreviewAsset(null)} label="关闭预览" />
          </div>
          <div className="f1 oa s50 p-5">
            {previewAsset.mime_type.startsWith("image/") ? (
              <div className="space-y-4">
                <div className="relative f min-h-[240px] ic jc">
                  {!previewImgLoaded && (
                    <div className="absolute inset-0 f ic jc">
                      <Spinner className="h-6 w-6 c4" />
                    </div>
                  )}
                  <img
                    src={api.assetPreviewUrl(previewAsset)}
                    alt={previewAsset.title}
                    onLoad={() => setPreviewImgLoaded(true)}
                    className={cn(
                      "mx-auto max-h-[55vh] r2 shadow transition-opacity duration-300",
                      previewImgLoaded ? "opacity-100" : "opacity-0",
                    )}
                  />
                </div>
                {(previewAsset.extracted_metadata_json?.vision_description ||
                  previewAsset.extracted_metadata_json?.ocr_text ||
                  previewAsset.tags_json.length > 0) && (
                  <div className="v2 r3 b b2 bw p-4 tx">
                    <div className="f6 c8">AI 视觉理解与 OCR 提取结果（白盒可见）</div>
                    {previewAsset.extracted_metadata_json?.vision_compression && (
                      <p className="t1 text-emerald-700">
                        <b>识图传输压缩：</b>原图{" "}
                        {previewAsset.extracted_metadata_json.vision_compression.original_dimensions || "-"} (
                        {formatBytes(previewAsset.extracted_metadata_json.vision_compression.original_bytes)}) →
                        送视觉模型副本{" "}
                        {previewAsset.extracted_metadata_json.vision_compression.vision_dimensions || "-"} (
                        {formatBytes(previewAsset.extracted_metadata_json.vision_compression.vision_bytes)})，MinIO
                        原图保持无损。
                      </p>
                    )}
                    {previewAsset.extracted_metadata_json?.vision_description && (
                      <p className="text-slate-700">
                        <b>画面内容：</b>
                        {previewAsset.extracted_metadata_json.vision_description}
                      </p>
                    )}
                    {previewAsset.extracted_metadata_json?.ocr_text && (
                      <div className="whitespace-pre-wrap r2 s50 p-2.5 c8">
                        <b>OCR 提取文字：</b>
                        {previewAsset.extracted_metadata_json.ocr_text}
                      </div>
                    )}
                    {previewAsset.tags_json.length > 0 && (
                      <div className="f fw g5">
                        {previewAsset.tags_json.map((tag) => (
                          <Badge key={tag} tone="purple" className="text-[11px]">
                            #{tag}
                          </Badge>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ) : previewTextLoading ? (
              <div className="f ic jc g2 py-16 tm c4">
                <Spinner className="h-5 w-5" /> 正在加载文本预览…
              </div>
            ) : previewText !== null ? (
              <pre className="ui-fade-in whitespace-pre-wrap r3 b b2 bw p-4 tx c8">{previewText}</pre>
            ) : previewAsset.mime_type === "application/pdf" ? (
              <iframe
                src={api.assetPreviewUrl(previewAsset)}
                className="h-[70vh] wf r2 b b2 bw"
                title={previewAsset.title}
              />
            ) : (
              <div className="py-12 tcc tm c5">
                该格式暂不支持浏览器内嵌渲染，
                {previewAsset.can_download ? "请点击下载原文件查看。" : "当前角色为仅预览权限。"}
              </div>
            )}
          </div>
        </Modal>
      )}
      {(lineageLoading || lineageData) && (
        <Modal
          label="最源头血缘溯源"
          onClose={() => {
            if (!lineageLoading) setLineageData(null);
          }}
          className="max-h-[90vh] max-w-3xl oa r4 bw p-6"
        >
          <div className="f ic jb border-b b1 pb-3">
            <div className="f ic g2">
              <GitBranch className="h-5 w-5 ci6" />
              <h4 className="text-lg f7 c9">最源头血缘溯源 & Git 版本日志</h4>
            </div>
            <CloseButton onClick={() => setLineageData(null)} disabled={lineageLoading} label="关闭溯源" />
          </div>
          {lineageLoading || !lineageData ? (
            <div className="v3 py-6">
              <div className="f ic jc g2 tm c5">
                <Spinner /> 正在追溯最源头血缘与版本日志…
              </div>
              <Skeleton className="h-24 wf r3" />
              <Skeleton className="h-12 wf" />
              <Skeleton className="h-12 wf" />
              <Skeleton className="h-20 wf r2" />
            </div>
          ) : (
            <div className="ui-fade-in">
              <div className="m4 r3 b border-indigo-200 bi50 p-4">
                <div className="tx f6 ci7">不可篡改最源头记录（OriginRecord）</div>
                <div className="m2 gd grid-cols-2 g2 tx c7">
                  <div>原始文件：{lineageData.origin_filename}</div>
                  <div>最源头上传人：{lineageData.origin_uploader_name}</div>
                  <div>最初抽屉：{lineageData.origin_drawer_name}</div>
                  <div>接入通道：{lineageData.origin_channel}</div>
                  <div className="col-span-2 f0 t1 c5">SHA-256: {lineageData.origin_sha256}</div>
                </div>
              </div>
              <h5 className="mt-5 tm f6 c8">跨抽屉流转血缘链</h5>
              <div className="m2 v2">
                {lineageData.ancestry_chain.map((step, i) => (
                  <div key={step.asset_id} className="f ic g3 r2 b b2 p-2.5 tx tc hb3">
                    <span className="f h-6 w-6 ic jc rf s9 f7 cw">{i + 1}</span>
                    <div className="flex-1">
                      <div className="f6 c9">
                        {step.drawer_name} / {step.title}
                      </div>
                      <div className="text-slate-500">
                        操作人：{step.actor_name} · 类型：{step.derivation_type} · 当前 v{step.version_num}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              {(lineageData.downstream_nodes?.length || 0) > 0 && (
                <>
                  <h5 className="mt-5 tm f6 c8">向下流转与接力状态（同源下游分支）</h5>
                  <div className="m2 v2">
                    {(lineageData.downstream_nodes || []).map((node) => (
                      <div key={node.asset_id} className="f ic g3 r2 b b2 p-2.5 tx">
                        <div className="flex-1">
                          <div className="f6 c9">
                            {node.drawer_name} / {node.title} {!node.can_view && <Badge tone="amber">受隐私保护</Badge>}
                          </div>
                          <div className="text-slate-500">
                            操作人：{node.actor_name} · 类型：{node.derivation_type} · v{node.version_num}
                            {node.publish_status ? ` · ${node.publish_status}` : ""}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
              {(lineageData.relays?.length || 0) > 0 && (
                <>
                  <h5 className="mt-5 tm f6 c8">接力推荐记录</h5>
                  <div className="m2 v2">
                    {(lineageData.relays || []).map((relay) => (
                      <div key={relay.id} className="f ic g3 r2 b b2 p-2.5 tx">
                        <span className="f h-6 w-6 ic jc rf s9 f7 cw">#</span>
                        <div className="flex-1">
                          <div className="f6 c9">
                            #{relay.short_code} · {relay.source_asset_title}{" "}
                            <Badge
                              tone={
                                relay.status === "adopted" || relay.status === "forwarded"
                                  ? "green"
                                  : relay.status === "retracted"
                                    ? "gray"
                                    : "amber"
                              }
                            >
                              {RELAY_STATUS_TEXT[relay.status] || relay.status}
                            </Badge>
                          </div>
                          <div className="text-slate-500">
                            {relay.sender_name} → {relay.recipient_name} · 风险 {relay.risk_level} ·{" "}
                            {new Date(relay.created_at).toLocaleString()}
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </>
              )}
              <h5 className="mt-5 tm f6 c8">版本与改动记录</h5>
              <div className="m2 v2">
                {lineageData.versions.map((v, index) => (
                  <div key={v.id} className="r2 b b2 p-3 tx">
                    <div className="f jb f6 c9">
                      <span>
                        v{v.version_num} — {v.commit_message}
                      </span>
                      <span className="text-slate-500">
                        {v.editor_name} · {new Date(v.created_at).toLocaleString()}
                      </span>
                    </div>
                    <div className="f ic jb m1">
                      <p className="c6">{v.via_agent_id ? "助手代改 · " : ""}{v.diff_summary}</p>
                      {index === 0 ? <span className="c5">当前版本</span> : lineageData.can_rollback && (
                        <Button size="xs" variant="outline" disabled={!!busy}
                          loading={busy === `restore-${v.version_num}`}
                          onClick={() => void rollbackAsset(lineageData.asset_id, v.version_num)}>
                          恢复为新版本
                        </Button>
                      )}
                    </div>
                    {v.diff_patch && <pre className={cn("m2 max-h-40 p-2.5", CODE_BLOCK_CLS)}>{v.diff_patch}</pre>}
                  </div>
                ))}
              </div>
            </div>
          )}
        </Modal>
      )}
      {moveTargets.length > 0 && (
        <Modal
          label="移动文件到其他抽屉"
          onClose={() => {
            if (busy !== "move-assets") setMoveTargets([]);
          }}
          className={MODAL_CLS}
        >
          <div className="f ic jb">
            <h4 className="f7 c9">移动到其他抽屉</h4>
            <CloseButton
              onClick={() => setMoveTargets([])}
              disabled={busy === "move-assets"}
              label="关闭移动窗口"
            />
          </div>
          <p className="m1 tx lr c5">
            将移动 {moveTargets.length} 个文件并保留原始血缘。原分享授权会失效。目标抽屉设有内容审批时，文件会进入待审状态。
          </p>
          <div className="m3 max-h-24 oa v1 tx c6">
            {moveTargets.map((asset) => <div key={asset.id} className="tr">{asset.title}</div>)}
          </div>
          <div className="v3">
            <Field label="目标抽屉">
              <Select
                value={moveDrawerId}
                disabled={busy === "move-assets" || moveColsLoading}
                onChange={(event) => void loadMoveCols(event.target.value)}
              >
                <option value="">选择有写入权限的目标抽屉</option>
                {searchableDrawers.map((item) => (
                  <option key={item.id} value={item.id}>{item.name}（{item.drawer_type}）</option>
                ))}
              </Select>
            </Field>
            {allAccessibleDrawers.find((item) => item.id === moveDrawerId)?.publish_policy === "pre_audit" && (
              <div className="r2 b border-amber-200 bg-amber-50 p-3 tx text-amber-800">
                目标抽屉需要审批。移动后文件进入待审队列，审批期间不能撤销，也不会参与知识库检索。
              </div>
            )}
            <Field label="目标子分类">
              <Select
                value={moveColId}
                disabled={!moveDrawerId || moveColsLoading || busy === "move-assets"}
                onChange={(event) => setMoveColId(event.target.value)}
              >
                {moveColsLoading ? (
                  <option value="">正在加载分类…</option>
                ) : (
                  <>
                    <option value="">未分类</option>
                    {moveCols.map((collection) => (
                      <option key={collection.id} value={collection.id}>{collection.name}</option>
                    ))}
                  </>
                )}
              </Select>
            </Field>
            <Button
              variant="primary"
              size="md"
              className="w-full"
              loading={busy === "move-assets"}
              disabled={!moveDrawerId || moveColsLoading || moveTargets.length === 0}
              icon={<FolderPlus className="hx wx" />}
              onClick={() => void handleMoveSubmit()}
            >
              确认移动
            </Button>
          </div>
        </Modal>
      )}
      {promoteTarget && (
        <Modal
          label="投递分支快照"
          onClose={() => {
            if (busy !== "promote") setPromoteTarget(null);
          }}
          className={MODAL_CLS}
        >
          <div className="f ic jb">
            <h4 className="f7 c9">投递分支快照到公共/其他抽屉</h4>
            <CloseButton onClick={() => setPromoteTarget(null)} disabled={busy === "promote"} label="关闭投递" />
          </div>
          <p className="m1 tx lr c5">
            文件《{promoteTarget.title}》将作为独立分支快照流转，保留原始源头血缘，之后在原抽屉改草稿不会误覆盖公共版。
          </p>
          <div className="m4 v3">
            <Field label="目标抽屉">
              <Select
                value={promoteDrawerId}
                disabled={busy === "promote"}
                onChange={(e) => void loadPromoteCols(e.target.value)}
              >
                <option value="">-- 选择有上传权限的目标抽屉 --</option>
                {searchableDrawers.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.drawer_type})
                  </option>
                ))}
              </Select>
            </Field>
            {promoteCheck && promoteCheck.status !== "clear" && (
              <div
                className={cn(
                  "rounded-xl border p-3 text-xs leading-relaxed",
                  promoteCheck.status === "origin_upgradeable"
                    ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                    : "border-amber-200 bg-amber-50 text-amber-800",
                )}
              >
                {promoteCheck.status === "identical_exists" && (
                  <div>
                    <b>防重复提醒：</b>目标抽屉已存在完全相同的《{promoteCheck.existing_title}》v
                    {promoteCheck.existing_version_num}（位于【{promoteCheck.existing_collection_name || "未分类"}】）。
                    {promoteColId && promoteColId !== promoteCheck.existing_collection_id
                      ? "当前修改了目标分类，点击下方按钮将仅移动现有文件分类，不新建重复卡片。"
                      : "请勿重复投递；如需调整归类，可在下方选择不同子分类。"}
                  </div>
                )}
                {promoteCheck.status === "origin_upgradeable" && (
                  <div>
                    <b>同源升版提示：</b>检测到目标抽屉已存在同源旧版 v{promoteCheck.existing_version_num}
                    。本次投递将自动合并升版为 v{(promoteCheck.existing_version_num || 1) + 1} 并保留 Git Diff！
                  </div>
                )}
                {promoteCheck.status === "title_conflict" && (
                  <div className="space-y-1.5">
                    <div>
                      <b>同名不同源冲突：</b>目标抽屉已有同名《{promoteCheck.existing_title}》v
                      {promoteCheck.existing_version_num}，请选择处理策略：
                    </div>
                    <div className="flex gap-3">
                      <label className="flex cursor-pointer items-center gap-1">
                        <input
                          type="radio"
                          name="pstrat"
                          checked={promoteStrategy === "merge_version"}
                          onChange={() => setPromoteStrategy("merge_version")}
                        />{" "}
                        合并为现有文件新版
                      </label>
                      <label className="flex cursor-pointer items-center gap-1">
                        <input
                          type="radio"
                          name="pstrat"
                          checked={promoteStrategy === "keep_both"}
                          onChange={() => setPromoteStrategy("keep_both")}
                        />{" "}
                        另存独立副本（加来源后缀）
                      </label>
                    </div>
                  </div>
                )}
              </div>
            )}
            <Field label="目标子分类">
              <Select
                value={promoteColId}
                disabled={promoteColsLoading || busy === "promote"}
                onChange={(e) => setPromoteColId(e.target.value)}
              >
                {promoteColsLoading ? (
                  <option value="">正在加载分类…</option>
                ) : (
                  promoteCols.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))
                )}
              </Select>
            </Field>
            <Field label="提交说明（Commit Message）">
              <Input value={promoteMsg} disabled={busy === "promote"} onChange={(e) => setPromoteMsg(e.target.value)} />
            </Field>
            <Button
              variant="primary"
              size="md"
              className="w-full"
              loading={busy === "promote"}
              disabled={
                !promoteDrawerId ||
                promoteColsLoading ||
                (promoteCheck?.status === "identical_exists" &&
                  (!promoteColId || promoteColId === promoteCheck.existing_collection_id))
              }
              icon={<Archive className="hx wx" />}
              onClick={() => void handlePromoteSubmit()}
            >
              {busy === "promote"
                ? "正在处理投递…"
                : promoteCheck?.status === "identical_exists"
                  ? promoteColId && promoteColId !== promoteCheck.existing_collection_id
                    ? "仅将目标现有文件移至此分类"
                    : "目标已存在相同文件（防重复）"
                  : promoteCheck?.status === "origin_upgradeable"
                    ? "确认同源合并升版"
                    : "确认投递"}
            </Button>
          </div>
        </Modal>
      )}
      {relayTarget && (
        <Modal
          label="接力推荐"
          onClose={() => {
            if (busy !== "relay") setRelayTarget(null);
          }}
          className="max-h-[90vh] max-w-lg overflow-y-auto rounded-2xl bg-white p-6"
        >
          <div className="flex items-center justify-between">
            <h4 className="text-base font-bold text-slate-900">接力推荐《{relayTarget.title}》</h4>
            <CloseButton onClick={() => setRelayTarget(null)} disabled={busy === "relay"} label="关闭接力推荐" />
          </div>
          <p className="mt-1 text-xs text-slate-500">
            发送后生成唯一短码与限时分享，接收人可采纳、反馈修改意见或一键转发到本部门抽屉；转发始终保留最源头 Origin
            血缘。
          </p>
          {drawer.drawer_type === "personal" && (
            <div className="mt-2 rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">
              <b>高风险提醒：</b>
              当前是个人私有抽屉。推荐给他人会创建限时访问分享，请确认文件不含敏感信息；撤回后分享立即失效。
              <label className="mt-1.5 flex items-center gap-1.5 font-semibold">
                <input
                  type="checkbox"
                  checked={relayRiskConfirm}
                  onChange={(e) => setRelayRiskConfirm(e.target.checked)}
                />{" "}
                我已确认风险并授权本次接力
              </label>
            </div>
          )}
          <div className="mt-3 space-y-3">
            <Field label={`选择接收人（${relayUserIds.length} 人已选）`}>
              <div className="max-h-36 space-y-1 overflow-y-auto rounded-xl border border-slate-200 p-2">
                {users.filter((u) => u.id !== currentUser.id && u.status !== "disabled").length === 0 ? (
                  <p className="text-xs text-slate-500">暂无可选同事</p>
                ) : (
                  users
                    .filter((u) => u.id !== currentUser.id && u.status !== "disabled")
                    .map((u) => (
                      <label
                        key={u.id}
                        className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 text-xs text-slate-700 hover:bg-slate-50"
                      >
                        <input
                          type="checkbox"
                          checked={relayUserIds.includes(u.id)}
                          onChange={(e) =>
                            setRelayUserIds((prev) =>
                              e.target.checked ? Array.from(new Set([...prev, u.id])) : prev.filter((x) => x !== u.id),
                            )
                          }
                        />
                        <span className="truncate">
                          {u.display_name} (@{u.username})
                        </span>
                      </label>
                    ))
                )}
              </div>
            </Field>
            <div className="grid gap-2 sm:grid-cols-2">
              <Field label="接力方式">
                <Select
                  className="ui-input-sm"
                  value={relayMode}
                  onChange={(e) => setRelayMode(e.target.value as "temp_share" | "dept_handoff" | "public_promote")}
                  disabled={busy === "relay"}
                >
                  <option value="temp_share">{RELAY_MODE_LABEL.temp_share}</option>
                  <option value="dept_handoff">{RELAY_MODE_LABEL.dept_handoff}</option>
                  <option value="public_promote">{RELAY_MODE_LABEL.public_promote}</option>
                </Select>
              </Field>
              <Field label="限时有效天数（1–90）">
                <Input
                  className="ui-input-sm"
                  type="number"
                  min={1}
                  max={90}
                  value={relayExpires}
                  onChange={(e) => setRelayExpires(e.target.value)}
                  disabled={busy === "relay"}
                />
              </Field>
            </div>
            <Field label="推荐语（可选，最多 500 字）">
              <Textarea
                className="ui-input-sm min-h-[64px] w-full"
                maxLength={500}
                value={relayNoteText}
                onChange={(e) => setRelayNoteText(e.target.value)}
                placeholder="说明为什么推荐给对方，例如：请查收最新报价，重点看付款条款。"
                disabled={busy === "relay"}
              />
            </Field>
            <Button
              className="w-full"
              size="md"
              loading={busy === "relay"}
              icon={<Send className="h-4 w-4" />}
              disabled={relayUserIds.length === 0 || (drawer.drawer_type === "personal" && !relayRiskConfirm)}
              onClick={() => handleRelaySubmit()}
            >
              确认发出接力推荐
            </Button>
          </div>
        </Modal>
      )}
      {confirmDissolve && (
        <Modal
          label="确认解散协同抽屉"
          onClose={() => {
            if (busy !== "dissolve") setConfirmDissolve(false);
          }}
          className="max-w-sm r4 bw p-6"
        >
          <div className="f is g3">
            <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div>
              <h4 className="f7 c9">解散协同抽屉？</h4>
              <p className="m1 tx lr c5">
                确定解散【{drawer.name}】并将划拨空间退回您的个人主池吗？解散后成员将立即失去访问权限，此操作不可撤销。
              </p>
            </div>
          </div>
          <div className="mt-5 f justify-end g2">
            <Button variant="outline" disabled={busy === "dissolve"} onClick={() => setConfirmDissolve(false)}>
              再想想
            </Button>
            <Button variant="danger" loading={busy === "dissolve"} onClick={() => void handleDissolveConfirm()}>
              确认解散并回收
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
