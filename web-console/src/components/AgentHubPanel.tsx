"use client";
import React, { useCallback, useEffect, useState } from "react";
import {
  Activity, AlertTriangle, ArrowRight, Check, CheckCircle2, ChevronDown, ChevronRight, ChevronUp, Copy,
  KeyRound, Link2, MoreHorizontal, PanelLeft, Plus, RefreshCw, Save, ShieldCheck, Sparkles, Trash2, Users, XCircle,
} from "lucide-react";
import { AgentsConsole } from "@/components/AgentsConsole";
import { AgentWorkstationPanel } from "@/components/AgentWorkstationPanel";
import { AgentFeishuModal, type AgentFeishuMode } from "@/components/AgentFeishuModal";
import { FeishuSetupModal } from "@/components/AgentHubModals";
import { AgentWizardModal } from "@/components/AgentWizardModal";
import {
  SCENARIO_CARDS, activeModelDisplay, buildAgentModelUpdate, buildMcpSnippet, buildScenarioGrantUpdates,
  canManageDelegation, channelOptions, drawerIdsFromGrants, enabledGrantScopes, feishuChannelDisplay,
  findFeishuChannel, findWeixinChannel, isModelFormDirty, modelFormFromAgent, modelSourceLabel, rolePreset,
  scenarioPartial, scenarioScopes, selectedScenariosFromGrants, weixinChannelDisplay, type ModelFormState,
} from "@/components/agentHubLogic";
import {
  AiMark, Badge, Button, Card, CloseButton, Field, InfoTip, Input, Modal, Select, Skeleton, Switch, cn, copyToClipboard, useToast,
  type IconType,
} from "@/components/ui";
import { api } from "@/lib/api";
import { drawerTypeLabel, roleLabel } from "@/lib/displayLabels";
import type {
  AgentHubAssignmentRole, AgentHubItem, AiModelProvider, Drawer, FeishuChat, ModelPreset,
  SystemCapabilities, User, UserModelProfile,
} from "@/lib/types";
interface AgentHubPanelProps {
  token: string; currentUser: User; users?: User[]; accessibleDrawers?: Drawer[]; discoverableDrawers?: Drawer[];
  focusTab?: { tab: HubTab; nonce: number } | null; onOpenChat?: () => void; onConfigureGroup?: (chat: FeishuChat, mountId: string) => void;
  onOpenModelsAdmin?: () => void; onOpenChannelsAdmin?: () => void; onOpenDeliveryAdmin?: () => void; onApplyDrawer?: (drawer: Drawer) => void;
  onOpenSettingsNotifications?: () => void; onOpenMobileNav?: () => void;
}
type HubTab = "overview" | "permissions" | "workstation" | "external" | "advanced";
const ROLE_OPTIONS: AgentHubAssignmentRole[] = ["member", "owner", "admin"];
const ASSIGNMENT_ROLE_LABEL: Record<string, string> = { member: "成员", owner: "拥有者", admin: "管理员" };
const MODE_BTN = "rounded-full border px-3 py-1 text-[11px] font-semibold transition disabled:opacity-60";
const MODE_ON = "border-[#0071e3]/40 bg-[#0071e3]/[0.07] text-[#0062c4]";
const MODE_OFF = "border-black/[0.08] bg-white text-slate-600 hover:border-black/[0.16]";
const ICON = { className: "h-4 w-4", strokeWidth: 1.75 } as const;
const ICON_SM = { className: "h-3.5 w-3.5", strokeWidth: 1.75 } as const;
const ICON_XS = { className: "h-3 w-3", strokeWidth: 1.75 } as const;
const CHANNEL_NOTES: Record<string, string> = {
  wecom: "企业微信（Hermes Labs 插件）：后续通过公司 hermes-agent 接入扫码绑定；也可以先用外部工具连接。",
  weixin: "个人微信（官方 weixin 插件 · 腾讯 iLink Bot API）：由公司 hermes-agent 统一托管，支持个人微信扫码登录与私聊；也可以先用外部工具连接。",
  email: "邮箱：前往「设置 → 通知」添加收发邮箱，接收主动简报与提醒。",
  qq: "QQ（官方 qqbot 插件）：支持扫码配置，后续通过公司 hermes-agent 开放；当前可以先用外部工具连接。",
  dingtalk: "钉钉（Hermes Labs 插件）：支持扫码注册，后续通过公司 hermes-agent 开放；当前可以先用外部工具连接。",
  yuanbao: "元宝（Hermes Labs 插件）：后续通过公司 hermes-agent 开放；当前可以先用外部工具连接。",
};
const isConnected = (agent: AgentHubItem) =>
  [...(agent.channels || []), ...(agent.channel_accounts || [])].some((channel) => channel.status === "connected");
function CardHead({ icon: Icon, title, desc, right }: { icon: IconType; title: string; desc: string; right?: React.ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-2">
      <h3 className="ui-title flex items-center gap-1.5 whitespace-nowrap">
        <Icon {...ICON} className="h-4 w-4 text-[#0071e3]" /> {title}
        <InfoTip label={desc}>{desc}</InfoTip>
      </h3>
      {right}
    </div>
  );
}
function TextField({ label, small = true, ...rest }: { label: React.ReactNode; small?: boolean } & React.ComponentProps<typeof Input>) {
  return (
    <Field label={label}>
      <Input className={small ? "ui-input-sm" : undefined} {...rest} />
    </Field>
  );
}
function SelectField({ label, small = true, children, ...rest }: { label: React.ReactNode; small?: boolean; children?: React.ReactNode } & React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <Field label={label}>
      <Select className={small ? "ui-input-sm" : undefined} {...rest}>{children}</Select>
    </Field>
  );
}
function CheckRow({ checked, onChange, disabled, className, children }: { checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; className?: string; children: React.ReactNode }) {
  return (
    <label className={cn("flex cursor-pointer items-start gap-2 text-xs text-slate-700", className)}>
      <input type="checkbox" className="mt-0.5 accent-[#0071e3]" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <span>{children}</span>
    </label>
  );
}
export function AgentHubPanel({
  token, currentUser, users = [], accessibleDrawers = [], discoverableDrawers = [], focusTab = null,
  onOpenChat, onConfigureGroup, onOpenModelsAdmin, onOpenChannelsAdmin, onOpenDeliveryAdmin, onApplyDrawer, onOpenSettingsNotifications, onOpenMobileNav,
}: AgentHubPanelProps) {
  const toast = useToast();
  const [agents, setAgents] = useState<AgentHubItem[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true); const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState(""); const [activeTab, setActiveTab] = useState<HubTab>("overview");
  const [capabilities, setCapabilities] = useState<SystemCapabilities | null>(null);
  const [providers, setProviders] = useState<AiModelProvider[]>([]); const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [myModels, setMyModels] = useState<UserModelProfile[]>([]);
  const [editingProfileId, setEditingProfileId] = useState<string | null>(null);
  const [customProfileName, setCustomProfileName] = useState(""); const [saveToMyModels, setSaveToMyModels] = useState(true);
  const [deletingProfileId, setDeletingProfileId] = useState<string | null>(null);
  const [feishuTarget, setFeishuTarget] = useState<{ agentId: string; mode: AgentFeishuMode; platform?: "feishu" | "weixin" } | null>(null);
  const [feishuGuideOpen, setFeishuGuideOpen] = useState(false);
  const [modelForm, setModelForm] = useState<ModelFormState>(() => modelFormFromAgent(null));
  const [customOpen, setCustomOpen] = useState(false); const [activeModelDetailOpen, setActiveModelDetailOpen] = useState(false);
  const [selectedChannel, setSelectedChannel] = useState("feishu");
  const [expandedChannelId, setExpandedChannelId] = useState<string | null>(null);
  const [modelError, setModelError] = useState(""); const [modelProbe, setModelProbe] = useState<{ status: string; message: string } | null>(null);
  const [testingModel, setTestingModel] = useState(false); const [savingModel, setSavingModel] = useState(false);
  const [selectedScenarios, setSelectedScenarios] = useState<string[]>([]); const [changedScenarios, setChangedScenarios] = useState<string[]>([]);
  const [scenarioDrawerIds, setScenarioDrawerIds] = useState<string[]>([]); const [drawerTouched, setDrawerTouched] = useState(false);
  const [maxCarveGb, setMaxCarveGb] = useState("1"); const [carveTouched, setCarveTouched] = useState(false);
  const [grantError, setGrantError] = useState(""); const [savingGrants, setSavingGrants] = useState(false);
  const [fineGrainedOpen, setFineGrainedOpen] = useState(false);
  const [origin, setOrigin] = useState(""); const [copied, setCopied] = useState(false);
  const [assignUserId, setAssignUserId] = useState(""); const [assignRole, setAssignRole] = useState<AgentHubAssignmentRole>("member");
  const [assignmentBusy, setAssignmentBusy] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false); const [deleteOpen, setDeleteOpen] = useState(false); const [deleting, setDeleting] = useState(false);
  const loadHub = useCallback(async (preferId?: string | null, silent = false): Promise<void> => {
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
  }, [token, toast]);
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    api.listAgentHub(token)
      .then((rows) => {
        if (cancelled) return;
        setAgents(rows);
        setSelectedId((current) => (current && rows.some((agent) => agent.id === current) ? current : (rows[0]?.id ?? null)));
        setLoadError("");
      })
      .catch((err) => { if (!cancelled) setLoadError((err as Error).message || "加载助手列表失败"); })
      .finally(() => { if (!cancelled) setLoading(false); });
    const fillRows = <T,>(request: Promise<T[]>, apply: (rows: T[]) => void) => {
      request.then((rows) => { if (!cancelled) apply(Array.isArray(rows) ? rows : []); }).catch(() => {});
    };
    api.systemCapabilities(token).then((data) => { if (!cancelled) setCapabilities(data); }).catch(() => {});
    fillRows(api.listModelProviders(token), setProviders);
    fillRows(api.listMyModels(token), setMyModels);
    fillRows(api.modelPresets(token), setPresets);
    return () => { cancelled = true; };
  }, [token]);
  useEffect(() => { setOrigin(window.location.origin); }, []);
  useEffect(() => { if (focusTab?.tab) setActiveTab(focusTab.tab); }, [focusTab?.nonce, focusTab?.tab]);
  const selectedAgent = agents.find((agent) => agent.id === selectedId) || agents[0] || null;
  const grantsKey = JSON.stringify(selectedAgent?.delegation_grants || []);
  const agentId = selectedAgent?.id;
  const selectedName = selectedAgent?.name;
  useEffect(() => {
    const form = modelFormFromAgent(selectedAgent);
    setModelForm(form); setCustomOpen(form.mode === "custom"); setEditingProfileId(null); setCustomProfileName("");
    setModelError(""); setModelProbe(null);
    const grants = selectedAgent?.delegation_grants || [];
    setSelectedScenarios(selectedScenariosFromGrants(grants));
    setChangedScenarios([]);
    let carve = "1";
    for (const grant of grants) {
      const max = grant.constraint_json?.max_carve_bytes;
      if (grant.scope_key === "drawer:create_collab" && typeof max === "number" && max > 0) carve = String(Math.round((max / 1024 ** 3) * 100) / 100);
    }
    setScenarioDrawerIds(drawerIdsFromGrants(grants)); setDrawerTouched(false);
    setMaxCarveGb(carve); setCarveTouched(false); setGrantError("");
    setAssignUserId(""); setAssignmentBusy(null); setDeleteOpen(false);
  }, [agentId, grantsKey]);
  const canManage = canManageDelegation(selectedAgent, currentUser.id, currentUser.global_role);
  const isSuperAdmin = currentUser.global_role === "super_admin";
  const textProviders = providers.filter((provider) => provider.capability_slot === "text_llm");
  const selectedProviderMissing =
    !!modelForm.provider_id && !modelForm.provider_id.startsWith("my:") &&
    !textProviders.some((provider) => provider.id === modelForm.provider_id);
  const selectedPersonalMissing =
    modelForm.provider_id.startsWith("my:") && !myModels.some((item) => item.id === modelForm.provider_id.slice(3));
  const reloadMyModels = useCallback(async () => {
    try {
      const rows = await api.listMyModels(token);
      setMyModels(Array.isArray(rows) ? rows : []);
    } catch {
      /* ignore transient refresh failure */
    }
  }, [token]);
  const feishuDisplay = feishuChannelDisplay(selectedAgent, capabilities);
  const weixinDisplay = weixinChannelDisplay(selectedAgent, capabilities);
  const feishuAvailable = capabilities?.feishu_bot_qr_enabled === true;
  const feishuChannel = findFeishuChannel(selectedAgent);
  const weixinChannel = findWeixinChannel(selectedAgent);
  const boundChannels = [...(selectedAgent?.channels || []), ...(selectedAgent?.channel_accounts || [])].filter(
    (channel, index, list) => channel.status !== "unconfigured" && list.findIndex((item) => item.id === channel.id) === index,
  );
  const feishuBound = feishuAvailable && !!feishuChannel && feishuChannel.status !== "unconfigured";
  const weixinBound = feishuAvailable && !!weixinChannel && weixinChannel.status !== "unconfigured";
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
  const openCustomModel = () => { patchModel({ mode: "custom" }); setCustomOpen(true); };
  const activeModel = activeModelDisplay(selectedAgent?.model);
  const modelDirty = isModelFormDirty(modelForm, selectedAgent);
  const primaryChannels = channelList.filter((item) => item.state !== "coming_soon");
  const comingSoonChannels = channelList.filter((item) => item.state === "coming_soon");
  const modelLocked = !canManage || savingModel;
  const grantLocked = !canManage || savingGrants;
  const channelStateLabel = (platform: string) =>
    platform === "feishu" ? (feishuBound ? "已接入" : feishuAvailable ? "已开通·可扫码" : "待开通")
    : platform === "weixin" ? (weixinBound ? "已接入" : feishuAvailable ? "已开通·可扫码" : "待开通")
    : platform === "email" ? "可配通知" : "待开通";
  const channelBadge = selectedChannel === "feishu"
    ? { tone: feishuDisplay.tone, label: feishuDisplay.label }
    : selectedChannel === "weixin"
      ? (weixinBound ? { tone: weixinDisplay.tone, label: weixinDisplay.label } : feishuAvailable ? { tone: "blue", label: "可扫码接入" } : { tone: "gray", label: "待管理员开通" })
      : selectedChannel === "email"
        ? { tone: "blue", label: "可配通知推送" }
        : { tone: "gray", label: channelList.find((item) => item.platform === selectedChannel)?.statusText || "暂未接入" };
  const handleTestModel = async () => {
    if (!selectedAgent || testingModel || savingModel) return;
    const built = buildAgentModelUpdate(modelForm);
    if (!built.ok || !built.payload) { setModelError(built.error || "模型配置不合法"); return; }
    setTestingModel(true); setModelError(""); setModelProbe(null);
    try {
      const result = modelForm.mode === "custom" && editingProfileId
        ? await api.testMyModel(token, {
            profile_id: editingProfileId, base_url: modelForm.base_url.trim(), model_id: modelForm.model_id.trim(),
            api_protocol: modelForm.api_protocol,
            ...(modelForm.api_key.trim() && !modelForm.api_key.includes("****") ? { api_key: modelForm.api_key.trim() } : {}),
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
    if (!built.ok || !built.payload) { setModelError(built.error || "模型配置不合法"); return; }
    setSavingModel(true); setModelError("");
    try {
      let applyPayload = built.payload;
      if (modelForm.mode === "custom" && saveToMyModels) {
        const override = built.payload.model_override_json || {};
        const profileWrite = {
          name: (customProfileName.trim() || modelForm.model_id.trim()).slice(0, 120),
          base_url: modelForm.base_url.trim(), model_id: modelForm.model_id.trim(), api_protocol: modelForm.api_protocol,
          ...(built.payload.api_key ? { api_key: built.payload.api_key } : {}),
          ...(built.payload.clear_api_key ? { clear_api_key: true } : {}),
          temperature: typeof override.temperature === "number" ? override.temperature : null,
          max_tokens: typeof override.max_tokens === "number" ? override.max_tokens : null,
        };
        const savedProfile = editingProfileId
          ? await api.updateMyModel(token, editingProfileId, profileWrite)
          : await api.createMyModel(token, profileWrite);
        setEditingProfileId(null); setCustomProfileName("");
        await reloadMyModels();
        applyPayload = { model_provider_id: null, personal_model_id: savedProfile.id };
      }
      const updated = await api.updateAgentHubModel(token, selectedAgent.mount_id, applyPayload);
      setAgents((prev) => prev.map((agent) => (agent.id === updated.id ? updated : agent)));
      setSelectedId(updated.id);
      const nextForm = modelFormFromAgent(updated);
      setModelForm(nextForm); setCustomOpen(nextForm.mode === "custom");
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
    setEditingProfileId(profile.id); setCustomProfileName(profile.name); setSaveToMyModels(true); setCustomOpen(true);
    patchModel({
      mode: "custom", base_url: profile.base_url, model_id: profile.model_id, api_protocol: profile.api_protocol,
      api_key: "", clear_api_key: false,
      temperature: profile.temperature == null ? "" : String(profile.temperature),
      max_tokens: profile.max_tokens == null ? "" : String(profile.max_tokens),
    });
  };
  const handleStartNewMyModel = () => {
    setEditingProfileId(null); setCustomProfileName(""); setSaveToMyModels(true); setCustomOpen(true);
    patchModel({ mode: "custom", base_url: "", model_id: "", api_protocol: "openai_chat", api_key: "", clear_api_key: false, temperature: "", max_tokens: "", });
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
      selected: selectedScenarios, drawerIds: scenarioDrawerIds, maxCarveBytes: hasCollab ? maxCarveBytes : null,
      existingGrants, changedScenarios,
      drawerScopeKeys: drawerTouched ? scenarioScopes(selectedScenarios).filter((scope) => scope !== "drawer:create_collab") : undefined,
      carveChanged: carveTouched,
    });
    setGrantError("");
    if (updates.length === 0) { toast.info("授权配置未发生变化"); return; }
    setSavingGrants(true);
    try {
      await api.updateTokenDelegations(
        token, selectedAgent.service_agent_token_id,
        updates.map((grant) => ({ scope_key: grant.scope_key, is_enabled: grant.is_enabled, constraint_json: grant.constraint_json, require_passphrase: grant.require_passphrase, })),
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
    toast.success("已复制配置文件");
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
    { id: "permissions", label: "它能做什么" },
    { id: "workstation", label: "记忆与自动化" },
  ];
  const scenarioCards = SCENARIO_CARDS.filter((card) => !card.feature || capabilities?.assistant_features?.[card.feature]);
  return (
    <div className="ui-fade-in flex min-h-0 flex-col gap-3 lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]">
      <div className="ui-page-head shrink-0">
        <div className="flex min-w-0 items-center gap-1.5">
          <h2 className="whitespace-nowrap">我的助手</h2>
          <InfoTip label="管理你的助手与接入渠道。">管理你的助手与接入渠道。</InfoTip>
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {onOpenMobileNav && <button type="button" aria-label="打开功能导航" title="功能导航" onClick={onOpenMobileNav} className="ui-icon-btn h-8 w-8 lg:hidden"><PanelLeft className="h-4 w-4" strokeWidth={1.75} /></button>}
          <button type="button" aria-label="刷新助手" title="刷新" onClick={() => void loadHub()} disabled={refreshing} className="ui-icon-btn h-8 w-8 disabled:opacity-40">
            <RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} strokeWidth={1.75} />
          </button>
          {(loading || agents.length > 0) && (
            <Button size="xs" icon={<Plus {...ICON_SM} />} onClick={openWizard}>新建助手</Button>
          )}
        </div>
      </div>
      {(loading || agents.length > 0) && (
        <div className="flex shrink-0 gap-2 overflow-x-auto pb-0.5">
          {loading
            ? [0, 1, 2].map((key) => <Skeleton key={key} className="h-12 w-[148px] shrink-0 rounded-xl" />)
            : agents.map((agent) => {
                const active = selectedAgent?.id === agent.id;
                const preset = rolePreset(agent.persona?.role_preset || "default");
                const connected = isConnected(agent);
                return (
                  <button key={agent.id} type="button" aria-pressed={active} title={`切换到【${agent.name}】`} onClick={() => setSelectedId(agent.id)}
                    className={cn("flex shrink-0 items-center gap-2 rounded-2xl border px-2.5 py-1.5 text-left transition",
                      active ? "border-[#0071e3]/40 bg-[#0071e3]/[0.07]" : "border-black/[0.06] bg-white hover:border-black/[0.14]")}>
                    <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-xs font-bold text-white", active ? "bg-[#0071e3]" : "bg-slate-900")}>
                      {(agent.name || preset.label).slice(0, 1)}
                    </span>
                    <span className="min-w-0">
                      <span className="block max-w-[132px] truncate text-xs font-semibold text-slate-900">{agent.name}</span>
                      <span className="mt-0.5 block truncate text-[11px] text-slate-500">
                        {preset.label} · <span className={connected ? "text-emerald-600" : "text-slate-500"}>{connected ? "已接入通道" : "未接入通道"}</span>
                      </span>
                    </span>
                  </button>
                );
              })}
        </div>
      )}
      {loading ? (
        <Card className="space-y-3 p-4">
          <Skeleton className="h-7 w-1/3" /><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" />
        </Card>
      ) : loadError && agents.length === 0 ? (
        <Card className="space-y-3 p-4">
          <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{loadError}</p>
          <Button onClick={() => void loadHub()}>重试加载</Button>
        </Card>
      ) : !selectedAgent ? (
        <div className="flex min-h-0 flex-1 flex-col items-center justify-center px-4 pb-10 text-center">
          <span className="flex h-12 w-12 items-center justify-center rounded-full border border-black/[0.06] bg-white text-[#1d1d1f] shadow-[var(--shadow-card)]">
            <AiMark className="h-5 w-5" />
          </span>
          <p className="mt-4 text-[17px] font-semibold tracking-tight text-[#111112]">还没有助手</p>
          <p className="mt-1.5 text-[13px] text-[#6e6e73]">创建一个，把日常事务交给它。</p>
          <Button className="mt-5" icon={<Plus {...ICON} />} onClick={openWizard}>新建助手</Button>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
            <div role="tablist" aria-label="助手配置分区" className="ui-tabs">
              {tabs.map((tab) => (
                <button key={tab.id} type="button" role="tab" aria-selected={activeTab === tab.id} onClick={() => setActiveTab(tab.id)} className={cn("ui-tab", activeTab === tab.id && "ui-tab-active")}>
                  {tab.label}
                </button>
              ))}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button size="xs" variant="outline" icon={<Link2 {...ICON_SM} />} onClick={() => setActiveTab("external")}>连接外部工具</Button>
              <Button size="xs" variant="outline" icon={<MoreHorizontal {...ICON_SM} />} onClick={() => setActiveTab("advanced")}>更多</Button>
            </div>
          </div>
          {loadError && <p role="alert" className="rounded-xl bg-red-50 p-2.5 text-xs text-red-700">{loadError}</p>}
          <div className="min-h-0 flex-1 overflow-y-auto pr-0.5">
            {activeTab === "overview" && (
              <div className="grid gap-3 xl:h-full xl:min-h-[390px] xl:grid-cols-2">
                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <CardHead icon={KeyRound} title="模型" desc="直接复用公司默认模型，或给当前助手单独填接口地址和 API Key。" right={<Badge tone={selectedAgent.model.source === "none" ? "gray" : "blue"}>{modelSourceLabel(selectedAgent.model.source)}</Badge>} />
                  <div className="flex flex-wrap gap-1.5">
                    <button type="button" disabled={modelLocked} onClick={() => patchModel({ mode: "pool" })} className={cn(MODE_BTN, modelForm.mode === "pool" ? MODE_ON : MODE_OFF)}>
                      使用公司模型池
                    </button>
                    <button type="button" aria-expanded={customOpen} disabled={modelLocked} onClick={() => (modelForm.mode === "custom" ? setCustomOpen((open) => !open) : openCustomModel())} className={cn(MODE_BTN, "flex items-center gap-1", modelForm.mode === "custom" ? MODE_ON : MODE_OFF)}>
                      独立自定义 Key {customOpen ? <ChevronUp {...ICON_XS} /> : <ChevronDown {...ICON_XS} />}
                    </button>
                  </div>
                  {modelForm.mode === "pool" && (
                    <div className="space-y-2">
                      <Select aria-label="选择公司模型池" className="ui-input-sm" value={modelForm.provider_id} disabled={modelLocked} onChange={(event) => patchModel({ provider_id: event.target.value })}>
                        <optgroup label="公司模型池">
                          <option value="">跟随公司默认模型（无需单独选）</option>
                          {textProviders.map((provider) => <option key={provider.id} value={provider.id}>{provider.display_name} · {provider.model_name}{provider.is_default ? "（租户默认）" : ""}</option>)}
                          {selectedProviderMissing && <option value={modelForm.provider_id}>{selectedAgent.model.display_name || selectedAgent.model.provider_key || "当前绑定模型"}</option>}
                        </optgroup>
                        {(myModels.length > 0 || selectedPersonalMissing) && (
                          <optgroup label="我的自定义模型（可存多个切换）">
                            {myModels.map((profile) => <option key={profile.id} value={`my:${profile.id}`}>{profile.name} · {profile.model_id}{profile.api_key_masked ? ` (${profile.api_key_masked})` : ""}</option>)}
                            {selectedPersonalMissing && <option value={modelForm.provider_id}>{selectedAgent.model.personal_model_name || selectedAgent.model.model_id || "当前自定义模型"}</option>}
                          </optgroup>
                        )}
                      </Select>
                      {myModels.length > 0 && (
                        <p className="text-[11px] text-slate-500">已保存 {myModels.length} 个 · 下拉切换或独立 Key 新增</p>
                      )}
                      {textProviders.length === 0 && myModels.length === 0 && !capabilities?.has_default_text_model && (
                        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-amber-50/70 px-3 py-2 text-[11px] text-amber-800">
                          <span className="flex items-center gap-1.5"><InfoTip label="可前往模型池添加公司默认模型，或改用独立自定义 Key。">公司模型池暂未配置默认文本模型</InfoTip><span>公司模型池暂未配置默认文本模型</span></span>
                          <div className="flex flex-wrap items-center gap-1.5">
                            {onOpenModelsAdmin && <Button size="xs" variant="outline" onClick={onOpenModelsAdmin}>去配置模型池 <ArrowRight {...ICON_XS} /></Button>}
                            {canManage && <Button size="xs" variant="outline" onClick={openCustomModel}>改用独立自定义 Key</Button>}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                  {modelForm.mode === "custom" && customOpen && (
                    <div className="space-y-2.5 border-t border-black/[0.05] pt-3">
                      <div className="flex items-center justify-between gap-2">
                        <span className="ui-group-label">我的自定义模型（{myModels.length}）</span>
                        <Button size="xs" variant="outline" disabled={modelLocked} onClick={handleStartNewMyModel}>
                          <Plus {...ICON_XS} /> 新增模型
                        </Button>
                      </div>
                      {myModels.length === 0 ? (
                        <p className="flex items-center gap-1.5 text-[11px] text-slate-500"><InfoTip label="填写下方地址和 API Key 后点「保存并启用」，即可存入列表并在新建/切换助手时直接选用。">保存后即可复用</InfoTip><span>保存后即可复用</span></p>
                      ) : (
                        <div>
                          {myModels.map((profile) => {
                            const activeProfile = selectedAgent.model.personal_model_id === profile.id;
                            const editing = editingProfileId === profile.id;
                            return (
                              <div key={profile.id} className={cn("ui-row flex flex-wrap items-center justify-between gap-1.5 border-t border-black/[0.05] px-2 py-2 text-[11px] first:border-t-0", editing && "bg-[#0071e3]/[0.06]")}>
                                <div className="min-w-0 flex-1">
                                  <span className="font-semibold text-slate-800">{profile.name}</span>
                                  <span className="ml-1.5 text-slate-500">{profile.model_id}</span>
                                  {profile.api_key_masked && <span className="ml-1.5 font-mono text-[11px] text-slate-500">{profile.api_key_masked}</span>}
                                  {activeProfile && <Badge tone="blue" className="ml-1.5">当前使用</Badge>}
                                </div>
                                <div className="flex items-center gap-1">
                                  <Button size="xs" variant="outline" disabled={modelLocked} onClick={() => { setEditingProfileId(null); patchModel({ mode: "pool", provider_id: `my:${profile.id}` }); }}>选用</Button>
                                  <Button size="xs" variant="ghost" disabled={modelLocked} onClick={() => handleEditMyModel(profile)}>编辑</Button>
                                  <Button size="xs" variant="ghost" disabled={!canManage || deletingProfileId === profile.id} onClick={() => void handleDeleteMyModel(profile)}>删除</Button>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                      <TextField label={editingProfileId ? "编辑自定义模型名称" : "自定义模型名称（保存后便于识别切换）"} value={customProfileName} disabled={modelLocked} onChange={(event) => setCustomProfileName(event.target.value)} placeholder="例如：DeepSeek 个人 Key / Qwen 备用 Key（留空默认用模型名）" />
                      {presets.length > 0 && (
                        <SelectField label="从厂商预设快速填充（可选）" aria-label="模型厂商预设" defaultValue="" disabled={modelLocked}
                          onChange={(event) => {
                            const preset = presets.find((item) => item.id === event.target.value);
                            if (preset) patchModel({ base_url: preset.base_url, model_id: preset.model_id, api_protocol: preset.api_protocol, mode: "custom" });
                          }}>
                          <option value="">选择预设自动填入接口地址与模型名</option>
                          {presets.map((preset) => <option key={preset.id} value={preset.id}>{preset.name}</option>)}
                        </SelectField>
                      )}
                      <TextField label="接口地址 Base URL" value={modelForm.base_url} disabled={modelLocked}
                        onChange={(event) => patchModel({ base_url: event.target.value })} placeholder="https://api.example.com/v1" />
                      <TextField label="模型名称 Model ID" value={modelForm.model_id} disabled={modelLocked} onChange={(event) => patchModel({ model_id: event.target.value })} placeholder="deepseek-chat" />
                      <TextField label="私有 API Key（加密保存，不在页面回显）" type="password" autoComplete="new-password"
                        value={modelForm.api_key} disabled={modelLocked} onChange={(event) => patchModel({ api_key: event.target.value })}
                        placeholder={selectedAgent.api_key_masked ? `已保存 ${selectedAgent.api_key_masked}，留空保持不变` : "输入私有 API Key（租户允许时生效）"} />
                      <CheckRow checked={saveToMyModels} disabled={modelLocked} onChange={setSaveToMyModels}> 同时存入我的模型库 </CheckRow>
                      <details className="border-t border-black/[0.05] pt-2">
                        <summary className="cursor-pointer text-[11px] font-medium text-slate-500"> 高级参数 </summary>
                        <div className="mt-2.5 space-y-2.5">
                          <SelectField label="接口协议" value={modelForm.api_protocol} disabled={modelLocked} onChange={(event) => patchModel({ api_protocol: event.target.value as ModelFormState["api_protocol"] })}>
                            <option value="openai_chat">OpenAI Chat Completions</option>
                            <option value="openai_responses">OpenAI Responses</option>
                          </SelectField>
                          <div className="grid gap-2.5 sm:grid-cols-2">
                            <TextField label="temperature（0–2，可选）" type="number" step="0.1" min={0} max={2} value={modelForm.temperature} disabled={modelLocked} onChange={(event) => patchModel({ temperature: event.target.value })} />
                            <TextField label="max_tokens（可选）" type="number" min={1} max={200000} value={modelForm.max_tokens} disabled={modelLocked} onChange={(event) => patchModel({ max_tokens: event.target.value })} />
                          </div>
                          <CheckRow checked={modelForm.clear_api_key} disabled={modelLocked} onChange={(checked) => patchModel({ clear_api_key: checked })}> 清空已保存 Key </CheckRow>
                        </div>
                      </details>
                    </div>
                  )}
                  {modelProbe && (
                    <div role="status" className={cn("flex items-start gap-2 rounded-xl px-3 py-2 text-xs", modelProbe.status === "ok" ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700")}>
                      {modelProbe.status === "ok" ? <CheckCircle2 {...ICON} className="mt-0.5 h-4 w-4 shrink-0" /> : <XCircle {...ICON} className="mt-0.5 h-4 w-4 shrink-0" />}
                      <span className="break-all">{modelProbe.message}</span>
                    </div>
                  )}
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <Button variant="outline" size="md" icon={<Activity {...ICON} />} loading={testingModel} disabled={!canManage || savingModel} onClick={() => void handleTestModel()}>
                      {testingModel ? "正在检测连通性…" : "测试连通性"}
                    </Button>
                    <Button size="md" icon={<Save {...ICON} />} loading={savingModel} disabled={!canManage || testingModel} onClick={() => void handleSaveModel()}>保存并启用</Button>
                  </div>
                  <div className="mt-auto space-y-2">
                    {modelDirty && canManage && (
                      <p className="rounded-xl bg-amber-50 px-3 py-1.5 text-[11px] text-amber-800">表单有未保存修改：点击「保存并启用」即可将当前配置应用到【{selectedAgent.name}】。</p>
                    )}
                    <div className="border-t border-black/[0.05] pt-1.5">
                      <button type="button" aria-expanded={activeModelDetailOpen} onClick={() => setActiveModelDetailOpen((open) => !open)} className="ui-row flex w-full items-center justify-between gap-2 px-1 py-1.5 text-left text-xs font-medium text-slate-700">
                        <span className="flex min-w-0 items-center gap-1.5 truncate">
                          {activeModelDetailOpen ? <ChevronUp {...ICON_SM} /> : <ChevronDown {...ICON_SM} />}
                          <span className="truncate font-semibold text-slate-900">{activeModel.name}</span>
                          <span className={cn("shrink-0", activeModel.active ? "text-emerald-600" : "text-slate-500")}>
                            {activeModel.active ? `● ${activeModel.statusLabel}` : `○ ${activeModel.statusLabel}`}
                          </span>
                        </span>
                      </button>
                      {activeModelDetailOpen && (
                        <div className="space-y-1 px-1 pt-1 text-[11px] text-slate-500">
                          <div>
                            模型：{selectedAgent.model.model_id || "未设置"}{selectedAgent.model.api_protocol ? ` · 协议：${selectedAgent.model.api_protocol}` : ""}
                          </div>
                          <div>
                            {selectedAgent.has_api_key ? `私有 Key：${selectedAgent.api_key_masked || "已加密保存"}` : "未保存独立私有 Key（继承租户模型池凭据或未配置）"}
                          </div>
                          <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                            <span>已应用的配置可直接在此验证是否连通。</span>
                            {canManage && (
                              <Button size="xs" variant="outline" loading={testingModel} disabled={savingModel || testingModel} onClick={() => void handleTestModel()}>
                                <Activity {...ICON_XS} /> 测试连通性
                              </Button>
                            )}
                          </div>
                        </div>
                      )}
                    </div>
                    {!canManage && <p className="flex items-center gap-1.5 text-[11px] text-amber-700"><InfoTip label="仅 Agent 拥有者或管理员可配置模型，当前账号为只读查看。">只读视角</InfoTip><span>只读视角</span></p>}
                    {modelError && <p role="alert" className="rounded-xl bg-red-50 p-2 text-xs text-red-700">{modelError}</p>}
                  </div>
                </Card>
                <Card className="flex min-h-0 flex-col gap-3 p-4 xl:h-full xl:overflow-y-auto">
                  <CardHead icon={Sparkles} title="通道" desc="通过下拉菜单切换平台，配置后即可在聊天软件中对话。两种方式：用公司统一 hermes-agent 扫码绑定，或点右上角「连接外部工具」接入你自己的工具。群↔抽屉白名单、唯一主播报者与投递日志在「管理后台 → 通道配置」管理；群聊不会读取任何人的个人私有抽屉。" right={<Badge tone={channelBadge.tone}>{channelBadge.label}</Badge>} />
                  <Select aria-label="选择通道平台" className="ui-input-sm" value={selectedChannel} onChange={(event) => setSelectedChannel(event.target.value)}>
                    <optgroup label="常用通道">
                      {primaryChannels.map((option) => (
                        <option key={option.platform} value={option.platform}>{option.label}（{channelStateLabel(option.platform)}）</option>
                      ))}
                    </optgroup>
                    <optgroup label="后续规划（敬请期待）"> {comingSoonChannels.map((option) => ( <option key={option.platform} value={option.platform}>{option.label}</option> ))} </optgroup>
                  </Select>
                  {selectedChannel === "feishu" ? (
                    <div className="space-y-2.5 border-t border-black/[0.05] pt-3">
                      {feishuBound ? (
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex min-w-0 items-start gap-2.5">
                            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-black/[0.06] bg-white text-[#1d1d1f]"><AiMark {...ICON} /></span>
                            <div className="min-w-0">
                              <p className="text-[11px] font-semibold text-emerald-700">当前绑定机器人</p>
                              <p className="mt-0.5 truncate text-sm font-bold text-slate-900">{feishuChannel!.account_label || feishuChannel!.external_app_id || "飞书机器人"}</p>
                              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">{feishuChannel!.external_app_id || "未返回 App ID"}</p>
                            </div>
                          </div>
                          <Badge tone={feishuDisplay.tone}>{feishuDisplay.label}</Badge>
                        </div>
                      ) : (
                        <div className="space-y-2">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex min-w-0 items-center gap-1.5">
                              <div className="whitespace-nowrap text-sm font-semibold text-slate-900">飞书机器人（群聊天窗口 · 可选）</div>
                              <InfoTip label={!feishuAvailable
                                ? "未配置 hermes-agent：需在服务端 .env 填写 32 位以上 HERMES_AGENT_KEY（并设 ENABLE_CHANNEL_RUNTIME=true）后启动 hermes-agent 服务；也可以先用外部工具连接。"
                                : "每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。"}>
                                {!feishuAvailable
                                  ? "未配置 hermes-agent：需在服务端 .env 填写 32 位以上 HERMES_AGENT_KEY（并设 ENABLE_CHANNEL_RUNTIME=true）后启动 hermes-agent 服务；也可以先用外部工具连接。"
                                  : "每个助手可独立绑定自己的飞书机器人；同一个飞书账号也能同时私聊多个助手。"}
                              </InfoTip>
                            </div>
                            {!feishuAvailable && <Badge tone="gray">未配置飞书</Badge>}
                          </div>
                          {!feishuAvailable && (
                            <div className="flex flex-wrap gap-1.5">
                              <Button size="xs" variant="primary-soft" onClick={() => setFeishuGuideOpen(true)}>查看开通说明</Button>
                              <Button size="xs" variant="outline" onClick={() => setActiveTab("external")}>用外部工具连接 <ArrowRight {...ICON_XS} /></Button>
                              {onOpenSettingsNotifications && <Button size="xs" variant="outline" onClick={onOpenSettingsNotifications}>通知设置</Button>}
                            </div>
                          )}
                        </div>
                      )}
                      {feishuBound && feishuChannel!.last_error && (
                        <p className="rounded-xl bg-red-50 px-2.5 py-1.5 text-[11px] text-red-700">最近错误：{feishuChannel!.last_error}</p>
                      )}
                      {feishuAvailable && (
                        <div className="flex flex-wrap gap-1.5">
                          {feishuBound ? (
                            <>
                              <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "menu" })}>管理 / 配对码 / 解绑</Button>
                              <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "chats" })}>已接入群列表</Button>
                            </>
                          ) : (
                            <>
                              <Button size="xs" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "scan" })}>扫码新建</Button>
                              <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "manual" })}>关联已有机器人</Button>
                              <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "chats" })}>已接入群列表</Button>
                            </>
                          )}
                        </div>
                      )}
                      {!feishuBound && feishuAvailable && (
                        <p className="flex items-center gap-1.5 text-[11px] text-slate-500"><InfoTip label="尚未绑定机器人：可扫码新建一个飞书机器人，或关联已有应用机器人。">尚未绑定机器人</InfoTip><span>尚未绑定机器人</span></p>
                      )}
                    </div>
                  ) : selectedChannel === "weixin" ? (
                    <div className="space-y-2.5 border-t border-black/[0.05] pt-3 text-xs leading-5 text-slate-600">
                      {weixinBound ? (
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex min-w-0 items-start gap-2.5">
                            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-black/[0.06] bg-white text-[#1d1d1f]"><AiMark {...ICON} /></span>
                            <div className="min-w-0">
                              <p className="text-[11px] font-semibold text-emerald-700">当前已接入个人微信</p>
                              <p className="mt-0.5 truncate text-sm font-bold text-slate-900">{weixinChannel!.account_label || weixinChannel!.external_app_id || "个人微信"}</p>
                              <p className="mt-0.5 truncate font-mono text-[11px] text-slate-500">{weixinChannel!.external_app_id || "已绑定微信通道"}</p>
                            </div>
                          </div>
                          <Badge tone={weixinDisplay.tone}>{weixinDisplay.label}</Badge>
                        </div>
                      ) : (
                        <p>{CHANNEL_NOTES.weixin}</p>
                      )}
                      <div className="flex flex-wrap gap-1.5">
                        {feishuAvailable && (weixinBound ? (
                          <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "menu", platform: "weixin" })}>管理 / 查看状态 / 解绑</Button>
                        ) : (
                          <Button size="xs" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "scan", platform: "weixin" })}>扫码登录微信</Button>
                        ))}
                        <Button size="xs" variant="outline" onClick={() => setActiveTab("external")}>连接外部工具 <ArrowRight {...ICON_XS} /></Button>
                      </div>
                    </div>
                  ) : (
                    <div className="space-y-2.5 border-t border-black/[0.05] pt-3 text-xs leading-5 text-slate-600">
                      <p>{CHANNEL_NOTES[selectedChannel]}</p>
                      <div className="flex flex-wrap gap-1.5">
                        {selectedChannel === "email" && onOpenSettingsNotifications && <Button size="xs" variant="primary-soft" onClick={onOpenSettingsNotifications}>配置邮箱通知</Button>}
                        <Button size="xs" variant="outline" onClick={() => setActiveTab("external")}>连接外部工具 <ArrowRight {...ICON_XS} /></Button>
                      </div>
                    </div>
                  )}
                  {boundChannels.length > 0 && (
                    <div className="space-y-1.5 border-t border-black/[0.05] pt-3">
                      <div className="text-[11px] font-semibold text-slate-500">已接入通道</div>
                      <div className="space-y-1.5">
                        {boundChannels.map((channel) => {
                          const isFeishu = ["feishu", "feishu_group", "feishu_bot"].includes(channel.platform);
                          const isWx = ["weixin", "wechat", "weixin_dm"].includes(channel.platform);
                          const modalPlatform: "feishu" | "weixin" | null = isWx ? "weixin" : isFeishu ? "feishu" : null;
                          const title = isWx ? "个人微信" : isFeishu ? "飞书机器人" : channel.platform;
                          const connected = channel.status === "connected";
                          const expanded = expandedChannelId === channel.id;
                          return (
                            <div key={channel.id} className="rounded-xl border border-black/[0.07] bg-white px-3 py-2">
                              <div className="flex items-center justify-between gap-2">
                                <button
                                  type="button"
                                  onClick={() => {
                                    if (modalPlatform) setSelectedChannel(modalPlatform);
                                    setExpandedChannelId(expanded ? null : channel.id);
                                  }}
                                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left text-xs font-medium text-slate-900"
                                >
                                  {expanded ? <ChevronDown {...ICON_XS} className="shrink-0 text-slate-400" /> : <ChevronRight {...ICON_XS} className="shrink-0 text-slate-400" />}
                                  <span className="truncate">{title}</span>
                                  {channel.account_label && <span className="truncate text-[11px] font-normal text-slate-500">· {channel.account_label}</span>}
                                </button>
                                <div className="flex shrink-0 items-center gap-2 text-[11px]">
                                  <span className={cn("inline-flex items-center gap-1 font-medium", connected ? "text-emerald-600" : "text-amber-600")}>
                                    <span className={cn("h-1.5 w-1.5 rounded-full", connected ? "bg-emerald-500" : "bg-amber-500")} />
                                    {connected ? "已接入" : "待确认"}
                                  </span>
                                  {modalPlatform && feishuAvailable && (
                                    <>
                                      <span className="text-slate-200">|</span>
                                      <button
                                        type="button"
                                        aria-label={`管理或解绑${title}`}
                                        title={`管理或解绑${title}`}
                                        onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "menu", platform: modalPlatform })}
                                        className="rounded p-1 text-slate-400 transition hover:bg-red-50 hover:text-red-600"
                                      >
                                        <Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />
                                      </button>
                                    </>
                                  )}
                                </div>
                              </div>
                              {expanded && (
                                <div className="mt-2 space-y-1.5 border-t border-black/[0.05] pt-2 text-[11px] text-slate-500">
                                  <div>账号标识：<span className="font-mono text-slate-700">{channel.external_app_id || "已绑定"}</span></div>
                                  {channel.last_error && <div className="text-red-600">最近错误：{channel.last_error}</div>}
                                  {modalPlatform && feishuAvailable && (
                                    <div className="flex flex-wrap gap-1.5 pt-0.5">
                                      <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "menu", platform: modalPlatform })}>
                                        {isWx ? "查看连接 / 解绑" : "查看状态 / 配对码 / 解绑"}
                                      </Button>
                                      {isFeishu && (
                                        <Button size="xs" variant="outline" onClick={() => setFeishuTarget({ agentId: selectedAgent.id, mode: "chats", platform: "feishu" })}>
                                          已接入群列表
                                        </Button>
                                      )}
                                    </div>
                                  )}
                                </div>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                  {(onOpenChannelsAdmin || onOpenDeliveryAdmin) && (
                    <div className="mt-auto flex flex-wrap items-center justify-end gap-1.5 border-t border-black/[0.05] pt-2.5">
                      {onOpenChannelsAdmin && <Button size="xs" variant="outline" onClick={onOpenChannelsAdmin}>前往通道配置 <ArrowRight {...ICON_XS} /></Button>}
                      {onOpenDeliveryAdmin && <Button size="xs" variant="outline" onClick={onOpenDeliveryAdmin}>查看投递日志</Button>}
                    </div>
                  )}
                </Card>
              </div>
            )}
            {activeTab === "permissions" && (
              <Card className="space-y-3 p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <h3 className="ui-title whitespace-nowrap">【{selectedAgent.name}】可以做什么</h3>
                    <InfoTip label="打开后，它可以在你的权限范围内做这些事；关闭就禁用。保存后立即生效。">打开后，它可以在你的权限范围内做这些事；关闭就禁用。保存后立即生效。</InfoTip>
                  </div>
                  <Badge tone={enabledCount > 0 ? "green" : "gray"}>已启用 {enabledCount} 项</Badge>
                </div>
                <div className="grid gap-2 sm:grid-cols-2">
                  {scenarioCards.map((card) => {
                    const checked = selectedScenarios.includes(card.id);
                    return (
                      <div key={card.id} className={cn("ui-row flex items-center justify-between gap-3 rounded-xl border border-black/[0.06] px-3 py-2.5 transition", grantLocked && "opacity-70")}>
                        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-sm font-semibold text-slate-900">
                          <span className="whitespace-nowrap">{card.title}</span>
                          <InfoTip label={`${card.hint}。${card.description}`}>{card.hint}。{card.description}</InfoTip>
                          {scenarioPartial(card.id, selectedAgent.delegation_grants) && <Badge tone="amber">部分已开启</Badge>}
                        </div>
                        <Switch checked={checked} disabled={grantLocked} label={card.title} onChange={(next) => toggleScenario(card.id, next)} />
                      </div>
                    );
                  })}
                </div>
                <div className="grid gap-4 lg:grid-cols-2">
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                      <span className="whitespace-nowrap">限定可访问的抽屉</span>
                      <InfoTip label="全部关闭表示不额外限定。仍受你本人的实时权限约束；被移出抽屉后立即失效。">全部关闭表示不额外限定。仍受你本人的实时权限约束；被移出抽屉后立即失效。</InfoTip>
                    </div>
                    <div className="max-h-36 overflow-auto rounded-2xl border border-black/[0.06] p-1">
                      {accessibleDrawers.length === 0 ? (
                        <p className="px-2 py-1 text-xs text-slate-500">暂无可选抽屉</p>
                      ) : accessibleDrawers.map((drawer) => (
                        <div key={drawer.id} className="ui-row flex items-center gap-2 px-2 py-1.5 text-xs text-slate-700">
                          <span className="min-w-0 flex-1 truncate">{drawer.name}</span>
                          <span className="shrink-0 text-[11px] text-slate-500">{drawerTypeLabel(drawer.drawer_type)}</span>
                          <Switch size="sm" checked={scenarioDrawerIds.includes(drawer.id)} disabled={grantLocked} label={`限定可访问 ${drawer.name}`} onChange={(next) => toggleDrawerId(drawer.id, next)} />
                        </div>
                      ))}
                    </div>
                    {discoverableDrawers.length > 0 && (
                      <div className="rounded-2xl bg-amber-50/70 px-3 py-2">
                        <div className="flex items-center gap-1.5 text-[11px] font-medium text-amber-900">
                          <span className="whitespace-nowrap">未加入的抽屉</span>
                          <InfoTip label="未加入的抽屉（申请通过后才会出现在可选列表）">未加入的抽屉（申请通过后才会出现在可选列表）</InfoTip>
                        </div>
                        <div className="mt-1 space-y-1">
                          {discoverableDrawers.map((drawer) => (
                            <div key={drawer.id} className="flex items-center justify-between gap-2 text-xs text-amber-900">
                              <span className="truncate">{drawer.name}</span>
                              {onApplyDrawer && <Button size="xs" variant="outline" onClick={() => onApplyDrawer(drawer)}>申请加入</Button>}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="space-y-1.5">
                    <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
                      <span className="whitespace-nowrap">建协同空间划拨上限</span>
                      <InfoTip label={`开启「建协同空间」时需要：允许 AI 从你的个人主配额中最多划出的空间（GB）。当前角色：${roleLabel(currentUser.global_role)} · AI 只能使用你本人拥有的权限。`}>开启「建协同空间」时需要：允许 AI 从你的个人主配额中最多划出的空间（GB）。当前角色：{roleLabel(currentUser.global_role)} · AI 只能使用你本人拥有的权限。</InfoTip>
                    </div>
                    <div className="max-w-xs">
                      <TextField label="最大划拨额度（GB）" type="number" min={0.1} step={0.1} value={maxCarveGb} onChange={(event) => { setCarveTouched(true); setMaxCarveGb(event.target.value); }} disabled={!selectedScenarios.includes("collab") || grantLocked} />
                    </div>
                  </div>
                </div>
                {!canManage && <p className="flex items-center gap-1.5 text-[11px] text-amber-700"><InfoTip label="仅助手拥有者或管理员可修改授权；如为他人共享助手，请由拥有者本人在 Web 页面确认。">只读 · 由拥有者确认</InfoTip><span>只读 · 由拥有者确认</span></p>}
                {grantError && <p role="alert" className="rounded-xl bg-red-50 p-2 text-xs text-red-700">{grantError}</p>}
                <div className="flex flex-wrap items-center gap-2">
                  <Button size="md" icon={<ShieldCheck {...ICON} />} loading={savingGrants} disabled={!canManage} onClick={() => void handleSaveGrants()}> 确认授权并生效 </Button>
                  <InfoTip label="只提交本次改动的授权项，未改动项保持不变；部分开启不会被自动全选。">只提交本次改动的授权项，未改动项保持不变；部分开启不会被自动全选。</InfoTip>
                </div>
                <div className="border-t border-black/[0.05] pt-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <span className="text-[11px] text-slate-500">细粒度权限</span>
                      <InfoTip label="上面的开关和下面的细粒度权限控制同一把凭证，保存后自动同步。">上面的开关和下面的细粒度权限控制同一把凭证，保存后自动同步。</InfoTip>
                    </div>
                    <Button size="xs" variant="outline" aria-expanded={fineGrainedOpen} icon={fineGrainedOpen ? <ChevronUp {...ICON_SM} /> : <ChevronDown {...ICON_SM} />} onClick={() => setFineGrainedOpen((open) => !open)}>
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
            {activeTab === "workstation" && (
              <AgentWorkstationPanel token={token} mountId={selectedAgent.mount_id} currentUser={currentUser} accessibleDrawers={accessibleDrawers} onBack={() => setActiveTab("overview")} />
            )}
            {activeTab === "external" && (
              <Modal onClose={() => setActiveTab("overview")} label="连接外部工具" className="max-h-[88dvh] max-w-2xl overflow-hidden p-0">
                <div className="flex max-h-[88dvh] flex-col">
                  <div className="flex items-start justify-between gap-3 border-b border-black/[0.06] px-5 py-4">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <h3 className="ui-title flex items-center gap-2 whitespace-nowrap"><Link2 {...ICON} className="text-[#0071e3]" /> 连接外部工具</h3>
                      <InfoTip label={`把【${selectedAgent.name}】接到你自己的外部 AI 工具或程序。`}>把【{selectedAgent.name}】接到你自己的外部 AI 工具或程序。</InfoTip>
                    </div>
                    <CloseButton onClick={() => setActiveTab("overview")} />
                  </div>
                  <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
                    <div className="rounded-xl border border-black/[0.06] p-4">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <p className="text-sm font-semibold text-slate-900">配置文件</p>
                          <InfoTip label="复制后粘贴到支持 MCP 的外部工具。">复制后粘贴到支持 MCP 的外部工具。</InfoTip>
                        </div>
                        <Button size="xs" variant="outline" icon={copied ? <Check {...ICON_SM} /> : <Copy {...ICON_SM} />} onClick={() => void handleCopyMcp()}>{copied ? "已复制" : "复制配置"}</Button>
                      </div>
                      <details className="mt-2">
                        <summary className="cursor-pointer text-xs font-medium text-[#0071e3]">查看原始 JSON</summary>
                        <pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-[#1d1d1f] p-3 text-[11px] text-slate-100">{mcpSnippet}</pre>
                      </details>
                    </div>
                    <div className="space-y-2">
                      <div className="flex items-center gap-1.5">
                        <p className="text-sm font-semibold text-slate-900">独立凭证</p>
                        <InfoTip label="给外部 Agent 或新助手单独签发一把钥匙，不要共用。">给外部 Agent 或新助手单独签发一把钥匙，不要共用。</InfoTip>
                      </div>
                      <AgentsConsole token={token} mode="tokens" />
                    </div>
                  </div>
                </div>
              </Modal>
            )}
            {activeTab === "advanced" && (
              <Modal onClose={() => setActiveTab("overview")} label="更多设置" className="max-h-[88dvh] max-w-lg overflow-hidden p-0">
                <div className="flex max-h-[88dvh] flex-col">
                  <div className="flex items-start justify-between gap-3 border-b border-black/[0.06] px-5 py-4">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <h3 className="ui-title flex items-center gap-2 whitespace-nowrap"><Users {...ICON} className="text-[#0071e3]" /> 更多设置</h3>
                      <InfoTip label="共享助手或删除助手。">共享助手或删除助手。</InfoTip>
                    </div>
                    <CloseButton onClick={() => setActiveTab("overview")} />
                  </div>
                  <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-5">
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5">
                          <p className="text-sm font-semibold text-slate-900">共享给其他同事</p>
                          <InfoTip label="默认仅你使用；添加同事后，对方可按角色使用这个助手。">默认仅你使用；添加同事后，对方可按角色使用这个助手。</InfoTip>
                        </div>
                        <Badge tone="gray">{(selectedAgent.assignments || []).length} 人</Badge>
                      </div>
                      {isSuperAdmin && (
                        <div className="mt-3 flex flex-wrap items-end gap-2">
                          <div className="min-w-[200px] flex-1">
                            <SelectField label="选择员工" value={assignUserId} disabled={assignmentBusy !== null} onChange={(event) => setAssignUserId(event.target.value)}>
                              <option value="">请选择要分配使用权的员工</option>
                              {assignableUsers.map((item) => (
                                <option key={item.id} value={item.id}>{item.display_name} (@{item.username})</option>
                              ))}
                            </SelectField>
                          </div>
                          <div className="w-28">
                            <SelectField label="角色" value={assignRole} disabled={assignmentBusy !== null} onChange={(event) => setAssignRole(event.target.value as AgentHubAssignmentRole)}>
                              {ROLE_OPTIONS.map((role) => <option key={role} value={role}>{ASSIGNMENT_ROLE_LABEL[role]}</option>)}
                            </SelectField>
                          </div>
                          <Button icon={<Plus {...ICON} />} loading={assignmentBusy === "add"} disabled={!assignUserId || assignmentBusy !== null} onClick={() => void handleAddAssignment()}> 分配使用权 </Button>
                        </div>
                      )}
                      <div className="mt-3">
                        {(selectedAgent.assignments || []).map((assignment) => (
                          <div key={assignment.id} className="ui-row flex flex-wrap items-center justify-between gap-2 border-t border-black/[0.05] px-2 py-2 text-sm first:border-t-0">
                            <div>
                              <span className="font-medium text-slate-800">{userLabel(assignment.user_id)}</span>
                              <span className="ml-2 text-xs text-slate-500">{ASSIGNMENT_ROLE_LABEL[assignment.role] || assignment.role}</span>
                            </div>
                            {isSuperAdmin && (
                              <Button size="xs" variant="danger-outline" loading={assignmentBusy === assignment.user_id} disabled={assignmentBusy !== null} onClick={() => void handleRemoveAssignment(assignment.user_id)}>
                                收回
                              </Button>
                            )}
                          </div>
                        ))}
                        {(selectedAgent.assignments || []).length === 0 && <p className="px-2 text-xs text-slate-500">暂无分配记录</p>}
                      </div>
                    </div>
                    {canManage && (
                      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50/40 p-3.5">
                        <div className="flex min-w-0 items-start gap-2.5">
                          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 {...ICON} /></span>
                          <div className="flex min-w-0 items-center gap-1.5">
                            <h3 className="whitespace-nowrap text-sm font-semibold text-red-700">删除助手</h3>
                            <InfoTip label="专用 Token 立即失效，群聊与站内入口隐藏；审计与文件血缘保留。不可恢复。">专用 Token 立即失效，群聊与站内入口隐藏；审计与文件血缘保留。不可恢复。</InfoTip>
                          </div>
                        </div>
                        <Button size="xs" variant="danger-outline" icon={<Trash2 {...ICON_SM} />} onClick={() => setDeleteOpen(true)}>删除助手</Button>
                      </div>
                    )}
                  </div>
                </div>
              </Modal>
            )}
          </div>
        </div>
      )}
      {deleteOpen && selectedAgent && (
        <Modal onClose={() => { if (!deleting) setDeleteOpen(false); }} label="确认删除助手" className="max-w-md" >
          <div className="space-y-4 p-5">
            <div className="flex items-start gap-3">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600">
                <AlertTriangle {...ICON} className="h-5 w-5" />
              </span>
              <div>
                <h3 className="ui-title">确认删除【{selectedAgent.name}】？</h3>
                <p className="mt-1 text-sm text-slate-600">此操作不可恢复：该助手的专用 Token 会立即吊销，飞书绑定与已有群聊入口会失效。不可篡改的审计日志与文件血缘会继续保留。</p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={deleting} onClick={() => setDeleteOpen(false)}>取消</Button>
              <Button variant="danger" loading={deleting} icon={<Trash2 {...ICON} />} onClick={() => void handleDeleteAgent()}>确认删除</Button>
            </div>
          </div>
        </Modal>
      )}
      {feishuGuideOpen && (
        <FeishuSetupModal onClose={() => setFeishuGuideOpen(false)} onUseExternal={() => setActiveTab("external")} onOpenChannelsAdmin={onOpenChannelsAdmin} />
      )}
      {feishuTarget && feishuAgent && (
        <AgentFeishuModal token={token} agent={feishuAgent} platform={feishuTarget.platform ?? "feishu"} initialMode={feishuTarget.mode}
          onClose={() => setFeishuTarget(null)} onChanged={() => loadHub(feishuAgent.id, true)}
          onConfigureGroup={currentUser.global_role === "super_admin" ? onConfigureGroup : undefined} onOpenChannelsAdmin={onOpenChannelsAdmin} />
      )}
      {wizardOpen && (
        <AgentWizardModal token={token} currentUser={currentUser} accessibleDrawers={accessibleDrawers} discoverableDrawers={discoverableDrawers}
          providers={providers} myModels={myModels} presets={presets} capabilities={capabilities} onClose={() => setWizardOpen(false)}
          onCreated={handleWizardCreated} onMyModelsChanged={reloadMyModels} onGoChat={handleWizardGoChat} onGoChannel={handleWizardGoChannel}
          onOpenModelsAdmin={onOpenModelsAdmin} onOpenChannelsAdmin={onOpenChannelsAdmin} onApplyDrawer={onApplyDrawer} />
      )}
    </div>
  );
}
