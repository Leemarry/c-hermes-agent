"use client";
import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Bot, Check, Copy, MessageSquare, Plus, Sparkles } from "lucide-react";
import {
  ROLE_PRESET_CARDS,
  SCENARIO_CARDS,
  SKILL_OPTIONS,
  WIZARD_PROGRESS_STEPS,
  applyRolePreset,
  buildWizardRequest,
  rolePreset,
  type WizardDraft,
} from "@/components/agentHubLogic";
import { Badge, Button, CloseButton, Field, Input, Modal, Select, Spinner, Textarea, cn, copyToClipboard } from "@/components/ui";
import { buildMcpSnippet } from "@/components/agentHubLogic";
import { api } from "@/lib/api";
import { drawerTypeLabel } from "@/lib/displayLabels";
import type {
  AgentHubItem,
  AgentHubWizardRequest,
  AgentRolePreset,
  AiModelProvider,
  Drawer,
  ModelPreset,
  SystemCapabilities,
  User,
  UserModelProfile,
} from "@/lib/types";

interface AgentWizardModalProps {
  token: string;
  currentUser: User;
  accessibleDrawers: Drawer[];
  discoverableDrawers?: Drawer[];
  providers: AiModelProvider[];
  myModels?: UserModelProfile[];
  presets: ModelPreset[];
  capabilities: SystemCapabilities | null;
  onClose: () => void;
  onCreated: (agent: AgentHubItem) => void;
  onMyModelsChanged?: () => void | Promise<void>;
  onGoChat: (agent: AgentHubItem) => void;
  onGoChannel: (agent: AgentHubItem) => void;
  onOpenModelsAdmin?: () => void;
  onOpenChannelsAdmin?: () => void;
  onApplyDrawer?: (drawer: Drawer) => void;
}

const initialPreset = applyRolePreset("default");

export function AgentWizardModal({
  token,
  currentUser,
  accessibleDrawers,
  discoverableDrawers = [],
  providers,
  myModels = [],
  presets,
  capabilities,
  onClose,
  onCreated,
  onMyModelsChanged,
  onGoChat,
  onGoChannel,
  onOpenModelsAdmin,
  onOpenChannelsAdmin,
  onApplyDrawer,
}: AgentWizardModalProps) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [rolePresetId, setRolePresetId] = useState<AgentRolePreset>("default");
  const [name, setName] = useState(initialPreset.name);
  const [avatar, setAvatar] = useState(initialPreset.avatar);
  const [systemPrompt, setSystemPrompt] = useState(initialPreset.system_prompt);
  const [selectedSkills, setSelectedSkills] = useState<string[]>(initialPreset.bound_skill_ids_json);
  const [drawerIds, setDrawerIds] = useState<string[]>([]);

  const [useCustomModel, setUseCustomModel] = useState(false);
  const [saveCustomToLibrary, setSaveCustomToLibrary] = useState(true);
  const [customProfileName, setCustomProfileName] = useState("");
  const [modelProviderId, setModelProviderId] = useState("");
  const [customBaseUrl, setCustomBaseUrl] = useState("");
  const [customModelId, setCustomModelId] = useState("");
  const [customApiProtocol, setCustomApiProtocol] = useState<"openai_chat" | "openai_responses">("openai_chat");
  const [customApiKey, setCustomApiKey] = useState("");
  const [customTemperature, setCustomTemperature] = useState("");
  const [customMaxTokens, setCustomMaxTokens] = useState("");

  const [scenarioIds, setScenarioIds] = useState<string[]>([]);
  const [confirmed, setConfirmed] = useState(false);
  const [maxCarveGb, setMaxCarveGb] = useState("1");

  const [stepError, setStepError] = useState("");
  const [phase, setPhase] = useState<"idle" | "running" | "done" | "error">("idle");
  const [submitError, setSubmitError] = useState("");
  const [createdAgent, setCreatedAgent] = useState<AgentHubItem | null>(null);
  const [mcpCopied, setMcpCopied] = useState(false);
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const textProviders = providers.filter((provider) => provider.capability_slot === "text_llm");

  const handleClose = () => {
    if (phase === "running") return;
    onClose();
  };

  const selectRole = (id: AgentRolePreset) => {
    const applied = applyRolePreset(id);
    setConfirmed(false);
    setRolePresetId(id);
    setName(applied.name);
    setAvatar(applied.avatar);
    setSystemPrompt(applied.system_prompt);
    setSelectedSkills(applied.bound_skill_ids_json);
    setStepError("");
  };

  const toggleSkill = (id: string, checked: boolean) => {
    setConfirmed(false);
    setSelectedSkills((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const toggleScenario = (id: string, checked: boolean) => {
    setConfirmed(false);
    setScenarioIds((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const toggleDrawer = (id: string, checked: boolean) => {
    setConfirmed(false);
    setDrawerIds((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const buildDraft = (): WizardDraft => ({
    name,
    role_preset: rolePresetId,
    avatar,
    system_prompt: systemPrompt,
    bound_skill_ids_json: capabilities?.assistant_features?.skill_install ? selectedSkills : [],
    default_drawer_ids_json: drawerIds,
    use_custom_model: useCustomModel,
    model_provider_id: useCustomModel ? null : modelProviderId || null,
    custom_base_url: customBaseUrl,
    custom_model_id: customModelId,
    custom_api_protocol: customApiProtocol,
    custom_api_key: customApiKey,
    custom_temperature: customTemperature,
    custom_max_tokens: customMaxTokens,
    scenario_ids: scenarioIds.filter(id => {
      const scenario = SCENARIO_CARDS.find(card => card.id === id);
      return !!scenario && (!scenario.feature || capabilities?.assistant_features?.[scenario.feature] === true);
    }),
    drawer_ids: drawerIds,
    max_carve_gb: maxCarveGb,
    confirmed_in_web: confirmed,
  });

  const runCreate = async (payload: AgentHubWizardRequest) => {
    setStep(3);
    setPhase("running");
    setSubmitError("");
    setCreatedAgent(null);
    try {
      if (useCustomModel && saveCustomToLibrary && payload.model_override_json) {
        const ov = payload.model_override_json;
        const saved = await api.createMyModel(token, {
          name: (customProfileName.trim() || String(ov.model_id || "")).slice(0, 120),
          base_url: String(ov.base_url || ""),
          model_id: String(ov.model_id || ""),
          api_protocol: ov.api_protocol === "openai_responses" ? "openai_responses" : "openai_chat",
          ...(typeof ov.api_key === "string" && ov.api_key ? { api_key: ov.api_key } : {}),
          temperature: typeof ov.temperature === "number" ? ov.temperature : null,
          max_tokens: typeof ov.max_tokens === "number" ? ov.max_tokens : null,
        });
        void onMyModelsChanged?.();
        payload = { ...payload, model_provider_id: null, personal_model_id: saved.id, model_override_json: {} };
      }
      const created = await api.createAgentWizard(token, payload);
      if (!mountedRef.current) return;
      setCreatedAgent(created);
      setPhase("done");
      onCreated(created);
    } catch (err) {
      if (!mountedRef.current) return;
      setSubmitError((err as Error).message || "创建助手失败，请重试");
      setPhase("error");
    }
  };

  const handleSubmit = () => {
    const built = buildWizardRequest(buildDraft());
    if (!built.ok || !built.payload) {
      setStepError(built.error || "请检查助手创建参数");
      return;
    }
    setStepError("");
    void runCreate(built.payload);
  };

  const handleRetry = () => {
    const built = buildWizardRequest(buildDraft());
    if (!built.ok || !built.payload) {
      setStepError(built.error || "请检查助手创建参数");
      setPhase("idle");
      setStep(2);
      return;
    }
    void runCreate(built.payload);
  };

  const nextFromStep1 = () => {
    if (!name.trim()) {
      setStepError("请先填写助手名称");
      return;
    }
    setStepError("");
    setStep(2);
  };

  const copyMcpTemplate = async () => {
    const copied = await copyToClipboard(buildMcpSnippet(window.location.origin));
    if (copied) {
      setMcpCopied(true);
      window.setTimeout(() => setMcpCopied(false), 1800);
    }
  };

  const hasCollab = scenarioIds.includes("collab");
  const selectedRole = rolePreset(rolePresetId);

  return (
    <Modal
      label="新建助手"
      className="max-h-[92vh] max-w-5xl overflow-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
      onClose={handleClose}
    >
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <Sparkles className="h-5 w-5 text-blue-600" /> 新建助手
          </h3>
          <p className="mt-0.5 text-sm text-slate-500">
            {step === 1 && "第 1 步 / 共 3 步 · 选择角色并命名"}
            {step === 2 && `第 2 步 / 共 3 步 · 模型、${capabilities?.assistant_features?.skill_install ? "技能、" : ""}抽屉与授权`}
            {step === 3 && "第 3 步 / 共 3 步 · 创建结果"}
          </p>
        </div>
        <CloseButton onClick={handleClose} disabled={phase === "running"} />
      </div>

      <div className="mt-4 flex items-center gap-2" aria-label="新建助手步骤">
        {WIZARD_PROGRESS_STEPS.map((label, index) => {
          const number = index + 1;
          const active = step === number;
          const finished = step > number || (step === 3 && phase === "done");
          return (
            <div
              key={label}
              aria-current={active ? "step" : undefined}
              className={cn(
                "flex flex-1 items-center gap-2 rounded-xl border px-3 py-2 text-xs font-semibold",
                active
                  ? "border-blue-400 bg-blue-50 text-blue-700"
                  : finished
                    ? "border-emerald-200 bg-emerald-50 text-emerald-700"
                    : "border-slate-200 bg-white text-slate-500",
              )}
            >
              <span
                className={cn(
                  "flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px]",
                  active
                    ? "bg-blue-600 text-white"
                    : finished
                      ? "bg-emerald-600 text-white"
                      : "bg-slate-200 text-slate-600",
                )}
              >
                {finished ? <Check className="h-3 w-3" /> : number}
              </span>
              <span className="truncate">{label}</span>
            </div>
          );
        })}
      </div>

      {step === 1 && (
        <div className="mt-5 space-y-4">
          <div>
            <h4 className="text-base font-bold text-slate-900">你想让我成为谁？</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              选择预设角色会填入名称和默认提示词，之后都可以修改。
            </p>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {ROLE_PRESET_CARDS.map((card) => {
              const active = rolePresetId === card.id;
              return (
                <button
                  key={card.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => selectRole(card.id)}
                  className={cn(
                    "rounded-xl border p-3 text-left transition",
                    active ? "border-blue-500 bg-blue-50 shadow-sm" : "border-slate-200 bg-white hover:border-blue-300",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-slate-900">{card.label}</span>
                    {active && <Badge tone="blue">已选择</Badge>}
                  </div>
                  <p className="mt-1 text-xs text-slate-500">{card.description}</p>
                </button>
              );
            })}
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="助手名称">
              <Input
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                  setConfirmed(false);
                }}
                placeholder="给助手起个名字"
                maxLength={120}
                autoFocus
              />
            </Field>
            <Field label="角色头像标识（自动生成，可留空）">
              <Input
                value={avatar}
                onChange={(event) => setAvatar(event.target.value)}
                placeholder="例如 pm / developer"
                maxLength={120}
              />
            </Field>
          </div>
          <Field label="默认提示词 / 人设">
            <Textarea
              rows={3}
              value={systemPrompt}
              onChange={(event) => setSystemPrompt(event.target.value)}
              placeholder="告诉助手它擅长什么、回答时应遵循什么规则"
            />
          </Field>
          {stepError && (
            <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              {stepError}
            </p>
          )}
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" onClick={handleClose}>
              取消
            </Button>
            <Button icon={<ArrowRight className="h-4 w-4" />} onClick={nextFromStep1}>
              下一步：模型、{capabilities?.assistant_features?.skill_install ? "技能、" : ""}抽屉与授权
            </Button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="mt-5 grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.65fr)]">
          <div className="space-y-5">
          <div>
            <h4 className="text-base font-bold text-slate-900">模型、{capabilities?.assistant_features?.skill_install ? "技能、" : ""}抽屉与授权</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              为【{name.trim() || "新助手"}
              】选择默认模型、{capabilities?.assistant_features?.skill_install ? "技能、" : ""}可访问抽屉与授权范围。只会开放你勾选并在此确认的权限。
            </p>
          </div>

          {capabilities?.assistant_features?.skill_install && <section className="space-y-2">
            <div className="text-sm font-bold text-slate-900">默认技能（已按「{selectedRole.label}」预选）</div>
            <div className="grid gap-2 sm:grid-cols-2">
              {SKILL_OPTIONS.map((skill) => {
                const checked = selectedSkills.includes(skill.id);
                return (
                  <label
                    key={skill.id}
                    className={cn(
                      "flex cursor-pointer items-start gap-2 rounded-xl border p-3 text-sm transition",
                      checked ? "border-blue-300 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-200",
                    )}
                  >
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={checked}
                      onChange={(event) => toggleSkill(skill.id, event.target.checked)}
                    />
                    <span>
                      <span className="block font-semibold text-slate-800">{skill.label}</span>
                      <span className="mt-0.5 block text-xs text-slate-500">{skill.description}</span>
                    </span>
                  </label>
                );
              })}
            </div>
          </section>}

          <section className="space-y-3 rounded-xl border border-slate-200 p-4">
            <div className="text-sm font-bold text-slate-900">默认模型</div>
            <Field label="已保存模型（公司模型池 / 我的自定义模型）">
              <Select
                value={modelProviderId}
                onChange={(event) => setModelProviderId(event.target.value)}
                disabled={useCustomModel}
              >
                <optgroup label="公司模型池">
                  <option value="">继承租户默认推荐模型</option>
                  {textProviders.map((provider) => (
                    <option key={provider.id} value={provider.id}>
                      {provider.display_name} · {provider.model_name}
                      {provider.is_default ? "（租户默认）" : ""}
                    </option>
                  ))}
                </optgroup>
                {myModels.length > 0 && (
                  <optgroup label="我的自定义模型">
                    {myModels.map((profile) => (
                      <option key={profile.id} value={`my:${profile.id}`}>
                        {profile.name} · {profile.model_id}
                        {profile.api_key_masked ? ` (${profile.api_key_masked})` : ""}
                      </option>
                    ))}
                  </optgroup>
                )}
              </Select>
            </Field>
            {!useCustomModel && capabilities && !capabilities.has_default_text_model && textProviders.length === 0 && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
                <span>
                  当前租户尚未配置默认文本模型；可先创建后由管理员配置，或勾选下方「独立自定义 Key」当场指定模型。
                </span>
                {onOpenModelsAdmin && (
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => {
                      onClose();
                      onOpenModelsAdmin();
                    }}
                  >
                    前往模型池 <ArrowRight className="h-3 w-3" />
                  </Button>
                )}
              </div>
            )}
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={useCustomModel}
                onChange={(event) => setUseCustomModel(event.target.checked)}
              />
              改用独立自定义 Key 模型（仅作用于本助手）
            </label>
            {useCustomModel && (
              <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
                <Field label="自定义模型名称（保存后便于其他助手选用）">
                  <Input
                    value={customProfileName}
                    onChange={(event) => setCustomProfileName(event.target.value)}
                    placeholder="例如：DeepSeek 个人 Key（留空默认用模型名）"
                  />
                </Field>
                <label className="flex items-center gap-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    checked={saveCustomToLibrary}
                    onChange={(event) => setSaveCustomToLibrary(event.target.checked)}
                  />
                  同时保存到「我的自定义模型」列表，后续新建或切换助手可直接选用
                </label>
                {presets.length > 0 && (
                  <Field label="从厂商预设快速填充（可选）">
                    <Select
                      defaultValue=""
                      onChange={(event) => {
                        const preset = presets.find((item) => item.id === event.target.value);
                        if (preset) {
                          setCustomBaseUrl(preset.base_url);
                          setCustomModelId(preset.model_id);
                          setCustomApiProtocol(preset.api_protocol);
                        }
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
                    value={customBaseUrl}
                    onChange={(event) => setCustomBaseUrl(event.target.value)}
                    placeholder="https://api.example.com/v1"
                  />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="模型名称 Model ID">
                    <Input
                      value={customModelId}
                      onChange={(event) => setCustomModelId(event.target.value)}
                      placeholder="deepseek-chat"
                    />
                  </Field>
                  <Field label="接口协议">
                    <Select
                      value={customApiProtocol}
                      onChange={(event) => setCustomApiProtocol(event.target.value as typeof customApiProtocol)}
                    >
                      <option value="openai_chat">OpenAI Chat Completions</option>
                      <option value="openai_responses">OpenAI Responses</option>
                    </Select>
                  </Field>
                </div>
                <Field label="私有 API Key（加密保存，不在页面回显）">
                  <Input
                    type="password"
                    autoComplete="new-password"
                    value={customApiKey}
                    onChange={(event) => setCustomApiKey(event.target.value)}
                    placeholder="输入私有 API Key"
                  />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="temperature（0–2，可选）">
                    <Input
                      type="number"
                      step="0.1"
                      min={0}
                      max={2}
                      value={customTemperature}
                      onChange={(event) => setCustomTemperature(event.target.value)}
                    />
                  </Field>
                  <Field label="max_tokens（可选）">
                    <Input
                      type="number"
                      min={1}
                      max={200000}
                      value={customMaxTokens}
                      onChange={(event) => setCustomMaxTokens(event.target.value)}
                    />
                  </Field>
                </div>
                <p className="text-xs text-slate-500">
                  是否允许私有模型 Key 由租户策略决定；如被禁止，后端会明确拦截并提示。
                </p>
              </div>
            )}
          </section>

          <section className="space-y-3">
            <div>
              <div className="text-sm font-bold text-slate-900">允许它帮我做什么（白话授权）</div>
              <p className="mt-0.5 text-xs text-slate-500">
                你选择的权限会按当前账号和抽屉范围生效。
              </p>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {SCENARIO_CARDS.filter(card => !card.feature || capabilities?.assistant_features?.[card.feature]).map((card) => {
                const checked = scenarioIds.includes(card.id);
                return (
                  <label
                    key={card.id}
                    className={cn(
                      "flex cursor-pointer gap-3 rounded-xl border p-3 transition",
                      checked ? "border-blue-400 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-300",
                    )}
                  >
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={checked}
                      onChange={(event) => toggleScenario(card.id, event.target.checked)}
                    />
                    <span>
                      <span className="flex flex-wrap items-center gap-2 text-sm font-semibold text-slate-900">
                        {card.title}
                        <span className="text-xs font-normal text-slate-500">{card.hint}</span>
                      </span>
                      <span className="mt-0.5 block text-xs text-slate-600">{card.description}</span>
                    </span>
                  </label>
                );
              })}
            </div>
            {hasCollab && (
              <div className="max-w-xs">
                <Field label="建协同空间最大划拨额度（GB）">
                  <Input
                    type="number"
                    min={0.1}
                    step={0.1}
                    value={maxCarveGb}
                  onChange={(event) => {
                    setMaxCarveGb(event.target.value);
                    setConfirmed(false);
                  }}
                  />
                </Field>
              </div>
            )}
            <div className="rounded-xl border border-slate-200 p-4">
              <div className="text-sm font-semibold text-slate-900">可访问抽屉（可选）</div>
              <p className="mt-0.5 text-xs text-slate-500">
                不勾选表示不额外限定抽屉，但仍受你本人实时抽屉权限约束；个人私有抽屉始终仅本人可见。
              </p>
              <div className="mt-2 max-h-36 space-y-1 overflow-auto rounded-lg border border-slate-100 p-2">
                {accessibleDrawers.length === 0 ? (
                  <p className="text-xs text-slate-500">暂无可选抽屉</p>
                ) : (
                  accessibleDrawers.map((drawer) => {
                    const checked = drawerIds.includes(drawer.id);
                    return (
                      <label
                        key={drawer.id}
                        className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-sm text-slate-700 hover:bg-slate-50"
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(event) => toggleDrawer(drawer.id, event.target.checked)}
                        />
                        <span className="truncate">{drawer.name}</span>
                        <span className="ml-auto shrink-0 text-xs text-slate-400">{drawerTypeLabel(drawer.drawer_type)}</span>
                      </label>
                    );
                  })
                )}
              </div>
              {discoverableDrawers.length > 0 && (
                <div className="mt-2 rounded-lg border border-amber-200 bg-amber-50/70 p-2">
                  <p className="text-[11px] font-medium text-amber-900">未加入的抽屉（申请通过后才可授权给助手）</p>
                  <div className="mt-1.5 space-y-1">
                    {discoverableDrawers.map((drawer) => (
                      <div key={drawer.id} className="flex items-center justify-between gap-2 text-xs text-amber-900">
                        <span className="truncate">{drawer.name}</span>
                        {onApplyDrawer && (
                          <Button
                            size="xs"
                            variant="outline"
                            onClick={() => {
                              onClose();
                              onApplyDrawer(drawer);
                            }}
                          >
                            申请加入
                          </Button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
            <label className="flex cursor-pointer items-start gap-2 rounded-xl border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900">
              <input
                type="checkbox"
                className="mt-1"
                checked={confirmed}
                onChange={(event) => setConfirmed(event.target.checked)}
              />
              <span>
                我已在 Web 页面显式确认：允许【{name.trim() || "新助手"}
                】使用以上勾选的权限（仅作用于本助手，可随时修改或关闭）
              </span>
            </label>
            {scenarioIds.length > 0 && !confirmed && (
              <p className="text-xs text-amber-700">已勾选授权场景，必须同时勾选上方显式确认后才能创建。</p>
            )}
          </section>

          {stepError && (
            <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
              {stepError}
            </p>
          )}
          <div className="flex flex-wrap justify-between gap-2">
            <Button
              variant="outline"
              icon={<ArrowLeft className="h-4 w-4" />}
              onClick={() => {
                setStepError("");
                setConfirmed(false);
                setStep(1);
              }}
            >
              上一步
            </Button>
            <Button icon={<Sparkles className="h-4 w-4" />} onClick={handleSubmit}>
              创建助手
            </Button>
          </div>
          </div>

          <aside className="self-start space-y-3 rounded-2xl border border-slate-200 bg-white p-4">
            <div className="flex items-start gap-2.5">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-700">
                <Bot className="h-4 w-4" />
              </span>
              <div>
                <h4 className="text-sm font-bold text-slate-900">创建后连接助手</h4>
                <p className="mt-1 text-xs leading-5 text-slate-600">
                  飞书配对和外部 MCP 接入会绑定到新助手。先完成创建，再生成真实配对码或配置接入权限。
                </p>
              </div>
            </div>

            <section className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-800">飞书机器人</span>
                <Badge tone={capabilities?.feishu_bot_qr_enabled ? "green" : "gray"}>
                  {capabilities?.feishu_bot_qr_enabled ? "通道已开通" : "待管理员开通"}
                </Badge>
              </div>
              <p className="mt-1.5 text-xs leading-5 text-slate-600">
                {capabilities?.feishu_bot_qr_enabled
                  ? "创建完成后可启动扫码绑定，配对码由服务端按需生成并设置有效期。"
                  : "管理员配置飞书接入服务后，可在助手详情中启动绑定。"}
              </p>
              {!capabilities?.feishu_bot_qr_enabled && onOpenChannelsAdmin && (
                <Button
                  className="mt-2 w-full"
                  size="xs"
                  variant="outline"
                  onClick={() => {
                    onClose();
                    onOpenChannelsAdmin();
                  }}
                >
                  前往通道配置 <ArrowRight className="h-3 w-3" />
                </Button>
              )}
            </section>

            <section className="rounded-xl border border-slate-200 p-3">
              <div className="text-xs font-semibold text-slate-800">外部 Agent · MCP</div>
              <p className="mt-1.5 text-xs leading-5 text-slate-600">
                配置地址会使用当前站点。复制内容中的令牌是占位文本，需在 Web 授权后替换为已授权令牌。
              </p>
              <Button
                className="mt-3 w-full"
                size="sm"
                variant="outline"
                icon={<Copy className="h-3.5 w-3.5" />}
                onClick={() => void copyMcpTemplate()}
              >
                {mcpCopied ? "配置模板已复制" : "复制 MCP 配置模板"}
              </Button>
            </section>

            <p className="rounded-xl border border-blue-100 bg-blue-50 p-3 text-xs leading-5 text-blue-900">
              只有你在 Web 页面显式确认的能力和抽屉范围会对助手生效。没有有效授权的 MCP 请求会被拒绝。
            </p>
          </aside>
        </div>
      )}

      {step === 3 && (
        <div className="mt-6 space-y-5">
          <div>
            <h4 className="text-base font-bold text-slate-900">{phase === "running" ? "正在创建助手" : phase === "error" ? "创建未完成" : "创建结果"}</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              {phase === "running" ? `正在创建【${name.trim() || "新助手"}】，请稍候。` : phase === "error" ? "请检查提示后重试，或返回修改设置。" : "助手创建完成。"}
            </p>
          </div>
          <div className="flex items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm" role="status" aria-live="polite">
            {phase === "done" ? <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white"><Check className="h-4 w-4" /></span> : phase === "error" ? <span className="flex h-6 w-6 items-center justify-center rounded-full bg-red-100 text-xs font-bold text-red-600">!</span> : <Spinner className="h-5 w-5 text-blue-600" />}
            <span className="font-medium text-slate-800">{phase === "done" ? "创建成功" : phase === "error" ? "创建失败" : "正在提交"}</span>
          </div>

          {phase === "error" && (
            <>
              <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">
                {submitError || "创建助手失败，请重试"}
              </p>
              <div className="flex flex-wrap justify-end gap-2">
                <Button
                  variant="outline"
                  icon={<ArrowLeft className="h-4 w-4" />}
                  onClick={() => {
                    setSubmitError("");
                    setPhase("idle");
                    setStep(2);
                  }}
                >
                  返回修改
                </Button>
                <Button icon={<Plus className="h-4 w-4" />} onClick={handleRetry}>
                  重试创建
                </Button>
              </div>
            </>
          )}

          {phase === "done" && createdAgent && (
            <>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-4">
                <div className="flex items-center gap-2 text-lg font-bold text-emerald-800">
                  <Check className="h-5 w-5" /> 已创建
                </div>
                <p className="mt-1 text-sm text-emerald-900">
                  【{createdAgent.name}】已创建完成，角色为「{selectedRole.label}
                  」。可以继续使用快问，或前往配置飞书通道。
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs text-emerald-900">
                  <Badge tone="green">创建成功</Badge>
                </div>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <Button size="lg" icon={<MessageSquare className="h-4 w-4" />} onClick={() => onGoChat(createdAgent)}>
                  打开快问
                </Button>
                {capabilities?.feishu_bot_qr_enabled && <Button
                  size="lg"
                  variant="outline"
                  icon={<Bot className="h-4 w-4" />}
                  onClick={() => onGoChannel(createdAgent)}
                >
                  继续配置通道
                </Button>}
              </div>
              <p className="text-center text-xs text-slate-500">
                创建人：{currentUser.display_name}
              </p>
            </>
          )}

          {phase === "done" && !createdAgent && (
            <p role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800">
              未收到后端返回的创建结果，请返回重试。
            </p>
          )}
        </div>
      )}
    </Modal>
  );
}
