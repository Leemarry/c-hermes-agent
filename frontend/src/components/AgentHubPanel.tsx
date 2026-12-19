"use client";
import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle, Bot, Check, ChevronDown, ChevronUp, Copy, IdCard, KeyRound, Library, Plus, RefreshCw, Save, ShieldCheck, Sparkles, Trash2, Users,
} from "lucide-react";
import { AgentsConsole } from "@/components/AgentsConsole";
import { AgentWorkstationPanel } from "@/components/AgentWorkstationPanel";
import { SkillLibraryPanel } from "@/components/SkillLibraryPanel";
import { AgentFeishuModal, type AgentFeishuMode } from "@/components/AgentFeishuModal";
import { AgentWizardModal } from "@/components/AgentWizardModal";
import {
  SCENARIO_CARDS, buildAgentModelUpdate, buildMcpSnippet,
  buildScenarioGrantUpdates, canManageDelegation, channelOptions, drawerIdsFromGrants, enabledGrantScopes,
  feishuChannelDisplay, findFeishuChannel, modelFormFromAgent, modelSourceLabel, rolePreset,
  scenarioPartial, scenarioScopes, selectedScenariosFromGrants,
  type ModelFormState,
} from "@/components/agentHubLogic";
import {
  Badge, Button, Card, EmptyState, Field, Input, Modal, Select, Skeleton, cn, copyToClipboard, useToast,
} from "@/components/ui";
import { api } from "@/lib/api";
import { roleLabel } from "@/lib/displayLabels";
import type {
  AgentHubAssignmentRole, AgentHubItem, AiModelProvider, Drawer, FeishuChat, ModelPreset, SystemCapabilities, User,
} from "@/lib/types";

interface AgentHubPanelProps {
  token: string;
  currentUser: User;
  users?: User[];
  accessibleDrawers?: Drawer[];
  onOpenChat?: () => void;
  onConfigureGroup?: (chat: FeishuChat, mountId: string) => void;
}
type HubTab = "overview" | "permissions" | "skills" | "workstation" | "external" | "advanced";
const ROLE_OPTIONS: AgentHubAssignmentRole[] = ["member", "owner", "admin"];
const ASSIGNMENT_ROLE_LABEL: Record<string, string> = { member: "成员", owner: "拥有者", admin: "管理员" };
const MODE_BTN = "rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition disabled:opacity-60";
const isConnected = (agent: AgentHubItem) =>
  [...(agent.channels || []), ...(agent.channel_accounts || [])].some((channel) => channel.status === "connected");

export function AgentHubPanel({ token, currentUser, users = [], accessibleDrawers = [], onOpenChat, onConfigureGroup }: AgentHubPanelProps) {
  const toast = useToast();
  const [agents, setAgents] = useState<AgentHubItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [capabilities, setCapabilities] = useState<SystemCapabilities | null>(null);
  const [providers, setProviders] = useState<AiModelProvider[]>([]);
  const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [feishuTarget, setFeishuTarget] = useState<{ agentId: string; mode: AgentFeishuMode } | null>(null);
  const [modelForm, setModelForm] = useState<ModelFormState>(() => modelFormFromAgent(null));
  const [customOpen, setCustomOpen] = useState(false);
  const [activeModelDetailOpen, setActiveModelDetailOpen] = useState(false);
  const [selectedChannel, setSelectedChannel] = useState("feishu");
  const [modelError, setModelError] = useState("");
  const [savingModel, setSavingModel] = useState(false);
  const [selectedScenarios, setSelectedScenarios] = useState<string[]>([]);
  const [changedScenarios, setChangedScenarios] = useState<string[]>([]);
  const [scenarioDrawerIds, setScenarioDrawerIds] = useState<string[]>([]);
  const [drawerTouched, setDrawerTouched] = useState(false);
  const [maxCarveGb, setMaxCarveGb] = useState("1");
  const [carveTouched, setCarveTouched] = useState(false);
  const [grantError, setGrantError] = useState("");
  const [savingGrants, setSavingGrants] = useState(false);
  const [activeTab, setActiveTab] = useState<HubTab>("overview");
  const [distillMountId, setDistillMountId] = useState<string | null>(null);
  const [fineGrainedOpen, setFineGrainedOpen] = useState(false);
  const [origin, setOrigin] = useState("");
  const [copied, setCopied] = useState(false);
  const [assignUserId, setAssignUserId] = useState("");
  const [assignRole, setAssignRole] = useState<AgentHubAssignmentRole>("member");
  const [assignmentBusy, setAssignmentBusy] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);

  const loadHub = useCallback(
    async (preferId?: string | null, silent = false): Promise<void> => {
      if (!silent) setRefreshing(true);
      try {
        const rows = await api.listAgentHub(token);
        setAgents(rows);
        setSelectedId((current) => {
          const want = preferId !== undefined ? preferId : current;
          return want && rows.some((agent) => agent.id === want) ? want : rows[0]?.id ?? null;
        });
        setLoadError("");
      } catch (err) {
        const msg = (err as Error).message || "加载助手列表失败";
        setLoadError(msg);
        if (!silent) toast.error(msg);
      } finally {
        if (!silent) setRefreshing(false);
      }
    },
    [token, toast]
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api.listAgentHub(token)
      .then((rows) => {
        if (cancelled) return;
        setAgents(rows);
        setSelectedId((current) => (current && rows.some((agent) => agent.id === current) ? current : rows[0]?.id ?? null));
        setLoadError("");
      })
      .catch((err) => { if (!cancelled) setLoadError((err as Error).message || "加载助手列表失败"); })
      .finally(() => { if (!cancelled) setLoading(false); });
    api.systemCapabilities(token).then((data) => { if (!cancelled) setCapabilities(data); }).catch(() => {});
    api.listModelProviders(token).then((rows) => { if (!cancelled) setProviders(Array.isArray(rows) ? rows : []); }).catch(() => {});
    api.modelPresets(token).then((rows) => { if (!cancelled) setPresets(Array.isArray(rows) ? rows : []); }).catch(() => {});
    return () => { cancelled = true; };
  }, [token]);

  useEffect(() => { setOrigin(window.location.origin); }, []);

  const selectedAgent = agents.find((agent) => agent.id === selectedId) || agents[0] || null;
  const grantsKey = JSON.stringify(selectedAgent?.delegation_grants || []);
  const agentId = selectedAgent?.id;
  const selectedName = selectedAgent?.name;

  useEffect(() => {
    const form = modelFormFromAgent(selectedAgent);
    setModelForm(form);
    setCustomOpen(form.mode === "custom");
    setModelError("");
    const grants = selectedAgent?.delegation_grants || [];
    setSelectedScenarios(selectedScenariosFromGrants(grants));
    setChangedScenarios([]);
    let carve = "1";
    for (const grant of grants) {
      const constraint = grant.constraint_json || {};
      if (grant.scope_key === "drawer:create_collab" && typeof constraint.max_carve_bytes === "number" && constraint.max_carve_bytes > 0) {
        carve = String(Math.round((constraint.max_carve_bytes / 1024 ** 3) * 100) / 100);
      }
    }
    setScenarioDrawerIds(drawerIdsFromGrants(grants));
    setDrawerTouched(false);
    setMaxCarveGb(carve);
    setCarveTouched(false);
    setGrantError("");
    setAssignUserId("");
    setAssignmentBusy(null);
    setDeleteOpen(false);
  }, [agentId, grantsKey]);

  const canManage = canManageDelegation(selectedAgent, currentUser.id, currentUser.global_role);
  const isSuperAdmin = currentUser.global_role === "super_admin";
  const textProviders = providers.filter((provider) => provider.capability_slot === "text_llm");
  const selectedProviderMissing = !!modelForm.provider_id && !textProviders.some((provider) => provider.id === modelForm.provider_id);
  const feishuDisplay = feishuChannelDisplay(selectedAgent, capabilities);
  const feishuAvailable = capabilities?.feishu_bot_qr_enabled === true;
  const feishuChannel = findFeishuChannel(selectedAgent);
  const boundChannels = [...(selectedAgent?.channels || []), ...(selectedAgent?.channel_accounts || [])].filter(
    (channel, index, list) => channel.status !== "unconfigured" && list.findIndex((item) => item.id === channel.id) === index
  );
  const feishuBound = feishuAvailable && !!feishuChannel && feishuChannel.status !== "unconfigured";
  const channelList = channelOptions(capabilities);
  const feishuAgent = feishuTarget ? agents.find((agent) => agent.id === feishuTarget.agentId) || null : null;
  const mcpSnippet = buildMcpSnippet(origin);
  const enabledCount = enabledGrantScopes(selectedAgent?.delegation_grants || []).size;
  const assignedUserIds = new Set((selectedAgent?.assignments || []).map((assignment) => assignment.user_id));
  const assignableUsers = users.filter((item) => !assignedUserIds.has(item.id) && item.status !== "disabled");
  const patchModel = (patch: Partial<ModelFormState>) => setModelForm((prev) => ({ ...prev, ...patch }));

  const handleSaveModel = async () => {
    if (!selectedAgent || savingModel) return;
    const built = buildAgentModelUpdate(modelForm);
    if (!built.ok || !built.payload) { setModelError(built.error || "模型配置不合法"); return; }
    setSavingModel(true);
    setModelError("");
    try {
      const updated = await api.updateAgentHubModel(token, selectedAgent.mount_id, built.payload);
      setAgents((prev) => prev.map((agent) => (agent.id === updated.id ? updated : agent)));
      setSelectedId(updated.id);
      const nextForm = modelFormFromAgent(updated);
      setModelForm(nextForm);
      setCustomOpen(nextForm.mode === "custom");
      toast.success(`已更新【${updated.name}】的模型配置并立即生效`);
    } catch (err) {
      const msg = (err as Error).message || "保存模型失败";
      setModelError(msg);
      toast.error(msg);
    } finally { setSavingModel(false); }
  };

  const handleSaveGrants = async () => {
    if (!selectedAgent || savingGrants) return;
    const existingGrants = selectedAgent.delegation_grants || [];
    const hasCollab = selectedScenarios.includes("collab");
    let maxCarveBytes: number | null = null;
    if (hasCollab) {
      const value = Number(maxCarveGb.trim() || "1");
      if (!Number.isFinite(value) || value <= 0) { setGrantError("划拨空间额度必须是大于 0 的数字（GB）"); return; }
      maxCarveBytes = Math.round(value * 1024 ** 3);
    }
    const updates = buildScenarioGrantUpdates({
      selected: selectedScenarios,
      drawerIds: scenarioDrawerIds,
      maxCarveBytes: hasCollab ? maxCarveBytes : null,
      existingGrants,
      changedScenarios,
      drawerScopeKeys: drawerTouched ? scenarioScopes(selectedScenarios).filter((scope) => scope !== "drawer:create_collab") : undefined,
      carveChanged: carveTouched,
    });
    setGrantError("");
    if (updates.length === 0) { toast.info("授权配置未发生变化"); return; }
    setSavingGrants(true);
    try {
      await api.updateTokenDelegations(
        token, selectedAgent.service_agent_token_id,
        updates.map((grant) => ({
          scope_key: grant.scope_key, is_enabled: grant.is_enabled, constraint_json: grant.constraint_json, require_passphrase: grant.require_passphrase,
        }))
      );
      toast.success(`已确认并保存【${selectedAgent.name}】的 ${updates.length} 项授权变更，立即对 AI 生效`);
      await loadHub(selectedAgent.id, true);
    } catch (err) {
      const msg = (err as Error).message || "保存授权失败";
      setGrantError(msg);
      toast.error(msg);
    } finally { setSavingGrants(false); }
  };

  const handleCopyMcp = async () => {
    if (!(await copyToClipboard(mcpSnippet))) { toast.error("复制失败，请手动选择复制"); return; }
    setCopied(true);
    toast.success("已复制 MCP JSON 片段");
    window.setTimeout(() => setCopied(false), 2000);
  };

  const handleAddAssignment = async () => {
    if (!selectedAgent || !assignUserId || assignmentBusy) return;
    setAssignmentBusy("add");
    try {
      await api.addAgentAssignment(token, selectedAgent.mount_id, { user_id: assignUserId, role: assignRole });
      toast.success("已分配助手使用权");
      setAssignUserId("");
      await loadHub(selectedAgent.id, true);
    } catch (err) { toast.error((err as Error).message || "分配助手失败"); }
    finally { setAssignmentBusy(null); }
  };

  const handleRemoveAssignment = async (userId: string) => {
    if (!selectedAgent || assignmentBusy) return;
    setAssignmentBusy(userId);
    try {
      await api.removeAgentAssignment(token, selectedAgent.mount_id, userId);
      toast.success("已收回助手使用权");
      await loadHub(selectedAgent.id, true);
    } catch (err) { toast.error((err as Error).message || "收回助手失败"); }
    finally { setAssignmentBusy(null); }
  };

  const toggleScenario = (id: string, checked: boolean) => {
    setSelectedScenarios((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
    setChangedScenarios((prev) => (prev.includes(id) ? prev : [...prev, id]));
  };
  const toggleDrawerId = (id: string, checked: boolean) => {
    setDrawerTouched(true);
    setScenarioDrawerIds((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };
  const openWizard = () => setWizardOpen(true);

  const handleWizardCreated = useCallback((created: AgentHubItem) => {
    setAgents((prev) => (prev.some((agent) => agent.id === created.id) ? prev.map((agent) => (agent.id === created.id ? created : agent)) : [...prev, created]));
    setSelectedId(created.id);
    void loadHub(created.id, true);
  }, [loadHub]);

  const handleDeleteAgent = async () => {
    if (!selectedAgent || deleting) return;
    setDeleting(true);
    try {
      await api.deleteAgentHub(token, selectedAgent.mount_id);
      toast.success(`已删除助手【${selectedAgent.name}】`);
      setDeleteOpen(false);
      await loadHub(null, true);
    } catch (err) { toast.error((err as Error).message || "删除助手失败"); }
    finally { setDeleting(false); }
  };

  const handleWizardGoChat = () => {
    setWizardOpen(false);
    if (onOpenChat) onOpenChat();
    else toast.info("请在左侧导航进入「对话」并选择该助手开始站内对话");
  };
  const handleWizardGoChannel = (agent: AgentHubItem) => {
    setWizardOpen(false);
    setFeishuTarget({ agentId: agent.id, mode: "scan" });
  };
  const userLabel = (userId: string | null) => {
    if (!userId) return "当前账号";
    const found = users.find((item) => item.id === userId);
    return found ? `${found.display_name} (@${found.username})` : userId.slice(0, 8);
  };

  const tabs: Array<{ id: HubTab; label: string }> = [
    { id: "overview", label: "模型与通道" },
    { id: "permissions", label: `【${selectedName || ""}】权限` },
    { id: "skills", label: "技能与模板库" },
    { id: "workstation", label: "白盒工位" },
    { id: "external", label: "外部接入 / 克隆 (MCP)" },
    { id: "advanced", label: "分配与通知" },
  ];

  return (
    <div className="ui-fade-in flex min-h-0 flex-col gap-3 lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]">
      <Card className="shrink-0 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="ui-page-icon h-8 w-8 rounded-xl"><Bot className="h-4 w-4" /></span>
            <div className="min-w-0">
              <h2 className="text-base font-bold tracking-tight text-slate-900">我的助手</h2>
              <p className="text-[11px] leading-4 text-slate-500">
                管理公司助手或你自己的 Hermes / Muse（MCP）；模型与通道已收敛为左右下拉配置，所有权限需在网页显式确认后才生效。
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <Button variant="outline" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />} loading={refreshing} onClick={() => void loadHub()}>
              刷新
            </Button>
            <Button size="xs" icon={<Plus className="h-3.5 w-3.5" />} onClick={openWizard}>新建助手</Button>
          </div>
        </div>
        <div className="mt-2.5 flex gap-2 overflow-x-auto pb-0.5">
          {loading ? [0, 1, 2].map((key) => <Skeleton key={key} className="h-12 w-[148px] shrink-0 rounded-xl" />) : agents.map((agent) => {
            const active = selectedAgent?.id === agent.id;
            const preset = rolePreset(agent.persona?.role_preset || "default");
            return (
              <button key={agent.id} type="button" aria-pressed={active} onClick={() => setSelectedId(agent.id)}
                title={`切换到【${agent.name}】`}
                className={cn("flex shrink-0 items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left transition",
                  active ? "border-blue-500 bg-blue-50 shadow-sm" : "border-slate-200 bg-white hover:border-blue-300")}>
                <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white",
                  active ? "bg-blue-600" : "bg-slate-900")}>
                  {(agent.name || preset.label).slice(0, 1)}
                </span>
                <span className="min-w-0">
                  <span className="block max-w-[132px] truncate text-xs font-semibold text-slate-900">{agent.name}</span>
                  <span className="mt-0.5 block truncate text-[10px] text-slate-500">
                    {preset.label} · <span className={isConnected(agent) ? "text-emerald-600" : "text-slate-400"}>{isConnected(agent) ? "已接入通道" : "未接入通道"}</span>
                  </span>
                </span>
              </button>
            );
          })}
          {!loading && (
            <button type="button" onClick={openWizard}
              className="flex shrink-0 items-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-white px-3 text-xs font-semibold text-blue-600 transition hover:border-blue-400 hover:bg-blue-50">
              <Plus className="h-3.5 w-3.5" /> 新建助手
            </button>
          )}
        </div>
      </Card>

      {loading ? (
        <Card className="space-y-3 p-4">
          <Skeleton className="h-7 w-1/3" /><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" />
        </Card>
      ) : loadError && agents.length === 0 ? (
        <Card className="space-y-3 p-4">
          <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{loadError}</p>
          <Button onClick={() => void loadHub()}>重试加载</Button>
        </Card>
      ) : !selectedAgent ? (
        <Card className="p-4">
          <EmptyState icon={Bot}>
            <p className="font-semibold text-slate-700">你还没有专属助手</p>
            <p className="text-sm text-slate-500">点击「新建助手」，三步选择角色、授权与模型，马上拥有自己的 AI 助手。</p>
            <Button className="mt-2" icon={<Plus className="h-4 w-4" />} onClick={openWizard}>新建助手</Button>
          </EmptyState>
        </Card>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div role="tablist" aria-label="助手配置分区" className="flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-slate-100/80 p-1">
              {tabs.map((tab) => (
                <button key={tab.id} type="button" role="tab" aria-selected={activeTab === tab.id} onClick={() => setActiveTab(tab.id)}
                  className={cn("rounded-lg px-3 py-1.5 text-xs font-semibold transition",
                    activeTab === tab.id ? "bg-white text-blue-700 shadow-sm" : "text-slate-600 hover:bg-white/60 hover:text-slate-900")}>
                  {tab.label}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button size="xs" variant="outline" icon={<IdCard className="h-3.5 w-3.5" />} onClick={() => setActiveTab("workstation")}>查看工位</Button>
              <Button size="xs" variant="outline" icon={<Library className="h-3.5 w-3.5" />} onClick={() => { setDistillMountId(selectedAgent.mount_id); setActiveTab("skills"); }}>蒸馏为模板</Button>
              <span className="px-1 text-[11px] text-slate-400">当前配置仅作用于【{selectedAgent.name}】，不影响其他助手</span>
            </div>
          </div>

          {loadError && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs text-red-700">{loadError}</p>}

          <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
            {activeTab === "overview" && (
              <div className="grid gap-3 xl:h-full xl:min-h-[390px] xl:grid-cols-2">
                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
                        <KeyRound className="h-4 w-4 text-blue-600" /> 模型
                      </h3>
                      <p className="mt-0.5 text-[11px] text-slate-500">选择公司模型池或为当前助手单独配置私有 Key。</p>
                    </div>
                    <Badge tone={selectedAgent.model.source === "none" ? "gray" : "blue"}>{modelSourceLabel(selectedAgent.model.source)}</Badge>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    <button type="button" onClick={() => patchModel({ mode: "pool" })} disabled={!canManage || savingModel}
                      className={cn(MODE_BTN, modelForm.mode === "pool" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600 hover:border-blue-300")}>
                      租户模型池 / 继承默认
                    </button>
                    <button type="button" aria-expanded={customOpen} disabled={!canManage || savingModel}
                      onClick={() => {
                        if (modelForm.mode === "custom") setCustomOpen((open) => !open);
                        else { patchModel({ mode: "custom" }); setCustomOpen(true); }
                      }}
                      className={cn(MODE_BTN, "flex items-center gap-1", modelForm.mode === "custom" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600 hover:border-blue-300")}>
                      独立自定义 Key {customOpen ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                    </button>
                  </div>

                  {modelForm.mode === "pool" && (
                    <Select aria-label="选择租户模型池" className="ui-input-sm" value={modelForm.provider_id}
                      onChange={(event) => patchModel({ provider_id: event.target.value })} disabled={!canManage || savingModel}>
                      <option value="">继承租户默认模型（不单独绑定）</option>
                      {textProviders.map((provider) => (
                        <option key={provider.id} value={provider.id}>
                          {provider.display_name} · {provider.model_name}{provider.is_default ? "（租户默认）" : ""}
                        </option>
                      ))}
                      {selectedProviderMissing && (
                        <option value={modelForm.provider_id}>{selectedAgent.model.display_name || selectedAgent.model.provider_key || "当前绑定模型"}</option>
                      )}
                    </Select>
                  )}

                  {modelForm.mode === "custom" && (
                    <div className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-3">
                      {presets.length > 0 && (
                        <Field label="从厂商预设快速填充（可选）">
                          <Select aria-label="模型厂商预设" className="ui-input-sm" defaultValue="" disabled={!canManage || savingModel}
                            onChange={(event) => {
                              const preset = presets.find((item) => item.id === event.target.value);
                              if (preset) patchModel({ base_url: preset.base_url, model_id: preset.model_id, api_protocol: preset.api_protocol, mode: "custom" });
                            }}>
                            <option value="">选择预设自动填入接口地址与模型名</option>
                            {presets.map((preset) => <option key={preset.id} value={preset.id}>{preset.name}</option>)}
                          </Select>
                        </Field>
                      )}
                      <Field label="接口地址 Base URL">
                        <Input className="ui-input-sm" value={modelForm.base_url} onChange={(event) => patchModel({ base_url: event.target.value })} placeholder="https://api.example.com/v1" disabled={!canManage || savingModel} />
                      </Field>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <Field label="模型名称 Model ID">
                          <Input className="ui-input-sm" value={modelForm.model_id} onChange={(event) => patchModel({ model_id: event.target.value })} placeholder="deepseek-chat" disabled={!canManage || savingModel} />
                        </Field>
                        <Field label="接口协议">
                          <Select className="ui-input-sm" value={modelForm.api_protocol} onChange={(event) => patchModel({ api_protocol: event.target.value as ModelFormState["api_protocol"] })} disabled={!canManage || savingModel}>
                            <option value="openai_chat">OpenAI Chat Completions</option>
                            <option value="openai_responses">OpenAI Responses</option>
                          </Select>
                        </Field>
                      </div>
                      <Field label="私有 API Key（加密保存，不在页面回显）">
                        <Input className="ui-input-sm" type="password" autoComplete="new-password" value={modelForm.api_key}
                          onChange={(event) => patchModel({ api_key: event.target.value })}
                          placeholder={selectedAgent.api_key_masked ? `已保存 ${selectedAgent.api_key_masked}，留空保持不变` : "输入私有 API Key（租户允许时生效）"}
                          disabled={!canManage || savingModel} />
                      </Field>
                      <div className="grid gap-2.5 sm:grid-cols-2">
                        <Field label="temperature（0–2，可选）">
                          <Input className="ui-input-sm" type="number" step="0.1" min={0} max={2} value={modelForm.temperature} onChange={(event) => patchModel({ temperature: event.target.value })} disabled={!canManage || savingModel} />
                        </Field>
                        <Field label="max_tokens（可选）">
                          <Input className="ui-input-sm" type="number" min={1} max={200000} value={modelForm.max_tokens} onChange={(event) => patchModel({ max_tokens: event.target.value })} disabled={!canManage || savingModel} />
                        </Field>
                      </div>
                      <label className="flex items-center gap-2 text-xs text-slate-700">
                        <input type="checkbox" checked={modelForm.clear_api_key} onChange={(event) => patchModel({ clear_api_key: event.target.checked })} disabled={!canManage || savingModel} />
                        清空当前已保存的私有 Key（本表单不填写新 Key 时生效）
                      </label>
                    </div>
                  )}

                  <Button className="w-full" size="md" icon={<Save className="h-4 w-4" />} loading={savingModel} disabled={!canManage} onClick={() => void handleSaveModel()}>
                    保存并启用
                  </Button>

                  <div className="mt-auto space-y-2">
                    <div className="rounded-xl border border-slate-200 bg-slate-50">
                      <button type="button" aria-expanded={activeModelDetailOpen} onClick={() => setActiveModelDetailOpen((open) => !open)}
                        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-slate-700">
                        <span className="flex min-w-0 items-center gap-1.5 truncate">
                          {activeModelDetailOpen ? <ChevronUp className="h-3.5 w-3.5 shrink-0" /> : <ChevronDown className="h-3.5 w-3.5 shrink-0" />}
                          <span className="truncate font-semibold text-slate-900">{selectedAgent.model.display_name || selectedAgent.model.model_name || "未绑定命名模型"}</span>
                          <span className="shrink-0 text-emerald-600">● 应用中</span>
                        </span>
                      </button>
                      {activeModelDetailOpen && (
                        <div className="space-y-1 border-t border-slate-200 px-3 py-2 text-[11px] text-slate-500">
                          <div>模型：{selectedAgent.model.model_id || "未设置"}{selectedAgent.model.api_protocol ? ` · 协议：${selectedAgent.model.api_protocol}` : ""}</div>
                          <div>{selectedAgent.has_api_key ? `私有 Key：${selectedAgent.api_key_masked || "已加密保存"}` : "未保存独立私有 Key（继承租户模型池凭据或未配置）"}</div>
                          <div>连通性检测请由管理员在「管理后台 → 模型池」进行。</div>
                        </div>
                      )}
                    </div>
                    {!canManage && <p className="text-[11px] text-amber-700">仅 Agent 拥有者或管理员可配置模型，当前账号为只读查看。</p>}
                    {modelError && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-2 text-xs text-red-700">{modelError}</p>}
                  </div>
                </Card>

                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
                        <Sparkles className="h-4 w-4 text-blue-600" /> 通道
                      </h3>
                      <p className="mt-0.5 text-[11px] text-slate-500">通过下拉菜单切换平台，配置后即可在聊天软件中对话。</p>
                    </div>
                    <Badge tone={selectedChannel === "feishu" ? feishuDisplay.tone : "gray"}>
                      {selectedChannel === "feishu" ? feishuDisplay.label : channelList.find((item) => item.platform === selectedChannel)?.statusText || "暂未接入"}
                    </Badge>
                  </div>

                  {boundChannels.length > 1 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] font-semibold text-slate-400">已接入通道</span>
                      {boundChannels.map((channel) => {
                        const isFeishu = ["feishu", "feishu_group", "feishu_bot"].includes(channel.platform);
                        const platform = isFeishu ? "feishu" : channel.platform;
                        return (
                          <button key={channel.id} type="button" onClick={() => setSelectedChannel(platform)}
                            className={cn("inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition",
                              selectedChannel === platform ? "border-blue-300 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600 hover:border-blue-200")}>
                            <span className={cn("h-1.5 w-1.5 rounded-full", channel.status === "connected" ? "bg-emerald-500" : "bg-amber-500")} />
                            {channel.account_label || channel.external_app_id || (isFeishu ? "飞书机器人" : channel.platform)}
                          </button>
                        );
                      })}
                    </div>
                  )}

                  <Select aria-label="选择通道平台" className="ui-input-sm" value={selectedChannel} onChange={(event) => setSelectedChannel(event.target.value)}>
                    {channelList.map((option) => (
                      <option key={option.platform} value={option.platform}>
                        {option.label}（{option.platform === "feishu" && feishuAvailable ? "已开通·可扫码" : option.statusText}）
                      </option>
                    ))}
                  </Select>

                  {selectedChannel === "feishu" ? (
                    <div className={cn("rounded-xl border p-3", feishuBound ? "border-emerald-200 bg-gradient-to-br from-emerald-50/90 via-white to-white" : "border-slate-200 bg-slate-50")}>
                      {feishuBound ? (
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex min-w-0 items-start gap-2.5">
                            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-sm shadow-emerald-900/20"><Bot className="h-4 w-4" /></span>
                            <div className="min-w-0">
                              <p className="text-[11px] font-semibold text-emerald-700">当前绑定机器人</p>
                              <p className="mt-0.5 truncate text-sm font-bold text-slate-900">{feishuChannel!.account_label || feishuChannel!.external_app_id || "飞书机器人"}</p>
                              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">{feishuChannel!.external_app_id || "未返回 App ID"}</p>
                            </div>
                          </div>
                          <Badge tone={feishuDisplay.tone}>{feishuDisplay.label}</Badge>
                        </div>
                      ) : (
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div>
                            <div className="text-sm font-semibold text-slate-900">飞书机器人（群聊天窗口 · 可选）</div>
                            <div className="mt-0.5 text-[11px] text-slate-500">
                              {!feishuAvailable ? "未配置飞书：管理员配好凭证并启动服务后自动开放，不弹红错。" : "每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。"}
                            </div>
                          </div>
                          {!feishuAvailable && <Badge tone="gray">未配置飞书</Badge>}
                        </div>
                      )}
                      {feishuBound && (
                        <p className="mt-2 text-[11px] text-slate-500">每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。</p>
                      )}
                      {feishuBound && feishuChannel!.last_error && (
                        <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-700">最近错误：{feishuChannel!.last_error}</p>
                      )}
                      {feishuAvailable && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          <Button size="xs" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "scan" })}>扫码新建</Button>
                          <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "manual" })}>关联已有机器人</Button>
                          <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "chats" })}>已接入群列表</Button>
                        </div>
                      )}
                      {!feishuBound && feishuAvailable && (
                        <p className="mt-2 text-[11px] text-slate-500">尚未绑定机器人：可扫码新建一个飞书机器人，或关联已有应用机器人。</p>
                      )}
                    </div>
                  ) : (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                      {selectedChannel === "wecom" && "企业微信：待管理员在后台填入企微凭证并启用通道服务后，即可从此下拉选项直接绑定。"}
                      {selectedChannel === "weixin" && "个人微信（非企业账号，可选）：仅用于个人微信号接收消息，需管理员先开通对应通道服务。"}
                      {selectedChannel === "email" && "邮箱：待管理员在后台配置企业 SMTP 发信凭证后开通。"}
                      {["qq", "dingtalk", "yuanbao"].includes(selectedChannel) && "该平台敬请期待，后续版本将直接在此下拉菜单中开放配置。"}
                    </div>
                  )}

                  <p className="mt-auto rounded-lg bg-slate-50 px-3 py-2 text-[11px] leading-5 text-slate-500">
                    群↔抽屉白名单、唯一主播报者与投递日志在「管理后台 → 通道与日志」配置；群聊不会读取任何人的个人私有抽屉。
                  </p>
                </Card>
              </div>
            )}

            {activeTab === "permissions" && (
              <Card className="space-y-3 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-[15px] font-bold text-slate-900">【{selectedAgent.name}】可以做什么</h3>
                    <p className="mt-0.5 text-xs text-slate-500">以下勾选仅作用于当前选中的【{selectedAgent.name}】。勾选并点击确认后才生效；未勾选的一律关闭。</p>
                  </div>
                  <Badge tone={enabledCount > 0 ? "green" : "gray"}>已启用 {enabledCount} 项能力</Badge>
                </div>
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {SCENARIO_CARDS.map((card) => {
                    const checked = selectedScenarios.includes(card.id);
                    return (
                      <label key={card.id}
                        className={cn("flex cursor-pointer gap-2.5 rounded-xl border p-3 transition",
                          checked ? "border-blue-400 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-300",
                          (!canManage || savingGrants) && "cursor-not-allowed opacity-70")}>
                        <input type="checkbox" className="mt-0.5" checked={checked} onChange={(event) => toggleScenario(card.id, event.target.checked)} disabled={!canManage || savingGrants} />
                        <span className="min-w-0">
                          <span className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-slate-900">
                            {card.title} <span className="text-[11px] font-normal text-slate-500">{card.hint}</span>
                            {scenarioPartial(card.id, selectedAgent.delegation_grants) && <Badge tone="amber">部分已开启</Badge>}
                          </span>
                          <span className="mt-0.5 block text-xs text-slate-600">{card.description}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
                <div className="grid gap-3 lg:grid-cols-2">
                  <div className="rounded-xl border border-slate-200 p-3">
                    <div className="text-sm font-semibold text-slate-900">可访问抽屉（可选约束）</div>
                    <p className="mt-0.5 text-[11px] text-slate-500">不勾选表示不额外限定抽屉，但仍受你本人的实时抽屉权限约束；被踢出抽屉后权限立即失效。</p>
                    <div className="mt-2 max-h-36 space-y-0.5 overflow-auto rounded-lg border border-slate-100 p-1.5">
                      {accessibleDrawers.length === 0 ? <p className="text-xs text-slate-500">暂无可选抽屉</p> : accessibleDrawers.map((drawer) => (
                        <label key={drawer.id} className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs text-slate-700 hover:bg-slate-50">
                          <input type="checkbox" checked={scenarioDrawerIds.includes(drawer.id)} onChange={(event) => toggleDrawerId(drawer.id, event.target.checked)} disabled={!canManage || savingGrants} />
                          <span className="truncate">{drawer.name}</span>
                          <span className="ml-auto text-[10px] text-slate-400">{drawer.drawer_type}</span>
                        </label>
                      ))}
                    </div>
                  </div>
                  <div className="rounded-xl border border-slate-200 p-3">
                    <div className="text-sm font-semibold text-slate-900">建协同空间划拨上限</div>
                    <p className="mt-0.5 text-[11px] text-slate-500">仅勾选「建协同空间」时需要：允许 AI 从你的个人主配额中最多划出的空间（GB）。</p>
                    <div className="mt-2 max-w-xs">
                      <Field label="最大划拨额度（GB）">
                        <Input className="ui-input-sm" type="number" min={0.1} step={0.1} value={maxCarveGb}
                          onChange={(event) => { setCarveTouched(true); setMaxCarveGb(event.target.value); }}
                          disabled={!selectedScenarios.includes("collab") || !canManage || savingGrants} />
                      </Field>
                    </div>
                    <p className="mt-2 text-[11px] text-slate-500">当前角色：{roleLabel(currentUser.global_role)} · 授权写入后会记录 Web 确认时间，AI 只能使用你本人拥有的权限。</p>
                  </div>
                </div>
                {!canManage && <p className="text-[11px] text-amber-700">仅助手拥有者或管理员可修改白话授权；如为他人共享助手，请由拥有者本人在 Web 页面确认。</p>}
                {grantError && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-2 text-xs text-red-700">{grantError}</p>}
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="md" icon={<ShieldCheck className="h-4 w-4" />} loading={savingGrants} disabled={!canManage} onClick={() => void handleSaveGrants()}>确认授权并生效</Button>
                  <span className="text-[11px] text-slate-500">仅本次显式勾选或调整的授权项会提交确认，未改动的项原样保留；部分已开启不会被自动全选。</span>
                </div>
                <div className="border-t border-slate-200 pt-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[11px] text-slate-500">进阶：上面的 4 张白话卡片和下面的全部细粒度权限控制的是<b>同一把凭证</b>，保存后会自动同步。</p>
                    <Button size="xs" variant="outline" aria-expanded={fineGrainedOpen} icon={fineGrainedOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />} onClick={() => setFineGrainedOpen((open) => !open)}>
                      {fineGrainedOpen ? "收起细粒度权限" : "展开全部细粒度权限"}
                    </Button>
                  </div>
                  {fineGrainedOpen && (
                    <div className="mt-3">
                      <AgentsConsole token={token} mode="scopes_only" lockedTokenId={selectedAgent.service_agent_token_id} lockedTokenLabel={selectedAgent.name} onGrantsSaved={() => void loadHub(selectedAgent.id, true)} />
                    </div>
                  )}
                </div>
              </Card>
            )}

            {activeTab === "skills" && (
              <SkillLibraryPanel
                token={token}
                currentUser={currentUser}
                agents={agents}
                initialDistillMountId={distillMountId}
                onCloned={() => { setDistillMountId(null); void loadHub(selectedAgent.id, true); }}
              />
            )}

            {activeTab === "workstation" && (
              <AgentWorkstationPanel
                token={token}
                mountId={selectedAgent.mount_id}
                currentUser={currentUser}
                accessibleDrawers={accessibleDrawers}
                onBack={() => setActiveTab("overview")}
                onDistill={() => { setDistillMountId(selectedAgent.mount_id); setActiveTab("skills"); }}
              />
            )}

            {activeTab === "external" && (
              <div className="space-y-3">
                <Card className="border-blue-200 bg-blue-50/40 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-2 text-[15px] font-bold text-slate-900">接入我自己的 Hermes / Muse（MCP JSON 片段）<Badge tone="green">后端已就绪</Badge></h3>
                      <p className="mt-0.5 text-xs text-slate-600">克隆复制思路：Hermes 程序、技能与角色模板可以原样复制多份（如项目经理、文档助手）；但每个员工或角色请单独签发一把独立 Token，并用自己的记忆目录。</p>
                    </div>
                    <Button size="xs" variant="outline" icon={copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />} onClick={() => void handleCopyMcp()}>{copied ? "已复制" : "复制 JSON"}</Button>
                  </div>
                  <pre className="mt-2.5 overflow-auto rounded-lg bg-slate-950 p-3 text-xs text-slate-100">{mcpSnippet}</pre>
                </Card>
                <Card className="space-y-3 p-4">
                  <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                    不需要在这里再新建【{selectedAgent.name}】。只有在给<b>外部 Hermes / Muse 或克隆出来的新员工助手</b>发独立钥匙时，才在下面生成新 Token。
                  </p>
                  <AgentsConsole token={token} mode="tokens" />
                </Card>
              </div>
            )}

            {activeTab === "advanced" && (
              <div className="space-y-3">
                <Card className="p-4">
                  <h4 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><Users className="h-4 w-4 text-blue-600" /> 员工分配（仅租户超管）</h4>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    当前助手：{selectedAgent.name} · 类型：{selectedAgent.runtime_type === "hermes" ? "Hermes 外部接入" : selectedAgent.runtime_type === "muse" ? "Muse 外部接入" : "公司内置助手"} · 范围：{selectedAgent.mount_scope === "org_group" ? "公司共用" : "个人专属"}
                  </p>
                  {isSuperAdmin && (
                    <div className="mt-3 flex flex-wrap items-end gap-2">
                      <div className="min-w-[200px] flex-1">
                        <Field label="选择员工">
                          <Select className="ui-input-sm" value={assignUserId} onChange={(event) => setAssignUserId(event.target.value)} disabled={assignmentBusy !== null}>
                            <option value="">请选择要分配使用权的员工</option>
                            {assignableUsers.map((item) => <option key={item.id} value={item.id}>{item.display_name} (@{item.username})</option>)}
                          </Select>
                        </Field>
                      </div>
                      <div className="w-28">
                        <Field label="角色">
                          <Select className="ui-input-sm" value={assignRole} onChange={(event) => setAssignRole(event.target.value as AgentHubAssignmentRole)} disabled={assignmentBusy !== null}>
                            {ROLE_OPTIONS.map((role) => <option key={role} value={role}>{ASSIGNMENT_ROLE_LABEL[role]}</option>)}
                          </Select>
                        </Field>
                      </div>
                      <Button icon={<Plus className="h-4 w-4" />} loading={assignmentBusy === "add"} disabled={!assignUserId || assignmentBusy !== null} onClick={() => void handleAddAssignment()}>分配使用权</Button>
                    </div>
                  )}
                  <div className="mt-3 space-y-1.5">
                    {(selectedAgent.assignments || []).map((assignment) => (
                      <div key={assignment.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm">
                        <div><span className="font-medium text-slate-800">{userLabel(assignment.user_id)}</span><span className="ml-2 text-xs text-slate-500">{ASSIGNMENT_ROLE_LABEL[assignment.role] || assignment.role}</span></div>
                        {isSuperAdmin && (
                          <Button size="xs" variant="danger-outline" loading={assignmentBusy === assignment.user_id} disabled={assignmentBusy !== null} onClick={() => void handleRemoveAssignment(assignment.user_id)}>收回</Button>
                        )}
                      </div>
                    ))}
                    {(selectedAgent.assignments || []).length === 0 && <p className="text-xs text-slate-500">暂无分配记录</p>}
                  </div>
                </Card>
                <AgentsConsole token={token} mode="notify" />
                {canManage && (
                  <Card className="flex flex-wrap items-center justify-between gap-3 border-red-200 bg-red-50/70 p-3.5">
                    <div className="flex items-start gap-2.5">
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-red-100 text-red-600"><Trash2 className="h-4 w-4" /></span>
                      <div>
                        <h3 className="text-sm font-bold text-red-700">危险操作 · 删除助手</h3>
                        <p className="mt-0.5 text-[11px] text-red-600/90">删除【{selectedAgent.name}】后，其专用 Token 立即失效、飞书机器人解绑、群聊与站内入口隐藏；历史审计与文件血缘不会被删除，操作不可恢复。</p>
                      </div>
                    </div>
                    <Button size="xs" variant="danger-outline" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setDeleteOpen(true)}>删除助手</Button>
                  </Card>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {deleteOpen && selectedAgent && (
        <Modal onClose={() => { if (!deleting) setDeleteOpen(false); }} label="确认删除助手">
          <div className="space-y-4 p-5">
            <div className="flex items-start gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-100 text-red-600"><AlertTriangle className="h-5 w-5" /></span>
              <div>
                <h3 className="text-base font-bold text-slate-900">确认删除【{selectedAgent.name}】？</h3>
                <p className="mt-1 text-sm text-slate-600">此操作不可恢复：该助手的专用 Token 会立即吊销，飞书绑定与已有群聊入口会失效。不可篡改的审计日志与文件血缘会继续保留。</p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={deleting} onClick={() => setDeleteOpen(false)}>取消</Button>
              <Button variant="danger" loading={deleting} icon={<Trash2 className="h-4 w-4" />} onClick={() => void handleDeleteAgent()}>确认删除</Button>
            </div>
          </div>
        </Modal>
      )}

      {feishuTarget && feishuAgent && (
        <AgentFeishuModal
          token={token}
          agent={feishuAgent}
          initialMode={feishuTarget.mode}
          onClose={() => setFeishuTarget(null)}
          onChanged={() => loadHub(feishuAgent.id, true)}
          onConfigureGroup={currentUser.global_role === "super_admin" ? onConfigureGroup : undefined}
        />
      )}

      {wizardOpen && (
        <AgentWizardModal token={token} currentUser={currentUser} accessibleDrawers={accessibleDrawers} providers={providers} presets={presets} capabilities={capabilities}
          onClose={() => setWizardOpen(false)} onCreated={handleWizardCreated} onGoChat={handleWizardGoChat} onGoChannel={handleWizardGoChannel} />
      )}
    </div>
  );
}