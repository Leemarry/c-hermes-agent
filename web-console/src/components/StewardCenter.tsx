"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Trash2 } from "lucide-react";
import { Button, Modal, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentPersona, ChannelBinding, DeliveryQuery, FeishuChat, StewardMount } from "@/lib/types";
import {
  createDefaultBindingDraft,
  createDefaultMountDraft,
  createDefaultPersonaDraft,
  deletePersonaAndReload,
  disableBindingAndReload,
  disableMountAndReload,
  draftFromBinding,
  draftFromMount,
  draftFromPersona,
  emptyStewardData,
  feishuBindingEditor,
  exportMountPackage,
  loadStewardData,
  mountTokenOptions,
  saveBindingAndReload,
  saveMountAndReload,
  savePersonaAndReload,
  togglePersonaAndReload,
  triggerBrowserDownload,
  type BindingDraft,
  type CenterTab,
  type ExportSummary,
  type MountDraft,
  type MutationOutcome,
  type PersonaDraft,
  type StewardData,
} from "./stewardCenterLogic";

import { MountEditorModal, BindingEditorModal } from "./StewardEditors";
import { StewardCenterView, StewardStatusNotice } from "./StewardCenterView";
import { FeishuBotModal } from "./FeishuBotModal";
import { ChannelRuntimePanel } from "./ChannelRuntimePanel";
import { emptyRuntimeData, loadChannelRuntimeData, type ChannelRuntimeData } from "./channelRuntimeLogic";

export interface StewardCenterProps {
  token: string;
  currentUserId: string;
  initialTab?: CenterTab;
  feishuBotQrEnabled?: boolean | null;
  onOpenAuthorization?: () => void;
  onOpenAssistants?: () => void;
  pendingGroupBind?: { chat: FeishuChat; mountId: string } | null;
  onPendingGroupBindHandled?: () => void;
}

export function StewardCenter({
  token,
  currentUserId,
  initialTab = "roles_mounts",
  feishuBotQrEnabled = null,
  onOpenAuthorization,
  onOpenAssistants,
  pendingGroupBind,
  onPendingGroupBindHandled,
}: StewardCenterProps) {
  const toast = useToast();
  const [status, setStatus] = useState<"loading" | "ready" | "forbidden" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<StewardData>(() => emptyStewardData());
  const [refreshing, setRefreshing] = useState(false);
  const [tab, setTab] = useState<CenterTab>(initialTab);
  const [busy, setBusy] = useState<string | null>(null);
  const [personaDraft, setPersonaDraft] = useState<PersonaDraft>(() => createDefaultPersonaDraft());
  const [editingPersona, setEditingPersona] = useState<AgentPersona | null>(null);
  const [mountEditor, setMountEditor] = useState<{ editingId: string | null; draft: MountDraft } | null>(null);
  const [bindingEditor, setBindingEditor] = useState<{ editingId: string | null; draft: BindingDraft } | null>(null);
  const [confirmDisable, setConfirmDisable] = useState<{
    kind: "mount" | "binding" | "persona";
    id: string;
    name: string;
  } | null>(null);
  const [lastExport, setLastExport] = useState<ExportSummary | null>(null);
  const [feishuMount, setFeishuMount] = useState<StewardMount | null>(null);
  const [runtimeData, setRuntimeData] = useState<ChannelRuntimeData>(() => emptyRuntimeData());
  const [runtimeLoading, setRuntimeLoading] = useState(true);
  const [runtimeError, setRuntimeError] = useState<string | null>(null);
  const [runtimeForbidden, setRuntimeForbidden] = useState(false);
  const [deliveryFilter, setDeliveryFilter] = useState<string | null>(null);
  const [deliveryQuery, setDeliveryQuery] = useState<DeliveryQuery>({ status: "", fromDate: "", toDate: "" });
  const runtimeRequestRef = useRef(0);

  const loadRuntime = useCallback(
    async (bindingId: string | null, filters = deliveryQuery) => {
      const requestId = ++runtimeRequestRef.current;
      setRuntimeLoading(true);
      setRuntimeError(null);
      setRuntimeForbidden(false);
      try {
        const outcome = await loadChannelRuntimeData(api, token, bindingId, filters);
        if (requestId !== runtimeRequestRef.current) return;
        if (outcome.ok) {
          setRuntimeData(outcome.data);
          setRuntimeError(null);
          setRuntimeForbidden(false);
        } else {
          setRuntimeData(emptyRuntimeData());
          setRuntimeError(outcome.error);
          setRuntimeForbidden(outcome.forbidden);
        }
      } finally {
        if (requestId === runtimeRequestRef.current) setRuntimeLoading(false);
      }
    },
    [token, deliveryQuery],
  );

  const applyLoadOutcome = (outcome: Awaited<ReturnType<typeof loadStewardData>>, initial: boolean) => {
    if (outcome.ok) {
      setData(outcome.data);
      setError(null);
      setStatus("ready");
      return;
    }
    if (outcome.forbidden) {
      setData(emptyStewardData());
      setError(outcome.error);
      setStatus("forbidden");
      return;
    }
    if (initial) {
      setError(outcome.error);
      setStatus("error");
    } else {
      toast.error(outcome.error || "刷新管家挂载与通道中心失败");
    }
  };

  useEffect(() => {
    let active = true;
    (async () => {
      setStatus("loading");
      const outcome = await loadStewardData(api, token, currentUserId);
      if (!active) return;
      applyLoadOutcome(outcome, true);
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, currentUserId]);

  const handleRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      if (status === "ready" && tab === "runtime") void loadRuntime(deliveryFilter, deliveryQuery);
      const outcome = await loadStewardData(api, token, currentUserId);
      applyLoadOutcome(outcome, status !== "ready");
    } finally {
      setRefreshing(false);
    }
  };

  useEffect(() => {
    if (status !== "ready" || tab !== "runtime") return;
    void loadRuntime(deliveryFilter, deliveryQuery);
  }, [status, tab, deliveryFilter, deliveryQuery, loadRuntime]);

  useEffect(() => {
    if (status !== "ready" || !pendingGroupBind) return;
    setTab("bindings");
    setBindingEditor(feishuBindingEditor(pendingGroupBind.chat, pendingGroupBind.mountId, data.bindings));
    onPendingGroupBindHandled?.();
  }, [status, pendingGroupBind, data.bindings, onPendingGroupBindHandled]);

  const handleTabChange = (nextTab: CenterTab) => {
    if (nextTab === "runtime" && tab !== "runtime") setRuntimeLoading(true);
    setTab(nextTab);
  };

  const handleDeliveryFilterChange = (bindingId: string | null) => {
    setDeliveryFilter(bindingId);
  };

  const runMutation = async (key: string, action: () => Promise<MutationOutcome>, onSuccess: () => void) => {
    if (busy) return;
    setBusy(key);
    try {
      const outcome = await action();
      if (outcome.ok) {
        if (outcome.data) setData(outcome.data);
        setError(null);
        setStatus("ready");
        onSuccess();
      } else {
        if (outcome.forbidden) {
          setError(outcome.error);
          setStatus("forbidden");
        }
        toast.error(outcome.error || "操作失败，请稍后重试");
      }
    } catch (err) {
      toast.error((err as Error)?.message || "操作失败，请稍后重试");
    } finally {
      setBusy(null);
    }
  };

  const handleCreatePersona = (e: React.FormEvent) => {
    e.preventDefault();
    const editing = editingPersona;
    const key = editing ? `persona-${editing.id}` : "persona";
    void runMutation(
      key,
      () => savePersonaAndReload(api, token, personaDraft, editing, currentUserId),
      () => {
        setEditingPersona(null);
        setPersonaDraft(createDefaultPersonaDraft());
        toast.success(editing ? "已保存组织角色修改" : "已登记组织共享角色");
      },
    );
  };

  const handleEditPersona = (persona: AgentPersona) => {
    if (busy) return;
    setEditingPersona(persona);
    setPersonaDraft(draftFromPersona(persona));
  };

  const handleCancelPersonaEdit = () => {
    if (busy) return;
    setEditingPersona(null);
    setPersonaDraft(createDefaultPersonaDraft());
  };

  const handleTogglePersona = (persona: AgentPersona) => {
    if (busy) return;
    const wasDisabled = persona.status === "disabled";
    void runMutation(
      `persona-toggle-${persona.id}`,
      () => togglePersonaAndReload(api, token, persona, currentUserId),
      () => {
        if (editingPersona?.id === persona.id) {
          setEditingPersona(null);
          setPersonaDraft(createDefaultPersonaDraft());
        }
        toast.success(wasDisabled ? `已启用组织角色【${persona.name}】` : `已停用组织角色【${persona.name}】`);
      },
    );
  };

  const handleRequestDeletePersona = (persona: AgentPersona) => {
    if (busy) return;
    setConfirmDisable({ kind: "persona", id: persona.id, name: persona.name });
  };

  const openCreateMount = () => {
    setMountEditor({ editingId: null, draft: createDefaultMountDraft() });
  };

  const openEditMount = (mount: StewardMount) => {
    setMountEditor({ editingId: mount.id, draft: draftFromMount(mount) });
  };

  const closeMountEditor = () => {
    if (busy) return;
    setMountEditor(null);
  };

  const updateMountDraft = (patch: Partial<MountDraft>) => {
    setMountEditor((prev) => (prev ? { ...prev, draft: { ...prev.draft, ...patch } } : prev));
  };

  const tokenOptions = mountTokenOptions(data.tokens, data.mounts, mountEditor?.editingId ?? null);
  const handleSaveMount = (e: React.FormEvent) => {
    e.preventDefault();
    if (!mountEditor) return;
    const { editingId, draft } = mountEditor;
    void runMutation(
      editingId ? `mount-${editingId}` : "mount-create",
      () =>
        saveMountAndReload(api, token, draft, editingId, currentUserId, {
          personas: data.personas,
          tokens: tokenOptions,
          editingId,
          bindings: data.bindings,
        }),
      () => {
        setMountEditor(null);
        toast.success(editingId ? "已保存管家挂载修改" : "已登记管家挂载（默认按所选状态保存）");
      },
    );
  };

  const handleExportMount = async (mount: StewardMount) => {
    if (busy) return;
    const key = `export-${mount.id}`;
    setBusy(key);
    try {
      const result = await exportMountPackage(api, token, mount);
      triggerBrowserDownload(result.filename, result.jsonText);
      setLastExport({ filename: result.filename, fileNames: result.fileNames, envHint: result.envHint });
      toast.success(`已导出配置包 ${result.filename}，请按包内说明完成助手连接`);
    } catch (err) {
      toast.error((err as Error)?.message || "导出配置包失败");
    } finally {
      setBusy(null);
    }
  };

  const openCreateBinding = () => {
    setBindingEditor({ editingId: null, draft: createDefaultBindingDraft() });
  };

  const openEditBinding = (binding: ChannelBinding) => {
    setBindingEditor({ editingId: binding.id, draft: draftFromBinding(binding) });
  };

  const closeBindingEditor = () => {
    if (busy) return;
    setBindingEditor(null);
  };

  const updateBindingDraft = (patch: Partial<BindingDraft>) => {
    setBindingEditor((prev) => (prev ? { ...prev, draft: { ...prev.draft, ...patch } } : prev));
  };

  const handleSaveBinding = (e: React.FormEvent) => {
    e.preventDefault();
    if (!bindingEditor) return;
    const { editingId, draft } = bindingEditor;
    void runMutation(
      editingId ? `binding-${editingId}` : "binding-create",
      () =>
        saveBindingAndReload(api, token, draft, editingId, currentUserId, {
          drawers: data.drawers,
          mounts: data.mounts.filter((mount) => mount.mount_scope === "org_group"),
        }),
      () => {
        setBindingEditor(null);
        toast.success(editingId ? "已保存群绑定修改" : "已新增群绑定（默认按所选状态保存）");
      },
    );
  };

  const requestDisableMount = (mount: StewardMount) => {
    setConfirmDisable({ kind: "mount", id: mount.id, name: mount.name });
  };

  const requestDisableBinding = (binding: ChannelBinding) => {
    setConfirmDisable({ kind: "binding", id: binding.id, name: binding.display_name });
  };

  const confirmDisableAction = () => {
    if (!confirmDisable) return;
    const target = confirmDisable;
    const key = `disable-${target.kind}-${target.id}`;
    void runMutation(
      key,
      () =>
        target.kind === "mount"
          ? disableMountAndReload(api, token, target.id, currentUserId)
          : target.kind === "binding"
            ? disableBindingAndReload(api, token, target.id, currentUserId)
            : deletePersonaAndReload(api, token, target.id, currentUserId),
      () => {
        setConfirmDisable(null);
        if (target.kind === "persona" && editingPersona?.id === target.id) {
          setEditingPersona(null);
          setPersonaDraft(createDefaultPersonaDraft());
        }
        toast.success(
          target.kind === "mount"
            ? `已停用管家挂载【${target.name}】`
            : target.kind === "binding"
              ? `已停用群绑定【${target.name}】`
              : `已删除组织角色【${target.name}】`,
        );
      },
    );
  };

  if (status === "loading") return <StewardStatusNotice kind="loading" />;
  if (status === "forbidden") {
    return <StewardStatusNotice kind="forbidden" message={error} onRetry={() => void handleRefresh()} />;
  }
  if (status === "error") {
    return <StewardStatusNotice kind="error" message={error} onRetry={() => void handleRefresh()} />;
  }

  return (
    <div className="ui-fade-in v5">
      <StewardCenterView
        data={data}
        runtimeOnly={initialTab === "runtime"}
        tab={tab}
        onTabChange={handleTabChange}
        busy={busy}
        feishuBotQrEnabled={feishuBotQrEnabled}
        onOpenAuthorization={onOpenAuthorization}
        onOpenAssistants={onOpenAssistants}
        onRefresh={() => void handleRefresh()}
        refreshing={refreshing}
        personaDraft={personaDraft}
        onPersonaDraftChange={setPersonaDraft}
        onCreatePersona={handleCreatePersona}
        personaEditingId={editingPersona?.id ?? null}
        onEditPersona={handleEditPersona}
        onCancelPersonaEdit={handleCancelPersonaEdit}
        onTogglePersona={handleTogglePersona}
        onRequestDeletePersona={handleRequestDeletePersona}
        onOpenCreateMount={openCreateMount}
        onOpenEditMount={openEditMount}
        onFeishu={setFeishuMount}
        onExportMount={(mount) => void handleExportMount(mount)}
        onRequestDisableMount={requestDisableMount}
        onOpenCreateBinding={openCreateBinding}
        onOpenEditBinding={openEditBinding}
        onRequestDisableBinding={requestDisableBinding}
        lastExport={lastExport}
        runtimePanel={
          <ChannelRuntimePanel
            status={runtimeData.status}
            deliveries={runtimeData.deliveries}
            bindings={data.allBindings}
            mounts={data.mounts}
            filterBindingId={deliveryFilter}
            query={deliveryQuery}
            loading={runtimeLoading}
            error={runtimeError}
            forbidden={runtimeForbidden}
            onFilterChange={handleDeliveryFilterChange}
            onQueryChange={(filters) => setDeliveryQuery(filters)}
            onRefresh={() => void loadRuntime(deliveryFilter)}
            onRetryDelivery={async (deliveryId) => {
              const attempt = await api.retryChannelDelivery(token, deliveryId);
              await loadRuntime(deliveryFilter);
              if (attempt.status !== "sent") throw new Error("未送达，请查看投递日志中的原因。");
              toast.success("通知已送达");
            }}
            onOpenBinding={(bindingId) => {
              const binding = data.allBindings.find((item) => item.id === bindingId);
              if (binding) openEditBinding(binding);
            }}
            onOpenAuthorization={onOpenAuthorization}
          />
        }
      />
      {feishuMount && (
        <FeishuBotModal
          token={token}
          mount={feishuMount}
          bindings={data.bindings}
          onClose={() => setFeishuMount(null)}
          onSelect={(chat) => {
            setFeishuMount(null);
            setTab("bindings");
            setBindingEditor(feishuBindingEditor(chat, feishuMount.id, data.bindings));
          }}
        />
      )}
      {mountEditor && (
        <MountEditorModal
          key={mountEditor.editingId || "new-mount"}
          editingId={mountEditor.editingId}
          draft={mountEditor.draft}
          personas={data.personas}
          tokens={tokenOptions}
          scopes={data.scopes}
          busy={busy !== null}
          onChange={updateMountDraft}
          onSubmit={handleSaveMount}
          onClose={closeMountEditor}
          onOpenAuthorization={onOpenAuthorization}
        />
      )}
      {bindingEditor && (
        <BindingEditorModal
          key={bindingEditor.editingId || "new-binding"}
          editingId={bindingEditor.editingId}
          draft={bindingEditor.draft}
          drawers={data.drawers}
          mounts={data.mounts}
          busy={busy !== null}
          onChange={updateBindingDraft}
          onSubmit={handleSaveBinding}
          onClose={closeBindingEditor}
        />
      )}
      {confirmDisable && (
        <Modal
          label={confirmDisable.kind === "persona" ? "确认删除角色" : "确认停用"}
          className="max-w-sm r4 bw p-6"
          onClose={() => {
            if (!busy) setConfirmDisable(null);
          }}
        >
          <div className="f is g3">
            <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div>
              <h4 className="f7 c9">
                {confirmDisable.kind === "persona"
                  ? `删除角色【${confirmDisable.name}】？`
                  : `停用【${confirmDisable.name}】？`}
              </h4>
              <p className="m1 tx lr c5">
                {confirmDisable.kind === "mount"
                  ? "停用后该管家挂载立即失效，其专用 Token 的挂载调用会被拒绝；群绑定关系保留。"
                  : confirmDisable.kind === "binding"
                    ? "停用后该群通道立即停止响应与播报；白名单与角色配置保留，可稍后编辑重新启用。"
                    : "删除后该角色立即软删除并从角色库移除，已绑定挂载立即 Fail-Closed（MCP、事件流、投递与导出全部拒绝）；历史审计记录保留。"}
              </p>
            </div>
          </div>
          <div className="mt-5 f justify-end g2">
            <Button variant="outline" disabled={busy !== null} onClick={() => setConfirmDisable(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={busy === `disable-${confirmDisable.kind}-${confirmDisable.id}`}
              onClick={() => void confirmDisableAction()}
            >
              {confirmDisable.kind === "persona" ? "确认删除" : "确认停用"}
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}
