"use client";
import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  ArrowRight,
  Bot,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  IdCard,
  KeyRound,
  Library,
  Plus,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
  Users,
  XCircle,
} from "lucide-react";
import { AgentsConsole } from "@/components/AgentsConsole";
import { AgentWorkstationPanel } from "@/components/AgentWorkstationPanel";
import { SkillLibraryPanel } from "@/components/SkillLibraryPanel";
import { AgentFeishuModal, type AgentFeishuMode } from "@/components/AgentFeishuModal";
import { FeishuSetupModal, NotificationPrefsModal } from "@/components/AgentHubModals";
import { AgentWizardModal } from "@/components/AgentWizardModal";
import {
  SCENARIO_CARDS,
  activeModelDisplay,
  buildAgentModelUpdate,
  buildMcpSnippet,
  buildScenarioGrantUpdates,
  canManageDelegation,
  channelOptions,
  drawerIdsFromGrants,
  enabledGrantScopes,
  feishuChannelDisplay,
  findFeishuChannel,
  isModelFormDirty,
  modelFormFromAgent,
  modelSourceLabel,
  rolePreset,
  scenarioPartial,
  scenarioScopes,
  selectedScenariosFromGrants,
  type ModelFormState,
} from "@/components/agentHubLogic";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Field,
  Input,
  Modal,
  Select,
  Skeleton,
  cn,
  copyToClipboard,
  useToast,
} from "@/components/ui";
import { api } from "@/lib/api";
import { drawerTypeLabel, roleLabel } from "@/lib/displayLabels";
import type {
  AgentHubAssignmentRole,
  AgentHubItem,
  AiModelProvider,
  Drawer,
  FeishuChat,
  ModelPreset,
  SystemCapabilities,
  User,
  UserModelProfile,
} from "@/lib/types";

interface AgentHubPanelProps {
  token: string;
  currentUser: User;
  users?: User[];
  accessibleDrawers?: Drawer[];
  discoverableDrawers?: Drawer[];
  focusTab?: { tab: HubTab; nonce: number } | null;
  onOpenChat?: () => void;
  onConfigureGroup?: (chat: FeishuChat, mountId: string) => void;
  onOpenModelsAdmin?: () => void;
  onOpenChannelsAdmin?: () => void;
  onOpenDeliveryAdmin?: () => void;
  onApplyDrawer?: (drawer: Drawer) => void;
}
type HubTab = "overview" | "permissions" | "skills" | "workstation" | "external" | "advanced";
const ROLE_OPTIONS: AgentHubAssignmentRole[] = ["member", "owner", "admin"];
const ASSIGNMENT_ROLE_LABEL: Record<string, string> = { member: "成员", owner: "拥有者", admin: "管理员" };
const MODE_BTN = "rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition disabled:opacity-60";
const isConnected = (agent: AgentHubItem) =>
  [...(agent.channels || []), ...(agent.channel_accounts || [])].some((channel) => channel.status === "connected");

export function AgentHubPanel({
  token,
  currentUser,
  users = [],
  accessibleDrawers = [],
  discoverableDrawers = [],
  focusTab = null,
  onOpenChat,
  onConfigureGroup,
  onOpenModelsAdmin,
  onOpenChannelsAdmin,
  onOpenDeliveryAdmin,
  onApplyDrawer,
}: AgentHubPanelProps) {
  const toast = useToast();
  const [agents, setAgents] = useState<AgentHubItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [capabilities, setCapabilities] = useState<SystemCapabilities | null>(null);
  const [providers, setProviders] = useState<AiModelProvider[]>([]);
  const [myModels, setMyModels] = useState<UserModelProfile[]>([]);
  const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [editingProfileId, setEditingProfileId] = useState<string | null>(null);
  const [customProfileName, setCustomProfileName] = useState("");
  const [saveToMyModels, setSaveToMyModels] = useState(true);
  const [deletingProfileId, setDeletingProfileId] = useState<string | null>(null);
  const [feishuTarget, setFeishuTarget] = useState<{ agentId: string; mode: AgentFeishuMode } | null>(null);
  const [feishuGuideOpen, setFeishuGuideOpen] = useState(false);
  const [notifyModalOpen, setNotifyModalOpen] = useState(false);
  const [modelForm, setModelForm] = useState<ModelFormState>(() => modelFormFromAgent(null));
  const [customOpen, setCustomOpen] = useState(false);
  const [activeModelDetailOpen, setActiveModelDetailOpen] = useState(false);
  const [selectedChannel, setSelectedChannel] = useState("feishu");
  const [modelError, setModelError] = useState("");
  const [modelProbe, setModelProbe] = useState<{ status: string; message: string } | null>(null);
  const [testingModel, setTestingModel] = useState(false);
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
          return want && rows.some((agent) => agent.id === want) ? want : (rows[0]?.id ?? null);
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
    [token, toast],
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api
      .listAgentHub(token)
      .then((rows) => {
        if (cancelled) return;
        setAgents(rows);
        setSelectedId((current) =>
          current && rows.some((agent) => agent.id === current) ? current : (rows[0]?.id ?? null),
        );
        setLoadError("");
      })
      .catch((err) => {
        if (!cancelled) setLoadError((err as Error).message || "加载助手列表失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    api
      .systemCapabilities(token)
      .then((data) => {
        if (!cancelled) setCapabilities(data);
      })
      .catch(() => {});
    api
      .listModelProviders(token)
      .then((rows) => {
        if (!cancelled) setProviders(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {});
    api
      .listMyModels(token)
      .then((rows) => {
        if (!cancelled) setMyModels(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {});
    api
      .modelPresets(token)
      .then((rows) => {
        if (!cancelled) setPresets(Array.isArray(rows) ? rows : []);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [token]);

  useEffect(() => {
    setOrigin(window.location.origin);
  }, []);

  useEffect(() => {
    if (focusTab?.tab) setActiveTab(focusTab.tab);
  }, [focusTab?.nonce, focusTab?.tab]);

  const selectedAgent = agents.find((agent) => agent.id === selectedId) || agents[0] || null;
  const grantsKey = JSON.stringify(selectedAgent?.delegation_grants || []);
  const agentId = selectedAgent?.id;
  const selectedName = selectedAgent?.name;

  useEffect(() => {
    const form = modelFormFromAgent(selectedAgent);
    setModelForm(form);
    setCustomOpen(form.mode === "custom");
    setEditingProfileId(null);
    setCustomProfileName("");
    setModelError("");
    setModelProbe(null);
    const grants = selectedAgent?.delegation_grants || [];
    setSelectedScenarios(selectedScenariosFromGrants(grants));
    setChangedScenarios([]);
    let carve = "1";
    for (const grant of grants) {
      const constraint = grant.constraint_json || {};
      if (
        grant.scope_key === "drawer:create_collab" &&
        typeof constraint.max_carve_bytes === "number" &&
        constraint.max_carve_bytes > 0
      ) {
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
  const selectedProviderMissing =
    !!modelForm.provider_id &&
    !modelForm.provider_id.startsWith("my:") &&
    !textProviders.some((provider) => provider.id === modelForm.provider_id);
  const selectedPersonalMissing =
    modelForm.provider_id.startsWith("my:") &&
    !myModels.some((item) => item.id === modelForm.provider_id.slice(3));
  const reloadMyModels = useCallback(async () => {
    try {
      const rows = await api.listMyModels(token);
      setMyModels(Array.isArray(rows) ? rows : []);
    } catch {
      /* ignore transient refresh failure */
    }
  }, [token]);
  const feishuDisplay = feishuChannelDisplay(selectedAgent, capabilities);
  const feishuAvailable = capabilities?.feishu_bot_qr_enabled === true;
  const feishuChannel = findFeishuChannel(selectedAgent);
  const boundChannels = [...(selectedAgent?.channels || []), ...(selectedAgent?.channel_accounts || [])].filter(
    (channel, index, list) =>
      channel.status !== "unconfigured" && list.findIndex((item) => item.id === channel.id) === index,
  );
  const feishuBound = feishuAvailable && !!feishuChannel && feishuChannel.status !== "unconfigured";
  const channelList = channelOptions(capabilities);
  const feishuAgent = feishuTarget ? agents.find((agent) => agent.id === feishuTarget.agentId) || null : null;
  const mcpSnippet = buildMcpSnippet(origin);
  const enabledCount = enabledGrantScopes(selectedAgent?.delegation_grants || []).size;
  const assignedUserIds = new Set((selectedAgent?.assignments || []).map((assignment) => assignment.user_id));
  const assignableUsers = users.filter((item) => !assignedUserIds.has(item.id) && item.status !== "disabled");
  const patchModel = (patch: Partial<ModelFormState>) => {
    setModelProbe(null);
    setModelError("");
    setModelForm((prev) => ({ ...prev, ...patch }));
  };
  const activeModel = activeModelDisplay(selectedAgent?.model);
  const modelDirty = isModelFormDirty(modelForm, selectedAgent);
  const primaryChannels = channelList.filter((item) => item.state !== "coming_soon");
  const comingSoonChannels = channelList.filter((item) => item.state === "coming_soon");

  const handleTestModel = async () => {
    if (!selectedAgent || testingModel || savingModel) return;
    const built = buildAgentModelUpdate(modelForm);
    if (!built.ok || !built.payload) {
      setModelError(built.error || "模型配置不合法");
      return;
    }
    setTestingModel(true);
    setModelError("");
    setModelProbe(null);
    try {
      const result =
        modelForm.mode === "custom" && editingProfileId
          ? await api.testMyModel(token, {
              profile_id: editingProfileId,
              base_url: modelForm.base_url.trim(),
              model_id: modelForm.model_id.trim(),
              api_protocol: modelForm.api_protocol,
              ...(modelForm.api_key.trim() && !modelForm.api_key.includes("****")
                ? { api_key: modelForm.api_key.trim() }
                : {}),
            })
          : await api.testAgentHubModel(token, selectedAgent.mount_id, built.payload);
      setModelProbe(result);
      if (result.status === "ok") toast.success(`模型连通性检测通过：${result.message}`);
      else toast.error(`模型连通性检测失败：${result.message}`);
    } catch (err) {
      const msg = (err as Error).message || "连通性检测失败";
      setModelProbe({ status: "failed", message: msg });
      toast.error(msg);
    } finally {
      setTestingModel(false);
    }
  };

  const handleSaveModel = async () => {
    if (!selectedAgent || savingModel || testingModel) return;
    const built = buildAgentModelUpdate(modelForm);
    if (!built.ok || !built.payload) {
      setModelError(built.error || "模型配置不合法");
      return;
    }
    setSavingModel(true);
    setModelError("");
    try {
      let applyPayload = built.payload;
      if (modelForm.mode === "custom" && saveToMyModels) {
        const override = built.payload.model_override_json || {};
        const profileWrite = {
          name: (customProfileName.trim() || modelForm.model_id.trim()).slice(0, 120),
          base_url: modelForm.base_url.trim(),
          model_id: modelForm.model_id.trim(),
          api_protocol: modelForm.api_protocol,
          ...(built.payload.api_key ? { api_key: built.payload.api_key } : {}),
          ...(built.payload.clear_api_key ? { clear_api_key: true } : {}),
          temperature: typeof override.temperature === "number" ? override.temperature : null,
          max_tokens: typeof override.max_tokens === "number" ? override.max_tokens : null,
        };
        const savedProfile = editingProfileId
          ? await api.updateMyModel(token, editingProfileId, profileWrite)
          : await api.createMyModel(token, profileWrite);
        setEditingProfileId(null);
        setCustomProfileName("");
        await reloadMyModels();
        applyPayload = { model_provider_id: null, personal_model_id: savedProfile.id };
      }
      const updated = await api.updateAgentHubModel(token, selectedAgent.mount_id, applyPayload);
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
    } finally {
      setSavingModel(false);
    }
  };

  const handleEditMyModel = (profile: UserModelProfile) => {
    setEditingProfileId(profile.id);
    setCustomProfileName(profile.name);
    setSaveToMyModels(true);
    setCustomOpen(true);
    patchModel({
      mode: "custom",
      base_url: profile.base_url,
      model_id: profile.model_id,
      api_protocol: profile.api_protocol,
      api_key: "",
      clear_api_key: false,
      temperature: profile.temperature === null || profile.temperature === undefined ? "" : String(profile.temperature),
      max_tokens: profile.max_tokens === null || profile.max_tokens === undefined ? "" : String(profile.max_tokens),
    });
  };

  const handleStartNewMyModel = () => {
    setEditingProfileId(null);
    setCustomProfileName("");
    setSaveToMyModels(true);
    setCustomOpen(true);
    patchModel({
      mode: "custom",
      base_url: "",
      model_id: "",
      api_protocol: "openai_chat",
      api_key: "",
      clear_api_key: false,
      temperature: "",
      max_tokens: "",
    });
  };

  const handleDeleteMyModel = async (profile: UserModelProfile) => {
    if (deletingProfileId) return;
    setDeletingProfileId(profile.id);
    try {
      await api.deleteMyModel(token, profile.id);
      if (editingProfileId === profile.id) setEditingProfileId(null);
      await reloadMyModels();
      await loadHub(selectedAgent?.id, true);
      toast.success(`已删除自定义模型「${profile.name}」`);
    } catch (err) {
      toast.error((err as Error).message || "删除自定义模型失败");
    } finally {
      setDeletingProfileId(null);
    }
  };

  const handleSaveGrants = async () => {
    if (!selectedAgent || savingGrants) return;
    const existingGrants = selectedAgent.delegation_grants || [];
    const hasCollab = selectedScenarios.includes("collab");
    let maxCarveBytes: number | null = null;
    if (hasCollab) {
      const value = Number(maxCarveGb.trim() || "1");
      if (!Number.isFinite(value) || value <= 0) {
        setGrantError("划拨空间额度必须是大于 0 的数字（GB）");
        return;
      }
      maxCarveBytes = Math.round(value * 1024 ** 3);
    }
    const updates = buildScenarioGrantUpdates({
      selected: selectedScenarios,
      drawerIds: scenarioDrawerIds,
      maxCarveBytes: hasCollab ? maxCarveBytes : null,
      existingGrants,
      changedScenarios,
      drawerScopeKeys: drawerTouched
        ? scenarioScopes(selectedScenarios).filter((scope) => scope !== "drawer:create_collab")
        : undefined,
      carveChanged: carveTouched,
    });
    setGrantError("");
    if (updates.length === 0) {
      toast.info("授权配置未发生变化");
      return;
    }
    setSavingGrants(true);
    try {
      await api.updateTokenDelegations(
        token,
        selectedAgent.service_agent_token_id,
        updates.map((grant) => ({
          scope_key: grant.scope_key,
          is_enabled: grant.is_enabled,
          constraint_json: grant.constraint_json,
          require_passphrase: grant.require_passphrase,
        })),
      );
      toast.success(`已确认并保存【${selectedAgent.name}】的 ${updates.length} 项授权变更，立即对 AI 生效`);
      await loadHub(selectedAgent.id, true);
    } catch (err) {
      const msg = (err as Error).message || "保存授权失败";
      setGrantError(msg);
      toast.error(msg);
    } finally {
      setSavingGrants(false);
    }
  };

  const handleCopyMcp = async () => {
    if (!(await copyToClipboard(mcpSnippet))) {
      toast.error("复制失败，请手动选择复制");
      return;
    }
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
    } catch (err) {
      toast.error((err as Error).message || "分配助手失败");
    } finally {
      setAssignmentBusy(null);
    }
  };

  const handleRemoveAssignment = async (userId: string) => {
    if (!selectedAgent || assignmentBusy) return;
    setAssignmentBusy(userId);
    try {
      await api.removeAgentAssignment(token, selectedAgent.mount_id, userId);
      toast.success("已收回助手使用权");
      await loadHub(selectedAgent.id, true);
    } catch (err) {
      toast.error((err as Error).message || "收回助手失败");
    } finally {
      setAssignmentBusy(null);
    }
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

  const handleWizardCreated = useCallback(
    (created: AgentHubItem) => {
      setAgents((prev) =>
        prev.some((agent) => agent.id === created.id)
          ? prev.map((agent) => (agent.id === created.id ? created : agent))
          : [...prev, created],
      );
      setSelectedId(created.id);
      void loadHub(created.id, true);
    },
    [loadHub],
  );

  const handleDeleteAgent = async () => {
    if (!selectedAgent || deleting) return;
    setDeleting(true);
    try {
      await api.deleteAgentHub(token, selectedAgent.mount_id);
      toast.success(`已删除助手【${selectedAgent.name}】`);
      setDeleteOpen(false);
      await loadHub(null, true);
    } catch (err) {
      toast.error((err as Error).message || "删除助手失败");
    } finally {
      setDeleting(false);
    }
  };

  const handleWizardGoChat = () => {
    setWizardOpen(false);
    if (onOpenChat) onOpenChat();
    else toast.info("快问用于查询知识库内容，可从左侧导航打开");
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
    ...(capabilities?.assistant_features?.skill_install ? [{ id: "skills" as const, label: "技能与模板库" }] : []),
    { id: "workstation", label: "白盒工位" },
    { id: "external", label: "外部接入 / 克隆 (MCP)" },
    { id: "advanced", label: "分配与通知" },
  ];

  return (
    <div className="ui-fade-in flex min-h-0 flex-col gap-3 lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]">
      <Card className="shrink-0 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="ui-page-icon h-8 w-8 rounded-xl">
              <Bot className="h-4 w-4" />
            </span>
            <div className="min-w-0">
              <h2 className="text-base font-bold tracking-tight text-slate-900">我的助手</h2>
              <p className="text-[11px] leading-4 text-slate-500">
                管理公司助手或你自己的 Hermes /
                Muse（MCP）；模型与通道已收敛为左右下拉配置，所有权限需在网页显式确认后才生效。
              </p>
            </div>
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            <Button
              variant="outline"
              size="xs"
              icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />}
              loading={refreshing}
              onClick={() => void loadHub()}
            >
              刷新
            </Button>
            <Button size="xs" icon={<Plus className="h-3.5 w-3.5" />} onClick={openWizard}>
              新建助手
            </Button>
          </div>
        </div>
        <div className="mt-2.5 flex gap-2 overflow-x-auto pb-0.5">
          {loading
            ? [0, 1, 2].map((key) => <Skeleton key={key} className="h-12 w-[148px] shrink-0 rounded-xl" />)
            : agents.map((agent) => {
                const active = selectedAgent?.id === agent.id;
                const preset = rolePreset(agent.persona?.role_preset || "default");
                return (
                  <button
                    key={agent.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelectedId(agent.id)}
                    title={`切换到【${agent.name}】`}
                    className={cn(
                      "flex shrink-0 items-center gap-2 rounded-xl border px-2.5 py-1.5 text-left transition",
                      active
                        ? "border-blue-500 bg-blue-50 shadow-sm"
                        : "border-slate-200 bg-white hover:border-blue-300",
                    )}
                  >
                    <span
                      className={cn(
                        "flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white",
                        active ? "bg-blue-600" : "bg-slate-900",
                      )}
                    >
                      {(agent.name || preset.label).slice(0, 1)}
                    </span>
                    <span className="min-w-0">
                      <span className="block max-w-[132px] truncate text-xs font-semibold text-slate-900">
                        {agent.name}
                      </span>
                      <span className="mt-0.5 block truncate text-[10px] text-slate-500">
                        {preset.label} ·{" "}
                        <span className={isConnected(agent) ? "text-emerald-600" : "text-slate-400"}>
                          {isConnected(agent) ? "已接入通道" : "未接入通道"}
                        </span>
                      </span>
                    </span>
                  </button>
                );
              })}
          {!loading && (
            <button
              type="button"
              onClick={openWizard}
              className="flex shrink-0 items-center gap-1.5 rounded-xl border border-dashed border-slate-300 bg-white px-3 text-xs font-semibold text-blue-600 transition hover:border-blue-400 hover:bg-blue-50"
            >
              <Plus className="h-3.5 w-3.5" /> 新建助手
            </button>
          )}
        </div>
      </Card>

      {loading ? (
        <Card className="space-y-3 p-4">
          <Skeleton className="h-7 w-1/3" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-24 w-full" />
        </Card>
      ) : loadError && agents.length === 0 ? (
        <Card className="space-y-3 p-4">
          <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
            {loadError}
          </p>
          <Button onClick={() => void loadHub()}>重试加载</Button>
        </Card>
      ) : !selectedAgent ? (
        <Card className="p-4">
          <EmptyState icon={Bot}>
            <p className="font-semibold text-slate-700">你还没有专属助手</p>
            <p className="text-sm text-slate-500">
              点击「新建助手」，三步选择角色、授权与模型，马上拥有自己的 AI 助手。
            </p>
            <Button className="mt-2" icon={<Plus className="h-4 w-4" />} onClick={openWizard}>
              新建助手
            </Button>
          </EmptyState>
        </Card>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div
              role="tablist"
              aria-label="助手配置分区"
              className="flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-slate-100/80 p-1"
            >
              {tabs.map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={activeTab === tab.id}
                  onClick={() => setActiveTab(tab.id)}
                  className={cn(
                    "rounded-lg px-3 py-1.5 text-xs font-semibold transition",
                    activeTab === tab.id
                      ? "bg-white text-blue-700 shadow-sm"
                      : "text-slate-600 hover:bg-white/60 hover:text-slate-900",
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="xs"
                variant="outline"
                icon={<IdCard className="h-3.5 w-3.5" />}
                onClick={() => setActiveTab("workstation")}
              >
                查看工位
              </Button>
              <Button
                size="xs"
                variant="outline"
                icon={<Library className="h-3.5 w-3.5" />}
                onClick={() => {
                  setDistillMountId(selectedAgent.mount_id);
                  setActiveTab("skills");
                }}
              >
                蒸馏为模板
              </Button>
              <span className="px-1 text-[11px] text-slate-400">
                当前配置仅作用于【{selectedAgent.name}】，不影响其他助手
              </span>
            </div>
          </div>

          {loadError && (
            <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs text-red-700">
              {loadError}
            </p>
          )}

          <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
            {activeTab === "overview" && (
              <div className="grid gap-3 xl:h-full xl:min-h-[390px] xl:grid-cols-2">
                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
                        <KeyRound className="h-4 w-4 text-blue-600" /> 模型
                      </h3>
                      <p className="mt-0.5 text-[11px] text-slate-500">直接复用公司默认模型，或给当前助手单独填接口地址和 API Key。</p>
                    </div>
                    <Badge tone={selectedAgent.model.source === "none" ? "gray" : "blue"}>
                      {modelSourceLabel(selectedAgent.model.source)}
                    </Badge>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    <button
                      type="button"
                      onClick={() => patchModel({ mode: "pool" })}
                      disabled={!canManage || savingModel || testingModel}
                      className={cn(
                        MODE_BTN,
                        modelForm.mode === "pool"
                          ? "border-blue-400 bg-blue-50 text-blue-700"
                          : "border-slate-200 bg-white text-slate-600 hover:border-blue-300",
                      )}
                    >
                      使用公司模型池
                    </button>
                    <button
                      type="button"
                      aria-expanded={customOpen}
                      disabled={!canManage || savingModel || testingModel}
                      onClick={() => {
                        if (modelForm.mode === "custom") setCustomOpen((open) => !open);
                        else {
                          patchModel({ mode: "custom" });
                          setCustomOpen(true);
                        }
                      }}
                      className={cn(
                        MODE_BTN,
                        "flex items-center gap-1",
                        modelForm.mode === "custom"
                          ? "border-blue-400 bg-blue-50 text-blue-700"
                          : "border-slate-200 bg-white text-slate-600 hover:border-blue-300",
                      )}
                    >
                      独立自定义 Key{" "}
                      {customOpen ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                    </button>
                  </div>

                  {modelForm.mode === "pool" && (
                    <div className="space-y-2">
                      <Select
                        aria-label="选择公司模型池"
                        className="ui-input-sm"
                        value={modelForm.provider_id}
                        onChange={(event) => patchModel({ provider_id: event.target.value })}
                        disabled={!canManage || savingModel || testingModel}
                      >
                        <optgroup label="公司模型池">
                          <option value="">跟随公司默认模型（无需单独选）</option>
                          {textProviders.map((provider) => (
                            <option key={provider.id} value={provider.id}>
                              {provider.display_name} · {provider.model_name}
                              {provider.is_default ? "（租户默认）" : ""}
                            </option>
                          ))}
                          {selectedProviderMissing && (
                            <option value={modelForm.provider_id}>
                              {selectedAgent.model.display_name || selectedAgent.model.provider_key || "当前绑定模型"}
                            </option>
                          )}
                        </optgroup>
                        {(myModels.length > 0 || selectedPersonalMissing) && (
                          <optgroup label="我的自定义模型（可存多个切换）">
                            {myModels.map((profile) => (
                              <option key={profile.id} value={`my:${profile.id}`}>
                                {profile.name} · {profile.model_id}
                                {profile.api_key_masked ? ` (${profile.api_key_masked})` : ""}
                              </option>
                            ))}
                            {selectedPersonalMissing && (
                              <option value={modelForm.provider_id}>
                                {selectedAgent.model.personal_model_name || selectedAgent.model.model_id || "当前自定义模型"}
                              </option>
                            )}
                          </optgroup>
                        )}
                      </Select>
                      {myModels.length > 0 && (
                        <p className="text-[11px] text-slate-500">
                          已保存 {myModels.length} 个个人自定义模型，可直接在上方下拉切换，或切到「独立自定义 Key」新增/编辑。
                        </p>
                      )}
                      {textProviders.length === 0 && myModels.length === 0 && !capabilities?.has_default_text_model && (
                        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-[11px] text-amber-800">
                          <span>
                            公司模型池暂未配置默认文本模型，可前往模型池添加或改用独立自定义 Key。
                          </span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            {onOpenModelsAdmin && (
                              <Button size="xs" variant="outline" onClick={onOpenModelsAdmin}>
                                去配置模型池 <ArrowRight className="h-3 w-3" />
                              </Button>
                            )}
                            {canManage && (
                              <Button
                                size="xs"
                                variant="outline"
                                onClick={() => {
                                  patchModel({ mode: "custom" });
                                  setCustomOpen(true);
                                }}
                              >
                                改用独立自定义 Key
                              </Button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                  )}

                  {modelForm.mode === "custom" && customOpen && (
                    <div className="space-y-2.5 rounded-xl border border-slate-200 bg-white p-3">
                      <div className="space-y-1.5 rounded-lg border border-slate-100 bg-slate-50/80 p-2.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-[11px] font-semibold text-slate-700">
                            我的自定义模型（已存 {myModels.length} 个，可多助手切换）
                          </span>
                          <Button size="xs" variant="outline" disabled={!canManage || savingModel} onClick={handleStartNewMyModel}>
                            <Plus className="h-3 w-3" /> 新增模型
                          </Button>
                        </div>
                        {myModels.length === 0 ? (
                          <p className="text-[11px] text-slate-500">
                            填写下方地址和 API Key 后点「保存并启用」，即可存入列表并在新建/切换助手时直接选用。
                          </p>
                        ) : (
                          <div className="space-y-1">
                            {myModels.map((profile) => {
                              const activeProfile = selectedAgent.model.personal_model_id === profile.id;
                              return (
                                <div
                                  key={profile.id}
                                  className={cn(
                                    "flex flex-wrap items-center justify-between gap-1.5 rounded-lg border px-2 py-1.5 text-[11px]",
                                    editingProfileId === profile.id
                                      ? "border-blue-400 bg-blue-50/60"
                                      : "border-slate-200 bg-white",
                                  )}
                                >
                                  <div className="min-w-0 flex-1">
                                    <span className="font-semibold text-slate-800">{profile.name}</span>
                                    <span className="ml-1.5 text-slate-500">{profile.model_id}</span>
                                    {profile.api_key_masked && (
                                      <span className="ml-1.5 font-mono text-[10px] text-slate-400">{profile.api_key_masked}</span>
                                    )}
                                    {activeProfile && <Badge tone="blue" className="ml-1.5">当前使用</Badge>}
                                  </div>
                                  <div className="flex items-center gap-1">
                                    <Button
                                      size="xs"
                                      variant="outline"
                                      disabled={!canManage || savingModel}
                                      onClick={() => {
                                        setEditingProfileId(null);
                                        patchModel({ mode: "pool", provider_id: `my:${profile.id}` });
                                      }}
                                    >
                                      选用
                                    </Button>
                                    <Button
                                      size="xs"
                                      variant="ghost"
                                      disabled={!canManage || savingModel}
                                      onClick={() => handleEditMyModel(profile)}
                                    >
                                      编辑
                                    </Button>
                                    <Button
                                      size="xs"
                                      variant="ghost"
                                      disabled={!canManage || deletingProfileId === profile.id}
                                      onClick={() => void handleDeleteMyModel(profile)}
                                    >
                                      删除
                                    </Button>
                                  </div>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </div>
                      <Field label={editingProfileId ? "编辑自定义模型名称" : "自定义模型名称（保存后便于识别切换）"}>
                        <Input
                          className="ui-input-sm"
                          value={customProfileName}
                          onChange={(event) => setCustomProfileName(event.target.value)}
                          placeholder="例如：DeepSeek 个人 Key / Qwen 备用 Key（留空默认用模型名）"
                          disabled={!canManage || savingModel}
                        />
                      </Field>
                      {presets.length > 0 && (
                        <Field label="从厂商预设快速填充（可选）">
                          <Select
                            aria-label="模型厂商预设"
                            className="ui-input-sm"
                            defaultValue=""
                            disabled={!canManage || savingModel}
                            onChange={(event) => {
                              const preset = presets.find((item) => item.id === event.target.value);
                              if (preset)
                                patchModel({
                                  base_url: preset.base_url,
                                  model_id: preset.model_id,
                                  api_protocol: preset.api_protocol,
                                  mode: "custom",
                                });
                            }}
                          >
                            <option value="">选择预设自动填入接口地址与模型名</option>
                            {presets.map((preset) => (
                              <option key={preset.id} value={preset.id}>
                                {preset.name}
                              </option>
                            ))}
                          </Select>
                        </Field>
                      )}
                      <Field label="接口地址 Base URL">
                        <Input
                          className="ui-input-sm"
                          value={modelForm.base_url}
                          onChange={(event) => patchModel({ base_url: event.target.value })}
                          placeholder="https://api.example.com/v1"
                          disabled={!canManage || savingModel}
                        />
                      </Field>
                      <Field label="模型名称 Model ID">
                        <Input
                          className="ui-input-sm"
                          value={modelForm.model_id}
                          onChange={(event) => patchModel({ model_id: event.target.value })}
                          placeholder="deepseek-chat"
                          disabled={!canManage || savingModel}
                        />
                      </Field>
                      <Field label="私有 API Key（加密保存，不在页面回显）">
                        <Input
                          className="ui-input-sm"
                          type="password"
                          autoComplete="new-password"
                          value={modelForm.api_key}
                          onChange={(event) => patchModel({ api_key: event.target.value })}
                          placeholder={
                            selectedAgent.api_key_masked
                              ? `已保存 ${selectedAgent.api_key_masked}，留空保持不变`
                              : "输入私有 API Key（租户允许时生效）"
                          }
                          disabled={!canManage || savingModel}
                        />
                      </Field>
                      <label className="flex items-center gap-2 text-xs text-slate-700">
                        <input
                          type="checkbox"
                          checked={saveToMyModels}
                          onChange={(event) => setSaveToMyModels(event.target.checked)}
                          disabled={!canManage || savingModel}
                        />
                        同时保存到「我的自定义模型」列表（可保存多个，新建或切换其他助手时直接选用）
                      </label>
                      <details className="rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-2">
                        <summary className="cursor-pointer text-[11px] font-medium text-slate-600">
                          高级参数（接口协议、temperature、max_tokens 等，一般保持默认即可）
                        </summary>
                        <div className="mt-2.5 space-y-2.5">
                          <Field label="接口协议">
                            <Select
                              className="ui-input-sm"
                              value={modelForm.api_protocol}
                              onChange={(event) =>
                                patchModel({ api_protocol: event.target.value as ModelFormState["api_protocol"] })
                              }
                              disabled={!canManage || savingModel}
                            >
                              <option value="openai_chat">OpenAI Chat Completions</option>
                              <option value="openai_responses">OpenAI Responses</option>
                            </Select>
                          </Field>
                          <div className="grid gap-2.5 sm:grid-cols-2">
                            <Field label="temperature（0–2，可选）">
                              <Input
                                className="ui-input-sm"
                                type="number"
                                step="0.1"
                                min={0}
                                max={2}
                                value={modelForm.temperature}
                                onChange={(event) => patchModel({ temperature: event.target.value })}
                                disabled={!canManage || savingModel}
                              />
                            </Field>
                            <Field label="max_tokens（可选）">
                              <Input
                                className="ui-input-sm"
                                type="number"
                                min={1}
                                max={200000}
                                value={modelForm.max_tokens}
                                onChange={(event) => patchModel({ max_tokens: event.target.value })}
                                disabled={!canManage || savingModel}
                              />
                            </Field>
                          </div>
                          <label className="flex items-center gap-2 text-xs text-slate-700">
                            <input
                              type="checkbox"
                              checked={modelForm.clear_api_key}
                              onChange={(event) => patchModel({ clear_api_key: event.target.checked })}
                              disabled={!canManage || savingModel}
                            />
                            清空当前已保存的私有 Key（本表单不填写新 Key 时生效）
                          </label>
                        </div>
                      </details>
                    </div>
                  )}

                  {modelProbe && (
                    <div
                      role="status"
                      className={cn(
                        "flex items-start gap-2 rounded-xl border px-3 py-2 text-xs",
                        modelProbe.status === "ok"
                          ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                          : "border-red-200 bg-red-50 text-red-700",
                      )}
                    >
                      {modelProbe.status === "ok" ? (
                        <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                      ) : (
                        <XCircle className="mt-0.5 h-4 w-4 shrink-0" />
                      )}
                      <span className="break-all">{modelProbe.message}</span>
                    </div>
                  )}

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <Button
                      variant="outline"
                      size="md"
                      icon={<Activity className="h-4 w-4" />}
                      loading={testingModel}
                      disabled={!canManage || savingModel}
                      onClick={() => void handleTestModel()}
                    >
                      {testingModel ? "正在检测连通性…" : "测试连通性"}
                    </Button>
                    <Button
                      size="md"
                      icon={<Save className="h-4 w-4" />}
                      loading={savingModel}
                      disabled={!canManage || testingModel}
                      onClick={() => void handleSaveModel()}
                    >
                      保存并启用
                    </Button>
                  </div>

                  <div className="mt-auto space-y-2">
                    {modelDirty && canManage && (
                      <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] text-amber-800">
                        表单有未保存修改：点击「保存并启用」即可将当前配置应用到【{selectedAgent.name}】。
                      </p>
                    )}
                    <div className="rounded-xl border border-slate-200 bg-slate-50">
                      <button
                        type="button"
                        aria-expanded={activeModelDetailOpen}
                        onClick={() => setActiveModelDetailOpen((open) => !open)}
                        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-slate-700"
                      >
                        <span className="flex min-w-0 items-center gap-1.5 truncate">
                          {activeModelDetailOpen ? (
                            <ChevronUp className="h-3.5 w-3.5 shrink-0" />
                          ) : (
                            <ChevronDown className="h-3.5 w-3.5 shrink-0" />
                          )}
                          <span className="truncate font-semibold text-slate-900">{activeModel.name}</span>
                          <span className={cn("shrink-0", activeModel.active ? "text-emerald-600" : "text-slate-400")}>
                            {activeModel.active ? `● ${activeModel.statusLabel}` : `○ ${activeModel.statusLabel}`}
                          </span>
                        </span>
                      </button>
                      {activeModelDetailOpen && (
                        <div className="space-y-1.5 border-t border-slate-200 px-3 py-2 text-[11px] text-slate-500">
                          <div>
                            模型：{selectedAgent.model.model_id || "未设置"}
                            {selectedAgent.model.api_protocol ? ` · 协议：${selectedAgent.model.api_protocol}` : ""}
                          </div>
                          <div>
                            {selectedAgent.has_api_key
                              ? `私有 Key：${selectedAgent.api_key_masked || "已加密保存"}`
                              : "未保存独立私有 Key（继承租户模型池凭据或未配置）"}
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                            <span>已应用的配置可直接在此验证是否连通。</span>
                            {canManage && (
                              <Button
                                size="xs"
                                variant="outline"
                                loading={testingModel}
                                disabled={savingModel || testingModel}
                                onClick={() => void handleTestModel()}
                              >
                                <Activity className="h-3 w-3" /> 测试连通性
                              </Button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                    {!canManage && (
                      <p className="text-[11px] text-amber-700">
                        仅 Agent 拥有者或管理员可配置模型，当前账号为只读查看。
                      </p>
                    )}
                    {modelError && (
                      <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-2 text-xs text-red-700">
                        {modelError}
                      </p>
                    )}
                  </div>
                </Card>

                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <div className="flex items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
                        <Sparkles className="h-4 w-4 text-blue-600" /> 通道
                      </h3>
                      <p className="mt-0.5 text-[11px] text-slate-500">
                        通过下拉菜单切换平台，配置后即可在聊天软件中对话。
                      </p>
                    </div>
                    <Badge tone={selectedChannel === "feishu" ? feishuDisplay.tone : selectedChannel === "email" ? "blue" : "gray"}>
                      {selectedChannel === "feishu"
                        ? feishuDisplay.label
                        : selectedChannel === "email"
                          ? "可配通知推送"
                          : channelList.find((item) => item.platform === selectedChannel)?.statusText || "暂未接入"}
                    </Badge>
                  </div>

                  {boundChannels.length > 1 && (
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] font-semibold text-slate-400">已接入通道</span>
                      {boundChannels.map((channel) => {
                        const isFeishu = ["feishu", "feishu_group", "feishu_bot"].includes(channel.platform);
                        const platform = isFeishu ? "feishu" : channel.platform;
                        return (
                          <button
                            key={channel.id}
                            type="button"
                            onClick={() => setSelectedChannel(platform)}
                            className={cn(
                              "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition",
                              selectedChannel === platform
                                ? "border-blue-300 bg-blue-50 text-blue-700"
                                : "border-slate-200 bg-white text-slate-600 hover:border-blue-200",
                            )}
                          >
                            <span
                              className={cn(
                                "h-1.5 w-1.5 rounded-full",
                                channel.status === "connected" ? "bg-emerald-500" : "bg-amber-500",
                              )}
                            />
                            {channel.account_label ||
                              channel.external_app_id ||
                              (isFeishu ? "飞书机器人" : channel.platform)}
                          </button>
                        );
                      })}
                    </div>
                  )}

                  <Select
                    aria-label="选择通道平台"
                    className="ui-input-sm"
                    value={selectedChannel}
                    onChange={(event) => setSelectedChannel(event.target.value)}
                  >
                    <optgroup label="常用通道">
                      {primaryChannels.map((option) => (
                        <option key={option.platform} value={option.platform}>
                          {option.label}（
                          {option.platform === "feishu" && feishuAvailable
                            ? "已开通·可扫码"
                            : option.platform === "email"
                              ? "可配通知"
                              : "待开通"}
                          ）
                        </option>
                      ))}
                    </optgroup>
                    <optgroup label="后续规划（敬请期待）">
                      {comingSoonChannels.map((option) => (
                        <option key={option.platform} value={option.platform}>
                          {option.label}
                        </option>
                      ))}
                    </optgroup>
                  </Select>

                  {selectedChannel === "feishu" ? (
                    <div
                      className={cn(
                        "rounded-xl border p-3",
                        feishuBound
                          ? "border-emerald-200 bg-gradient-to-br from-emerald-50/90 via-white to-white"
                          : "border-slate-200 bg-slate-50",
                      )}
                    >
                      {feishuBound ? (
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex min-w-0 items-start gap-2.5">
                            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-emerald-600 text-white shadow-sm shadow-emerald-900/20">
                              <Bot className="h-4 w-4" />
                            </span>
                            <div className="min-w-0">
                              <p className="text-[11px] font-semibold text-emerald-700">当前绑定机器人</p>
                              <p className="mt-0.5 truncate text-sm font-bold text-slate-900">
                                {feishuChannel!.account_label || feishuChannel!.external_app_id || "飞书机器人"}
                              </p>
                              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">
                                {feishuChannel!.external_app_id || "未返回 App ID"}
                              </p>
                            </div>
                          </div>
                          <Badge tone={feishuDisplay.tone}>{feishuDisplay.label}</Badge>
                        </div>
                      ) : (
                        <div className="space-y-2.5">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div>
                              <div className="text-sm font-semibold text-slate-900">飞书机器人（群聊天窗口 · 可选）</div>
                              <div className="mt-0.5 text-[11px] text-slate-500">
                                {!feishuAvailable
                                  ? "未配置飞书：需在服务端 .env 填写 32 位以上 HERMES_FEISHU_KEY 并启动 hermes-feishu 服务；也可先用外部接入 (MCP)。"
                                  : "每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。"}
                              </div>
                            </div>
                            {!feishuAvailable && <Badge tone="gray">未配置飞书</Badge>}
                          </div>
                          {!feishuAvailable && (
                            <div className="flex flex-wrap gap-1.5">
                              <Button size="xs" variant="primary-soft" onClick={() => setFeishuGuideOpen(true)}>
                                查看开通说明
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => setActiveTab("external")}>
                                改用外部接入 (MCP) <ArrowRight className="h-3 w-3" />
                              </Button>
                              <Button size="xs" variant="outline" onClick={() => setNotifyModalOpen(true)}>
                                配置通知推送
                              </Button>
                            </div>
                          )}
                        </div>
                      )}
                      {feishuBound && (
                        <p className="mt-2 text-[11px] text-slate-500">
                          每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。
                        </p>
                      )}
                      {feishuBound && feishuChannel!.last_error && (
                        <p className="mt-2 rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-700">
                          最近错误：{feishuChannel!.last_error}
                        </p>
                      )}
                      {feishuAvailable && (
                        <div className="mt-2.5 flex flex-wrap gap-1.5">
                          <Button
                            size="xs"
                            onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "scan" })}
                          >
                            扫码新建
                          </Button>
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "manual" })}
                          >
                            关联已有机器人
                          </Button>
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "chats" })}
                          >
                            已接入群列表
                          </Button>
                        </div>
                      )}
                      {!feishuBound && feishuAvailable && (
                        <p className="mt-2 text-[11px] text-slate-500">
                          尚未绑定机器人：可扫码新建一个飞书机器人，或关联已有应用机器人。
                        </p>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-2.5 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                      <p>
                        {selectedChannel === "wecom" &&
                          "企业微信：全局机器人通道待管理员开通；也可先通过外部 Hermes / Muse (MCP) 接入。"}
                        {selectedChannel === "weixin" &&
                          "个人微信（非企业账号，可选）：仅用于个人微信号接收消息，需管理员先开通对应通道服务；也可使用外部 MCP 客户端桥接。"}
                        {selectedChannel === "email" &&
                          "邮箱：可直接前往「分配与通知」绑定个人/企业邮箱 SMTP 接收主动简报与提醒；全局企业邮件通道待管理员开通。"}
                        {["qq", "dingtalk", "yuanbao"].includes(selectedChannel) &&
                          "该平台敬请期待，后续版本将直接在此下拉菜单中开放配置；目前可通过外部接入 (MCP) 桥接。"}
                      </p>
                      <div className="flex flex-wrap gap-1.5">
                        {selectedChannel === "email" && (
                          <Button size="xs" variant="primary-soft" onClick={() => setNotifyModalOpen(true)}>
                            配置邮箱通知
                          </Button>
                        )}
                        {["wecom", "weixin"].includes(selectedChannel) && (
                          <Button size="xs" variant="primary-soft" onClick={() => setFeishuGuideOpen(true)}>
                            查看开通说明
                          </Button>
                        )}
                        <Button size="xs" variant="outline" onClick={() => setActiveTab("external")}>
                          前往外部接入 (MCP) <ArrowRight className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>
                  )}

                  <div className="mt-auto flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2 text-[11px] leading-5 text-slate-500">
                    <span>群↔抽屉白名单、唯一主播报者与投递日志在「管理后台 → 通道配置」管理；群聊不会读取任何人的个人私有抽屉。</span>
                    {(onOpenChannelsAdmin || onOpenDeliveryAdmin) && (
                      <div className="flex shrink-0 flex-wrap gap-1.5">
                        {onOpenChannelsAdmin && (
                          <Button size="xs" variant="outline" onClick={onOpenChannelsAdmin}>
                            前往通道配置 <ArrowRight className="h-3 w-3" />
                          </Button>
                        )}
                        {onOpenDeliveryAdmin && (
                          <Button size="xs" variant="outline" onClick={onOpenDeliveryAdmin}>
                            查看投递日志
                          </Button>
                        )}
                      </div>
                    )}
                  </div>
                </Card>
              </div>
            )}

            {activeTab === "permissions" && (
              <Card className="space-y-3 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-[15px] font-bold text-slate-900">【{selectedAgent.name}】可以做什么</h3>
                    <p className="mt-0.5 text-xs text-slate-500">
                      以下勾选仅作用于当前选中的【{selectedAgent.name}】。勾选并点击确认后才生效；未勾选的一律关闭。
                    </p>
                  </div>
                  <Badge tone={enabledCount > 0 ? "green" : "gray"}>已启用 {enabledCount} 项能力</Badge>
                </div>
                <div className="grid gap-2.5 sm:grid-cols-2">
                  {SCENARIO_CARDS.filter(card => !card.feature || capabilities?.assistant_features?.[card.feature]).map((card) => {
                    const checked = selectedScenarios.includes(card.id);
                    return (
                      <label
                        key={card.id}
                        className={cn(
                          "flex cursor-pointer gap-2.5 rounded-xl border p-3 transition",
                          checked ? "border-blue-400 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-300",
                          (!canManage || savingGrants) && "cursor-not-allowed opacity-70",
                        )}
                      >
                        <input
                          type="checkbox"
                          className="mt-0.5"
                          checked={checked}
                          onChange={(event) => toggleScenario(card.id, event.target.checked)}
                          disabled={!canManage || savingGrants}
                        />
                        <span className="min-w-0">
                          <span className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-slate-900">
                            {card.title} <span className="text-[11px] font-normal text-slate-500">{card.hint}</span>
                            {scenarioPartial(card.id, selectedAgent.delegation_grants) && (
                              <Badge tone="amber">部分已开启</Badge>
                            )}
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
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      不勾选表示不额外限定抽屉，但仍受你本人的实时抽屉权限约束；被踢出抽屉后权限立即失效。
                    </p>
                    <div className="mt-2 max-h-36 space-y-0.5 overflow-auto rounded-lg border border-slate-100 p-1.5">
                      {accessibleDrawers.length === 0 ? (
                        <p className="text-xs text-slate-500">暂无可选抽屉</p>
                      ) : (
                        accessibleDrawers.map((drawer) => (
                          <label
                            key={drawer.id}
                            className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                          >
                            <input
                              type="checkbox"
                              checked={scenarioDrawerIds.includes(drawer.id)}
                              onChange={(event) => toggleDrawerId(drawer.id, event.target.checked)}
                              disabled={!canManage || savingGrants}
                            />
                            <span className="truncate">{drawer.name}</span>
                            <span className="ml-auto shrink-0 text-[10px] text-slate-400">{drawerTypeLabel(drawer.drawer_type)}</span>
                          </label>
                        ))
                      )}
                    </div>
                    {discoverableDrawers.length > 0 && (
                      <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50/70 p-2">
                        <p className="text-[11px] font-medium text-amber-900">未加入的抽屉（需先申请通过才可勾选）</p>
                        <div className="mt-1 space-y-1">
                          {discoverableDrawers.map((drawer) => (
                            <div key={drawer.id} className="flex items-center justify-between gap-2 text-xs text-amber-900">
                              <span className="truncate">{drawer.name}</span>
                              {onApplyDrawer && (
                                <Button size="xs" variant="outline" onClick={() => onApplyDrawer(drawer)}>
                                  申请加入
                                </Button>
                              )}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="rounded-xl border border-slate-200 p-3">
                    <div className="text-sm font-semibold text-slate-900">建协同空间划拨上限</div>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      仅勾选「建协同空间」时需要：允许 AI 从你的个人主配额中最多划出的空间（GB）。
                    </p>
                    <div className="mt-2 max-w-xs">
                      <Field label="最大划拨额度（GB）">
                        <Input
                          className="ui-input-sm"
                          type="number"
                          min={0.1}
                          step={0.1}
                          value={maxCarveGb}
                          onChange={(event) => {
                            setCarveTouched(true);
                            setMaxCarveGb(event.target.value);
                          }}
                          disabled={!selectedScenarios.includes("collab") || !canManage || savingGrants}
                        />
                      </Field>
                    </div>
                    <p className="mt-2 text-[11px] text-slate-500">
                      当前角色：{roleLabel(currentUser.global_role)} · 授权写入后会记录 Web 确认时间，AI
                      只能使用你本人拥有的权限。
                    </p>
                  </div>
                </div>
                {!canManage && (
                  <p className="text-[11px] text-amber-700">
                    仅助手拥有者或管理员可修改白话授权；如为他人共享助手，请由拥有者本人在 Web 页面确认。
                  </p>
                )}
                {grantError && (
                  <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-2 text-xs text-red-700">
                    {grantError}
                  </p>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <Button
                    size="md"
                    icon={<ShieldCheck className="h-4 w-4" />}
                    loading={savingGrants}
                    disabled={!canManage}
                    onClick={() => void handleSaveGrants()}
                  >
                    确认授权并生效
                  </Button>
                  <span className="text-[11px] text-slate-500">
                    仅本次显式勾选或调整的授权项会提交确认，未改动的项原样保留；部分已开启不会被自动全选。
                  </span>
                </div>
                <div className="border-t border-slate-200 pt-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[11px] text-slate-500">
                      进阶：上面的 4 张白话卡片和下面的全部细粒度权限控制的是<b>同一把凭证</b>，保存后会自动同步。
                    </p>
                    <Button
                      size="xs"
                      variant="outline"
                      aria-expanded={fineGrainedOpen}
                      icon={
                        fineGrainedOpen ? (
                          <ChevronUp className="h-3.5 w-3.5" />
                        ) : (
                          <ChevronDown className="h-3.5 w-3.5" />
                        )
                      }
                      onClick={() => setFineGrainedOpen((open) => !open)}
                    >
                      {fineGrainedOpen ? "收起细粒度权限" : "展开全部细粒度权限"}
                    </Button>
                  </div>
                  {fineGrainedOpen && (
                    <div className="mt-3">
                      <AgentsConsole
                        token={token}
                        mode="scopes_only"
                        lockedTokenId={selectedAgent.service_agent_token_id}
                        lockedTokenLabel={selectedAgent.name}
                        onGrantsSaved={() => void loadHub(selectedAgent.id, true)}
                      />
                    </div>
                  )}
                </div>
              </Card>
            )}

            {activeTab === "skills" && capabilities?.assistant_features?.skill_install && (
              <SkillLibraryPanel
                token={token}
                currentUser={currentUser}
                agents={agents}
                initialDistillMountId={distillMountId}
                onCloned={() => {
                  setDistillMountId(null);
                  void loadHub(selectedAgent.id, true);
                }}
              />
            )}

            {activeTab === "workstation" && (
              <AgentWorkstationPanel
                token={token}
                mountId={selectedAgent.mount_id}
                currentUser={currentUser}
                accessibleDrawers={accessibleDrawers}
                onBack={() => setActiveTab("overview")}
                onDistill={() => {
                  setDistillMountId(selectedAgent.mount_id);
                  setActiveTab("skills");
                }}
              />
            )}

            {activeTab === "external" && (
              <div className="space-y-3">
                <Card className="border-blue-200 bg-blue-50/40 p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <h3 className="flex items-center gap-2 text-[15px] font-bold text-slate-900">
                        接入我自己的 Hermes / Muse（MCP JSON 片段）<Badge tone="green">后端已就绪</Badge>
                      </h3>
                      <p className="mt-0.5 text-xs text-slate-600">
                        克隆复制思路：Hermes
                        程序、技能与角色模板可以原样复制多份（如项目经理、文档助手）；但每个员工或角色请单独签发一把独立
                        Token，并用自己的记忆目录。
                      </p>
                    </div>
                    <Button
                      size="xs"
                      variant="outline"
                      icon={copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
                      onClick={() => void handleCopyMcp()}
                    >
                      {copied ? "已复制" : "复制 JSON"}
                    </Button>
                  </div>
                  <pre className="mt-2.5 overflow-auto rounded-lg bg-slate-950 p-3 text-xs text-slate-100">
                    {mcpSnippet}
                  </pre>
                </Card>
                <Card className="space-y-3 p-4">
                  <p className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                    不需要在这里再新建【{selectedAgent.name}】。只有在给<b>外部 Hermes / Muse 或克隆出来的新员工助手</b>
                    发独立钥匙时，才在下面生成新 Token。
                  </p>
                  <AgentsConsole token={token} mode="tokens" />
                </Card>
              </div>
            )}

            {activeTab === "advanced" && (
              <div className="space-y-3">
                <Card className="p-4">
                  <details className="group">
                    <summary className="flex cursor-pointer list-none items-center justify-between gap-2 text-sm font-bold text-slate-900">
                      <span className="flex items-center gap-1.5">
                        <Users className="h-4 w-4 text-blue-600" /> 共享此助手给其他同事（可选·仅管理员）
                      </span>
                      <span className="text-[11px] font-normal text-slate-400">
                        {(selectedAgent.assignments || []).length} 人 · 展开设置
                      </span>
                    </summary>
                  <p className="mt-2 text-[11px] text-slate-500">
                    默认仅你自己使用当前助手（{selectedAgent.name}）。只有在你想把这一个助手共享给同事一起用时，才在这里添加人员。
                  </p>
                  {isSuperAdmin && (
                    <div className="mt-3 flex flex-wrap items-end gap-2">
                      <div className="min-w-[200px] flex-1">
                        <Field label="选择员工">
                          <Select
                            className="ui-input-sm"
                            value={assignUserId}
                            onChange={(event) => setAssignUserId(event.target.value)}
                            disabled={assignmentBusy !== null}
                          >
                            <option value="">请选择要分配使用权的员工</option>
                            {assignableUsers.map((item) => (
                              <option key={item.id} value={item.id}>
                                {item.display_name} (@{item.username})
                              </option>
                            ))}
                          </Select>
                        </Field>
                      </div>
                      <div className="w-28">
                        <Field label="角色">
                          <Select
                            className="ui-input-sm"
                            value={assignRole}
                            onChange={(event) => setAssignRole(event.target.value as AgentHubAssignmentRole)}
                            disabled={assignmentBusy !== null}
                          >
                            {ROLE_OPTIONS.map((role) => (
                              <option key={role} value={role}>
                                {ASSIGNMENT_ROLE_LABEL[role]}
                              </option>
                            ))}
                          </Select>
                        </Field>
                      </div>
                      <Button
                        icon={<Plus className="h-4 w-4" />}
                        loading={assignmentBusy === "add"}
                        disabled={!assignUserId || assignmentBusy !== null}
                        onClick={() => void handleAddAssignment()}
                      >
                        分配使用权
                      </Button>
                    </div>
                  )}
                  <div className="mt-3 space-y-1.5">
                    {(selectedAgent.assignments || []).map((assignment) => (
                      <div
                        key={assignment.id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm"
                      >
                        <div>
                          <span className="font-medium text-slate-800">{userLabel(assignment.user_id)}</span>
                          <span className="ml-2 text-xs text-slate-500">
                            {ASSIGNMENT_ROLE_LABEL[assignment.role] || assignment.role}
                          </span>
                        </div>
                        {isSuperAdmin && (
                          <Button
                            size="xs"
                            variant="danger-outline"
                            loading={assignmentBusy === assignment.user_id}
                            disabled={assignmentBusy !== null}
                            onClick={() => void handleRemoveAssignment(assignment.user_id)}
                          >
                            收回
                          </Button>
                        )}
                      </div>
                    ))}
                    {(selectedAgent.assignments || []).length === 0 && (
                      <p className="text-xs text-slate-500">暂无分配记录</p>
                    )}
                  </div>
                  </details>
                </Card>
                <AgentsConsole token={token} mode="notify" />
                {canManage && (
                  <Card className="flex flex-wrap items-center justify-between gap-3 border-red-200 bg-red-50/70 p-3.5">
                    <div className="flex items-start gap-2.5">
                      <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-red-100 text-red-600">
                        <Trash2 className="h-4 w-4" />
                      </span>
                      <div>
                        <h3 className="text-sm font-bold text-red-700">危险操作 · 删除助手</h3>
                        <p className="mt-0.5 text-[11px] text-red-600/90">
                          删除【{selectedAgent.name}】后，其专用 Token
                          立即失效、飞书机器人解绑、群聊与站内入口隐藏；历史审计与文件血缘不会被删除，操作不可恢复。
                        </p>
                      </div>
                    </div>
                    <Button
                      size="xs"
                      variant="danger-outline"
                      icon={<Trash2 className="h-3.5 w-3.5" />}
                      onClick={() => setDeleteOpen(true)}
                    >
                      删除助手
                    </Button>
                  </Card>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {deleteOpen && selectedAgent && (
        <Modal
          onClose={() => {
            if (!deleting) setDeleteOpen(false);
          }}
          label="确认删除助手"
        >
          <div className="space-y-4 p-5">
            <div className="flex items-start gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-100 text-red-600">
                <AlertTriangle className="h-5 w-5" />
              </span>
              <div>
                <h3 className="text-base font-bold text-slate-900">确认删除【{selectedAgent.name}】？</h3>
                <p className="mt-1 text-sm text-slate-600">
                  此操作不可恢复：该助手的专用 Token
                  会立即吊销，飞书绑定与已有群聊入口会失效。不可篡改的审计日志与文件血缘会继续保留。
                </p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={deleting} onClick={() => setDeleteOpen(false)}>
                取消
              </Button>
              <Button
                variant="danger"
                loading={deleting}
                icon={<Trash2 className="h-4 w-4" />}
                onClick={() => void handleDeleteAgent()}
              >
                确认删除
              </Button>
            </div>
          </div>
        </Modal>
      )}

      {feishuGuideOpen && (
        <FeishuSetupModal
          onClose={() => setFeishuGuideOpen(false)}
          onUseExternal={() => setActiveTab("external")}
          onOpenChannelsAdmin={onOpenChannelsAdmin}
        />
      )}

      {notifyModalOpen && <NotificationPrefsModal token={token} onClose={() => setNotifyModalOpen(false)} />}

      {feishuTarget && feishuAgent && (
        <AgentFeishuModal
          token={token}
          agent={feishuAgent}
          initialMode={feishuTarget.mode}
          onClose={() => setFeishuTarget(null)}
          onChanged={() => loadHub(feishuAgent.id, true)}
          onConfigureGroup={currentUser.global_role === "super_admin" ? onConfigureGroup : undefined}
          onOpenChannelsAdmin={onOpenChannelsAdmin}
        />
      )}

      {wizardOpen && (
        <AgentWizardModal
          token={token}
          currentUser={currentUser}
          accessibleDrawers={accessibleDrawers}
          discoverableDrawers={discoverableDrawers}
          providers={providers}
          myModels={myModels}
          presets={presets}
          capabilities={capabilities}
          onClose={() => setWizardOpen(false)}
          onCreated={handleWizardCreated}
          onMyModelsChanged={reloadMyModels}
          onGoChat={handleWizardGoChat}
          onGoChannel={handleWizardGoChannel}
          onOpenModelsAdmin={onOpenModelsAdmin}
          onOpenChannelsAdmin={onOpenChannelsAdmin}
          onApplyDrawer={onApplyDrawer}
        />
      )}
    </div>
  );
}
