"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ListTodo, MessageSquare } from "lucide-react";
import { PageHeader, Skeleton, btnClass } from "@/components/ui";
import { RunProgressCard } from "@/components/run-progress/RunProgressCard";
import { useRunEventStream } from "@/components/run-progress/useRunEventStream";
import { SpaceChatPanel } from "@/components/space-chat/SpaceChatPanel";
import { UnifiedComposer } from "@/components/composer/UnifiedComposer";
import type { ComposerSendPayload } from "@/components/composer/composerLogic";
import type { ReportOpenPayload } from "@/components/space-chat/SpaceChatMessageItem";
import { buildHarnessPrompt, detectRunMode } from "@/components/space-chat/spaceChatLogic";
import { PreviewWorkbench } from "@/components/preview/PreviewWorkbench";
import {
  closePreviewTab, detectPreviewKind, isTextPreviewKind, openPreviewTab,
  safeDownloadFileName, triggerBlobDownload, updatePreviewTab, type PreviewTab,
} from "@/components/preview/previewLogic";
import { api, getStoredToken } from "@/lib/api";
import { createCollabTasksApi } from "@/lib/collab-tasks-api";
import {
  assetContentPath, fetchReportHtml, resumeActionGate, saveReportToSpace, sendChatMessage, startHarnessRun,
  type ChatMessageCreateBody, type SpaceChatMessage,
} from "@/lib/space-chat-api";

export interface SpaceChatWorkspaceProps {
  drawerId: string;
  initialRunId?: string | null;
  initialGoalId?: string | null;
  embedded?: boolean;
  tokenProp?: string | null;
  drawerNameProp?: string;
  drawerTypeProp?: string;
  currentUserIdProp?: string;
  skills?: Array<{ id: string; name: string; hint?: string }>;
  onOpenTaskGraph?: () => void;
}

interface AssetMeta { id: string; title: string; mimeType?: string; originId?: string | null; }

function parseDispositionName(header: string | null): string | null {
  if (!header) return null;
  const utf8 = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8) {
    try { return decodeURIComponent(utf8[1].trim()); } catch { return utf8[1].trim(); }
  }
  return header.match(/filename="?([^";]+)"?/i)?.[1]?.trim() ?? null;
}

/** 协作空间轻群聊工作区（独立深链 / 内嵌双模式）：接真实 ACL 成员、已发布技能库、@文件引用、只读进度汇报与右侧多标签预览。 */
export function SpaceChatWorkspace({
  drawerId, initialRunId = null, initialGoalId = null, embedded = false,
  tokenProp = null, drawerNameProp, drawerTypeProp, currentUserIdProp, skills, onOpenTaskGraph,
}: SpaceChatWorkspaceProps) {
  const [ready, setReady] = useState(Boolean(embedded && tokenProp));
  const [token, setToken] = useState<string | null>(tokenProp);
  const [drawerName, setDrawerName] = useState(drawerNameProp || "协作空间");
  const [drawerType, setDrawerType] = useState<string>(drawerTypeProp || "collab");
  const [drawerMetaLoaded, setDrawerMetaLoaded] = useState(Boolean(drawerTypeProp));
  const [currentUserId, setCurrentUserId] = useState<string | undefined>(currentUserIdProp);
  const [displayNameById, setDisplayNameById] = useState<Record<string, string>>({});
  const [loadedSkills, setLoadedSkills] = useState<Array<{ id: string; name: string; hint?: string }>>([]);
  const [spaceAssets, setSpaceAssets] = useState<AssetMeta[]>([]);
  const [activeGoalId, setActiveGoalId] = useState<string | null>(initialGoalId);
  const [activeRunId, setActiveRunId] = useState<string | null>(initialRunId);
  const [assistantNotice, setAssistantNotice] = useState<string | null>(null);
  const [actionGateBusyId, setActionGateBusyId] = useState<string | null>(null);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const [previewTabs, setPreviewTabs] = useState<PreviewTab[]>([]);
  const [activePreviewId, setActivePreviewId] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewMaximized, setPreviewMaximized] = useState(false);
  const lastRunStatusRef = useRef("");
  const blobUrlsRef = useRef<Record<string, string>>({});
  const spaceAssetsRef = useRef<AssetMeta[]>([]);

  useEffect(() => { spaceAssetsRef.current = spaceAssets; }, [spaceAssets]);

  const revokeTabBlob = useCallback((tabId: string) => {
    const existing = blobUrlsRef.current[tabId];
    if (existing) { URL.revokeObjectURL(existing); delete blobUrlsRef.current[tabId]; }
  }, []);
  const clearAllBlobs = useCallback(() => {
    for (const url of Object.values(blobUrlsRef.current)) URL.revokeObjectURL(url);
    blobUrlsRef.current = {};
  }, []);
  useEffect(() => () => clearAllBlobs(), [clearAllBlobs]);
  useEffect(() => {
    clearAllBlobs();
    setPreviewTabs([]); setActivePreviewId(null); setPreviewOpen(false); setPreviewMaximized(false);
  }, [drawerId, clearAllBlobs]);

  useEffect(() => {
    if (tokenProp) { setToken(tokenProp); setReady(true); return; }
    const saved = getStoredToken();
    setToken(saved); setReady(true);
  }, [tokenProp]);

  useEffect(() => {
    if (drawerNameProp) setDrawerName(drawerNameProp);
    if (drawerTypeProp) { setDrawerType(drawerTypeProp); setDrawerMetaLoaded(true); }
    if (currentUserIdProp) setCurrentUserId(currentUserIdProp);
    if (initialGoalId) setActiveGoalId(initialGoalId);
  }, [drawerNameProp, drawerTypeProp, currentUserIdProp, initialGoalId]);

  useEffect(() => {
    if (!ready || !token) return;
    let cancelled = false;
    const collabApi = createCollabTasksApi({ token, drawerId });
    void (async () => {
      if (!drawerTypeProp || !drawerNameProp) {
        try {
          const res = await api.listDrawers(token);
          const found = [...res.accessible, ...res.discoverable].find((d) => d.id === drawerId);
          if (!cancelled && found) { setDrawerName(found.name); setDrawerType(found.drawer_type); }
        } catch { /* 权限错误交由 SpaceChatPanel 展示 403 */ }
        finally { if (!cancelled) setDrawerMetaLoaded(true); }
      }
      if (!currentUserIdProp) {
        try {
          const meResp = await fetch("/api/v1/auth/me", { headers: { Authorization: `Bearer ${token}` } });
          if (meResp.ok) {
            const me = (await meResp.json()) as { id?: string };
            if (!cancelled && me?.id) setCurrentUserId(me.id);
          }
        } catch { /* 可选 */ }
      }
      // 严格按当前空间 ACL 拉取成员，绝不把租户全员列表塞进 @成员 候选。
      try {
        const members = await collabApi.listMembers();
        if (!cancelled) {
          const map: Record<string, string> = {};
          for (const m of members) map[m.id] = m.display_name || m.username || m.id.slice(0, 8);
          setDisplayNameById(map);
        }
      } catch { if (!cancelled) setDisplayNameById({}); }
      if (!skills) {
        try {
          const resp = await fetch("/api/v1/skill-library/packages?status=published", { headers: { Authorization: `Bearer ${token}` } });
          if (resp.ok) {
            const rows = (await resp.json()) as Array<{ id?: string; name?: string; summary?: string }>;
            if (!cancelled && Array.isArray(rows)) {
              setLoadedSkills(rows.filter((r) => r.id && r.name).map((r) => ({ id: String(r.id), name: String(r.name), hint: r.summary || undefined })));
            }
          }
        } catch { /* 无权限查看技能库时仅保留内置命令 */ }
      }
      try {
        const assets = await api.listAssets(token, drawerId);
        if (!cancelled) setSpaceAssets(assets.map((a) => ({ id: a.id, title: a.title, mimeType: a.mime_type, originId: a.origin_id ?? null })));
      } catch { /* 可引用文件可选 */ }
      if (!initialGoalId && (!drawerTypeProp || drawerTypeProp === "collab")) {
        try {
          const goals = await collabApi.listGoals();
          if (!cancelled) setActiveGoalId((goals.find((g) => g.status === "active") ?? goals[0])?.id ?? null);
        } catch { /* 无目标或无权限时保持 null */ }
      }
    })();
    return () => { cancelled = true; };
  }, [ready, token, drawerId, drawerTypeProp, drawerNameProp, currentUserIdProp, initialGoalId, skills]);

  const stream = useRunEventStream({ runId: activeRunId, token: token || undefined, enabled: Boolean(activeRunId && token) });
  useEffect(() => {
    const sig = `${stream.state.status}:${stream.state.pendingApproval ? "wait" : ""}`;
    if (sig === lastRunStatusRef.current) return;
    lastRunStatusRef.current = sig;
    if (stream.state.status === "done" || stream.state.status === "failed" || stream.state.pendingApproval) setRefreshNonce((v) => v + 1);
  }, [stream.state.status, stream.state.pendingApproval]);

  const loadReportTabContent = useCallback(async (tabId: string, assetId: string) => {
    if (!token) { setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: "尚未登录，无法加载报告内容。" })); return; }
    setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: true, error: null }));
    try {
      const html = await fetchReportHtml(token, assetId);
      setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: null, content: html, mimeType: "text/html;charset=utf-8" }));
    } catch (err) {
      setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: (err as Error)?.message || "报告加载失败，请稍后重试。" }));
    }
  }, [token]);

  const handleOpenReportTab = useCallback((report: ReportOpenPayload) => {
    const tabId = `report:${report.assetId}`;
    const cached = (report.html || "").trim();
    setPreviewTabs((p) => openPreviewTab(p, {
      id: tabId, title: report.title || "单页 HTML 报告", kind: "html", sourceType: "report",
      assetId: report.assetId, originId: report.originId ?? null, mimeType: "text/html;charset=utf-8",
      content: cached || null, loading: !cached, error: null, evidenceSummary: report.evidenceSummary ?? null,
    }));
    setActivePreviewId(tabId); setPreviewOpen(true);
    if (!cached) void loadReportTabContent(tabId, report.assetId);
  }, [loadReportTabContent]);

  const loadAssetTabContent = useCallback(async (tabId: string, assetId: string, initialMeta?: AssetMeta) => {
    if (!token) { setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: "尚未登录，无法加载文件预览。" })); return; }
    setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: true, error: null }));
    try {
      const resp = await fetch(assetContentPath(assetId), { method: "GET", headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
      if (!resp.ok) {
        let detail = `加载失败 (${resp.status})`;
        try {
          const body = (await resp.json()) as { detail?: unknown };
          if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
        } catch { /* ignore */ }
        throw new Error(detail);
      }
      const mimeType = resp.headers.get("Content-Type") || initialMeta?.mimeType || "";
      const resolvedTitle = parseDispositionName(resp.headers.get("Content-Disposition")) || initialMeta?.title || "文件预览";
      const kind = detectPreviewKind(resolvedTitle, mimeType);
      revokeTabBlob(tabId);
      if (isTextPreviewKind(kind)) {
        const text = await resp.text();
        setPreviewTabs((p) => updatePreviewTab(p, tabId, { title: resolvedTitle, kind, mimeType, content: text, blobUrl: null, loading: false, error: null }));
      } else {
        // shortcut: MP4/PDF 整文件拉取为 Blob URL 以免 Bearer 入 URL；超 200MB 视频需后端 Range 分片。
        const url = URL.createObjectURL(await resp.blob());
        blobUrlsRef.current[tabId] = url;
        setPreviewTabs((p) => updatePreviewTab(p, tabId, { title: resolvedTitle, kind, mimeType, content: null, blobUrl: url, loading: false, error: null }));
      }
    } catch (err) {
      setPreviewTabs((p) => updatePreviewTab(p, tabId, { loading: false, error: (err as Error)?.message || "文件加载失败，请稍后重试。" }));
    }
  }, [token, revokeTabBlob]);

  const handleOpenAsset = useCallback((assetId: string) => {
    const meta = spaceAssetsRef.current.find((a) => a.id === assetId);
    const tabId = `asset:${assetId}`;
    const title = meta?.title || "空间文件";
    setPreviewTabs((p) => openPreviewTab(p, {
      id: tabId, title, kind: detectPreviewKind(title, meta?.mimeType), sourceType: "asset",
      assetId, originId: meta?.originId ?? null, mimeType: meta?.mimeType, loading: true, error: null,
    }));
    setActivePreviewId(tabId); setPreviewOpen(true);
    void loadAssetTabContent(tabId, assetId, meta);
  }, [loadAssetTabContent]);

  const handleClosePreviewTab = useCallback((tabId: string) => {
    revokeTabBlob(tabId);
    setPreviewTabs((prev) => {
      const result = closePreviewTab(prev, activePreviewId, tabId);
      setActivePreviewId(result.activeId);
      if (result.tabs.length === 0) { setPreviewOpen(false); setPreviewMaximized(false); }
      return result.tabs;
    });
  }, [activePreviewId, revokeTabBlob]);

  const handleRetryTab = useCallback((tab: PreviewTab) => {
    if (!tab.assetId) return;
    if (tab.sourceType === "report") void loadReportTabContent(tab.id, tab.assetId);
    else void loadAssetTabContent(tab.id, tab.assetId, spaceAssetsRef.current.find((a) => a.id === tab.assetId));
  }, [loadReportTabContent, loadAssetTabContent]);

  const handleSaveReportFromTab = useCallback(async (tab: PreviewTab) => {
    if (!token || !tab.content || tab.saving || tab.saved) return;
    setPreviewTabs((p) => updatePreviewTab(p, tab.id, { saving: true, error: null }));
    try {
      await saveReportToSpace(token, drawerId, { html: tab.content, title: tab.title });
      setPreviewTabs((p) => updatePreviewTab(p, tab.id, { saving: false, saved: true }));
    } catch (err) {
      setPreviewTabs((p) => updatePreviewTab(p, tab.id, { saving: false, error: (err as Error)?.message || "回存空间失败，请稍后重试。" }));
    }
  }, [token, drawerId]);

  const handleDownloadTab = useCallback(async (tab: PreviewTab) => {
    const fileName = safeDownloadFileName(tab.title, tab.kind);
    if (isTextPreviewKind(tab.kind) && tab.content) {
      triggerBlobDownload(fileName, new Blob([tab.content], { type: tab.mimeType || "text/plain;charset=utf-8" }));
      return;
    }
    if (tab.blobUrl) {
      const link = document.createElement("a");
      link.href = tab.blobUrl; link.download = fileName; link.rel = "noopener";
      document.body.appendChild(link); link.click(); document.body.removeChild(link);
      return;
    }
    if (!token || !tab.assetId) return;
    const resp = await fetch(`${assetContentPath(tab.assetId)}?download=true`, { method: "GET", headers: { Authorization: `Bearer ${token}` } });
    if (!resp.ok) throw new Error(`下载失败 (${resp.status})`);
    triggerBlobDownload(fileName, await resp.blob());
  }, [token]);

  const handlePanelSend = useCallback(async (body: ChatMessageCreateBody): Promise<SpaceChatMessage | null> => {
    if (!token) throw new Error("尚未登录，消息没有发出");
    setAssistantNotice(null);
    const invokeAssistant = Boolean(body.mentions_assistant) || body.msg_type === "ai_command";
    const created = await sendChatMessage(token, drawerId, {
      ...body, msg_type: invokeAssistant && body.msg_type === "text" ? "ai_command" : body.msg_type,
      mentions_assistant: Boolean(body.mentions_assistant),
    });
    if (invokeAssistant) {
      let goalId = activeGoalId;
      if (!goalId) {
        try {
          const goals = await createCollabTasksApi({ token, drawerId }).listGoals();
          goalId = (goals.find((g) => g.status === "active") ?? goals[0])?.id ?? null;
          if (goalId) setActiveGoalId(goalId);
        } catch { goalId = null; }
      }
      if (!goalId) {
        setAssistantNotice("消息已发到群聊。当前空间还没有协作目标，先在「协作任务」里立一个目标，@助手 就能帮你拆解任务或汇报进度。");
      } else {
        try {
          const run = await startHarnessRun(token, {
            drawer_id: drawerId, goal_id: goalId, room_id: created?.room_id ?? null,
            mode: detectRunMode(body.payload_json),
            prompt: buildHarnessPrompt(body.content_text, body.payload_json),
          });
          lastRunStatusRef.current = "";
          setActiveRunId(run.id);
        } catch (err) {
          setAssistantNotice(`消息已发到群聊，但唤起 AI 助手失败：${(err as Error).message || "请稍后重试"}`);
        }
      }
    }
    return created;
  }, [token, drawerId, activeGoalId]);

  const handleUnifiedSend = useCallback(async (payload: ComposerSendPayload) => {
    const invokes = Boolean(payload.invokes_assistant || payload.mentions_assistant);
    const created = await handlePanelSend({
      content_text: payload.content_text,
      msg_type: invokes ? "ai_command" : "text",
      mentions_assistant: invokes,
      payload_json: {
        mentions: payload.mentions || [],
        commands: payload.commands || [],
        skill_ids: payload.skill_ids || [],
        permission_tier: payload.permission_tier,
        runtime_env: payload.runtime_env,
        model_id: payload.model_id,
      },
    });
    if (created) setRefreshNonce((v) => v + 1);
  }, [handlePanelSend]);

  const handleAttachScreenshot = useCallback(async (file: File) => {
    if (!token) return;
    try {
      const uploaded = await api.uploadAsset(token, drawerId, file, null, "协作群聊截图");
      setSpaceAssets((prev) => [{ id: uploaded.id, title: uploaded.title, mimeType: uploaded.mime_type, originId: uploaded.origin_id }, ...prev]);
      setAssistantNotice(`截图《${uploaded.title}》已上传至本空间，可在消息中 @引用。`);
    } catch (err) {
      setAssistantNotice(`截图上传失败：${(err as Error).message || "请重试"}`);
    }
  }, [token, drawerId]);

  const handleOpenTaskGraph = useCallback(() => {
    if (onOpenTaskGraph) { onOpenTaskGraph(); return; }
    window.location.href = `/spaces/${encodeURIComponent(drawerId)}/tasks`;
  }, [onOpenTaskGraph, drawerId]);

  const handleActionGateDecide = useCallback(async (gateId: string, action: "approve" | "reject", targetRunId?: string | null) => {
    const runIdToResume = targetRunId || activeRunId;
    if (!token || !runIdToResume || actionGateBusyId) return;
    setActionGateBusyId(gateId);
    try {
      await resumeActionGate(token, runIdToResume, { gate_id: gateId, action });
      setAssistantNotice(action === "approve" ? "已同意执行高危外部动作，正在处理…" : "已拒绝，未执行外部写动作。");
      setActiveRunId(runIdToResume);
      setRefreshNonce((v) => v + 1);
    } catch (err) {
      setAssistantNotice((err as Error)?.message || "提交高危动作确认失败");
    } finally {
      setActionGateBusyId(null);
    }
  }, [token, activeRunId, actionGateBusyId]);

  const runActive = stream.state.status === "running" || stream.state.status === "waiting";
  const adaptivePollMs = runActive ? 3000 : 8000;

  const showSkeleton = !ready || (Boolean(token) && !drawerMetaLoaded);
  const showingPreview = previewOpen && previewTabs.length > 0;
  const effectiveSkills = skills ?? (loadedSkills.length > 0 ? loadedSkills : undefined);

  const body = showSkeleton ? (
    <div className="space-y-4" aria-busy="true" aria-label="正在加载轻群聊">
      <Skeleton className="h-8 w-48" /><Skeleton className="h-96 rounded-[18px]" />
    </div>
  ) : !token ? (
    <div className="ui-card mx-auto mt-16 max-w-md space-y-4 p-6 text-center">
      <MessageSquare className="mx-auto h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.75} aria-hidden="true" />
      <p className="text-sm text-[var(--ink-primary)]">请先登录工作台，再进入协作空间轻群聊。</p>
      <a href="/" className={btnClass("primary", "sm")}>返回工作台登录</a>
    </div>
  ) : (
    <div className="space-y-3">
      {!embedded && (
        <PageHeader icon={MessageSquare} title="空间轻群聊" description="绑定当前协作空间，支持文字、文件引用、回复、@助手、确认卡与右侧多标签预览。">
          <div className="flex flex-wrap items-center gap-2">
            <a href="/" className="ui-pill h-9 text-xs" aria-label="返回工作台"><ArrowLeft className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />工作台</a>
            <a href={`/spaces/${encodeURIComponent(drawerId)}/tasks`} className="ui-pill h-9 text-xs" aria-label="打开协作任务"><ListTodo className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />协作任务</a>
          </div>
        </PageHeader>
      )}
      {assistantNotice && <p role="status" className="rounded-xl border border-[var(--line)] bg-[var(--fill-subtle)] px-3.5 py-2 text-xs text-[var(--ink-secondary)]">{assistantNotice}</p>}
      {activeRunId && (
        <div className="space-y-2">
          {stream.error && <p className="rounded-lg border border-[var(--line)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--danger)]" role="alert">{stream.error}</p>}
          <RunProgressCard
            state={stream.state}
            title="AI 执行进度"
            actionGateBusy={Boolean(actionGateBusyId)}
            onActionGateDecide={(gateId, act) => handleActionGateDecide(gateId, act, activeRunId)}
          />
        </div>
      )}
      <div className={showingPreview ? "flex min-h-[560px] flex-col gap-3 lg:h-[calc(100vh-148px)] lg:flex-row lg:items-stretch" : "min-h-0"}>
        <SpaceChatPanel
          token={token || undefined} drawerId={drawerId} drawerName={drawerName} hideDrawerName={embedded} drawerType={drawerType}
          currentUserId={currentUserId} displayNameById={displayNameById} spaceAssets={spaceAssets} skills={effectiveSkills}
          pollIntervalMs={adaptivePollMs} refreshNonce={refreshNonce} previewTabCount={previewTabs.length} previewOpen={showingPreview}
          actionGateBusyId={actionGateBusyId} onActionGateDecide={handleActionGateDecide}
          onTogglePreview={() => setPreviewOpen((open) => !open)} onSend={handlePanelSend} onOpenAsset={handleOpenAsset}
          onOpenReportTab={handleOpenReportTab} onOpenTaskGraph={handleOpenTaskGraph}
          composerSlot={
            <UnifiedComposer
              spaces={[{ id: drawerId, name: drawerName }]}
              spaceId={drawerId}
              skills={(effectiveSkills || []).map((s) => ({ id: s.id, name: s.name, description: s.hint }))}
              models={[{ id: "tenant_default", label: "租户默认模型" }]}
              modelId="tenant_default"
              mentionCandidates={spaceAssets.slice(0, 30).map((a) => ({
                id: a.id, kind: "file", label: a.title, trigger: "@", description: a.mimeType || "空间文件",
              }))}
              consumption={stream.state.usage ? {
                tokens_in: stream.state.usage.tokensIn,
                tokens_out: stream.state.usage.tokensOut,
                cost_cents: stream.state.usage.costCents,
              } : null}
              running={runActive}
              runId={activeRunId}
              token={token || undefined}
              onAttachScreenshot={handleAttachScreenshot}
              onSend={handleUnifiedSend}
            />
          }
          className={showingPreview ? "min-h-[480px] min-w-0 flex-1 lg:h-full lg:min-w-[360px]" : embedded ? "min-h-[560px] lg:h-[calc(100vh-148px)]" : "min-h-[520px]"}
        />
        {showingPreview && (
          <PreviewWorkbench
            tabs={previewTabs} activeTabId={activePreviewId} maximized={previewMaximized}
            onSelectTab={setActivePreviewId} onCloseTab={handleClosePreviewTab}
            onClosePane={() => { setPreviewOpen(false); setPreviewMaximized(false); }}
            onToggleMaximize={() => setPreviewMaximized((v) => !v)}
            onRetryTab={handleRetryTab} onSaveReport={handleSaveReportFromTab} onDownloadTab={handleDownloadTab}
            className={previewMaximized ? undefined : "lg:w-[50%] lg:min-w-[420px] xl:w-[54%]"}
          />
        )}
      </div>
    </div>
  );

  if (embedded) return body;
  return (
    <main className="min-h-screen bg-[var(--bg-canvas)]">
      <div className={showingPreview ? "mx-auto w-full max-w-[1680px] px-4 py-5 lg:px-6 lg:py-5" : "mx-auto w-full max-w-[1200px] px-4 py-5 lg:px-8 lg:py-6"}>{body}</div>
    </main>
  );
}
