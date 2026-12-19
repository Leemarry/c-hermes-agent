"use client";
import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Bot, Check, MessageSquare, Plus, Sparkles } from "lucide-react";
import {
  ROLE_PRESET_CARDS, SCENARIO_CARDS, SKILL_OPTIONS, WIZARD_PROGRESS_STEPS, applyRolePreset, buildWizardRequest,
  rolePreset, type WizardDraft,
} from "@/components/agentHubLogic";
import {
  Badge, Button, CloseButton, Field, Input, Modal, Select, Spinner, Textarea, cn,
} from "@/components/ui";
import { api } from "@/lib/api";
import type {
  AgentHubItem, AgentHubWizardRequest, AgentRolePreset, AiModelProvider, Drawer, ModelPreset, SystemCapabilities, User,
} from "@/lib/types";

interface AgentWizardModalProps {
  token: string;
  currentUser: User;
  accessibleDrawers: Drawer[];
  providers: AiModelProvider[];
  presets: ModelPreset[];
  capabilities: SystemCapabilities | null;
  onClose: () => void;
  onCreated: (agent: AgentHubItem) => void;
  onGoChat: (agent: AgentHubItem) => void;
  onGoChannel: (agent: AgentHubItem) => void;
}

const initialPreset = applyRolePreset("default");

export function AgentWizardModal({
  token,
  currentUser,
  accessibleDrawers,
  providers,
  presets,
  capabilities,
  onClose,
  onCreated,
  onGoChat,
  onGoChannel,
}: AgentWizardModalProps) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [rolePresetId, setRolePresetId] = useState<AgentRolePreset>("default");
  const [name, setName] = useState(initialPreset.name);
  const [avatar, setAvatar] = useState(initialPreset.avatar);
  const [systemPrompt, setSystemPrompt] = useState(initialPreset.system_prompt);
  const [selectedSkills, setSelectedSkills] = useState<string[]>(initialPreset.bound_skill_ids_json);
  const [drawerIds, setDrawerIds] = useState<string[]>([]);

  const [useCustomModel, setUseCustomModel] = useState(false);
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
    setRolePresetId(id);
    setName(applied.name);
    setAvatar(applied.avatar);
    setSystemPrompt(applied.system_prompt);
    setSelectedSkills(applied.bound_skill_ids_json);
    setStepError("");
  };

  const toggleSkill = (id: string, checked: boolean) => {
    setSelectedSkills((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const toggleScenario = (id: string, checked: boolean) => {
    setScenarioIds((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const toggleDrawer = (id: string, checked: boolean) => {
    setDrawerIds((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  };

  const buildDraft = (): WizardDraft => ({
    name,
    role_preset: rolePresetId,
    avatar,
    system_prompt: systemPrompt,
    bound_skill_ids_json: selectedSkills,
    default_drawer_ids_json: drawerIds,
    use_custom_model: useCustomModel,
    model_provider_id: useCustomModel ? null : modelProviderId || null,
    custom_base_url: customBaseUrl,
    custom_model_id: customModelId,
    custom_api_protocol: customApiProtocol,
    custom_api_key: customApiKey,
    custom_temperature: customTemperature,
    custom_max_tokens: customMaxTokens,
    scenario_ids: scenarioIds,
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

  const hasCollab = scenarioIds.includes("collab");
  const selectedRole = rolePreset(rolePresetId);

  return (
    <Modal
      label="新建助手"
      className="max-h-[92vh] max-w-3xl overflow-auto rounded-2xl border border-slate-200 bg-white p-6 shadow-xl"
      onClose={handleClose}
    >
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-lg font-bold text-slate-900">
            <Sparkles className="h-5 w-5 text-blue-600" /> 新建助手
          </h3>
          <p className="mt-0.5 text-sm text-slate-500">
            {step === 1 && "第 1 步 / 共 3 步 · 选择角色并命名"}
            {step === 2 && "第 2 步 / 共 3 步 · 技能、抽屉与授权"}
            {step === 3 && "第 3 步 / 共 3 步 · 自动就绪"}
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
              className={cn(
                "flex flex-1 items-center gap-2 rounded-xl border px-3 py-2 text-xs font-semibold",
                active ? "border-blue-400 bg-blue-50 text-blue-700" : finished ? "border-emerald-200 bg-emerald-50 text-emerald-700" : "border-slate-200 bg-white text-slate-500"
              )}
            >
              <span className={cn(
                "flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px]",
                active ? "bg-blue-600 text-white" : finished ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-600"
              )}>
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
            <p className="mt-0.5 text-sm text-slate-500">选择预设角色会自动填入名称、默认提示词与推荐技能，之后都可以修改。</p>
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
                    active ? "border-blue-500 bg-blue-50 shadow-sm" : "border-slate-200 bg-white hover:border-blue-300"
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
              <Input value={name} onChange={(event) => setName(event.target.value)} placeholder="给助手起个名字" maxLength={120} autoFocus />
            </Field>
            <Field label="角色头像标识（自动生成，可留空）">
              <Input value={avatar} onChange={(event) => setAvatar(event.target.value)} placeholder="例如 pm / developer" maxLength={120} />
            </Field>
          </div>
          <Field label="默认提示词 / 人设">
            <Textarea rows={3} value={systemPrompt} onChange={(event) => setSystemPrompt(event.target.value)} placeholder="告诉助手它擅长什么、回答时应遵循什么规则" />
          </Field>
          {stepError && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{stepError}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" onClick={handleClose}>取消</Button>
            <Button icon={<ArrowRight className="h-4 w-4" />} onClick={nextFromStep1}>
              下一步：技能、抽屉与授权
            </Button>
          </div>
        </div>
      )}

      {step === 2 && (
        <div className="mt-5 space-y-5">
          <div>
            <h4 className="text-base font-bold text-slate-900">技能、抽屉与授权</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              为【{name.trim() || "新助手"}】选择默认技能、默认模型、可访问抽屉与白话授权；未勾选的权限不会开放（Fail-Closed）。
            </p>
          </div>

          <section className="space-y-2">
            <div className="text-sm font-bold text-slate-900">默认技能（已按「{selectedRole.label}」预选）</div>
            <div className="grid gap-2 sm:grid-cols-2">
              {SKILL_OPTIONS.map((skill) => {
                const checked = selectedSkills.includes(skill.id);
                return (
                  <label
                    key={skill.id}
                    className={cn(
                      "flex cursor-pointer items-start gap-2 rounded-xl border p-3 text-sm transition",
                      checked ? "border-blue-300 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-200"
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
          </section>

          <section className="space-y-3 rounded-xl border border-slate-200 p-4">
            <div className="text-sm font-bold text-slate-900">默认模型</div>
            <Field label="租户模型池">
              <Select
                value={modelProviderId}
                onChange={(event) => setModelProviderId(event.target.value)}
                disabled={useCustomModel}
              >
                <option value="">继承租户默认推荐模型</option>
                {textProviders.map((provider) => (
                  <option key={provider.id} value={provider.id}>
                    {provider.display_name} · {provider.model_name}
                    {provider.is_default ? "（租户默认）" : ""}
                  </option>
                ))}
              </Select>
            </Field>
            {!useCustomModel && capabilities && !capabilities.has_default_text_model && textProviders.length === 0 && (
              <p className="rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
                当前租户尚未配置默认文本模型；可先创建后由管理员配置，或勾选下方「独立自定义 Key」当场指定模型。
              </p>
            )}
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input type="checkbox" checked={useCustomModel} onChange={(event) => setUseCustomModel(event.target.checked)} />
              改用独立自定义 Key 模型（仅作用于本助手）
            </label>
            {useCustomModel && (
              <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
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
                        <option key={preset.id} value={preset.id}>{preset.name}</option>
                      ))}
                    </Select>
                  </Field>
                )}
                <Field label="接口地址 Base URL">
                  <Input value={customBaseUrl} onChange={(event) => setCustomBaseUrl(event.target.value)} placeholder="https://api.example.com/v1" />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="模型名称 Model ID">
                    <Input value={customModelId} onChange={(event) => setCustomModelId(event.target.value)} placeholder="deepseek-chat" />
                  </Field>
                  <Field label="接口协议">
                    <Select value={customApiProtocol} onChange={(event) => setCustomApiProtocol(event.target.value as typeof customApiProtocol)}>
                      <option value="openai_chat">OpenAI Chat Completions</option>
                      <option value="openai_responses">OpenAI Responses</option>
                    </Select>
                  </Field>
                </div>
                <Field label="私有 API Key（加密保存，不在页面回显）">
                  <Input type="password" autoComplete="new-password" value={customApiKey} onChange={(event) => setCustomApiKey(event.target.value)} placeholder="输入私有 API Key" />
                </Field>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="temperature（0–2，可选）">
                    <Input type="number" step="0.1" min={0} max={2} value={customTemperature} onChange={(event) => setCustomTemperature(event.target.value)} />
                  </Field>
                  <Field label="max_tokens（可选）">
                    <Input type="number" min={1} max={200000} value={customMaxTokens} onChange={(event) => setCustomMaxTokens(event.target.value)} />
                  </Field>
                </div>
                <p className="text-xs text-slate-500">是否允许私有模型 Key 由租户策略决定；如被禁止，后端会明确拦截并提示。</p>
              </div>
            )}
          </section>

          <section className="space-y-3">
            <div>
              <div className="text-sm font-bold text-slate-900">允许它帮我做什么（白话授权）</div>
              <p className="mt-0.5 text-xs text-slate-500">这些卡片只是易读封装，后端会严格落盘 AgentDelegationGrant，并在每次调用时三重校验。</p>
            </div>
            <div className="grid gap-2 sm:grid-cols-2">
              {SCENARIO_CARDS.map((card) => {
                const checked = scenarioIds.includes(card.id);
                return (
                  <label
                    key={card.id}
                    className={cn(
                      "flex cursor-pointer gap-3 rounded-xl border p-3 transition",
                      checked ? "border-blue-400 bg-blue-50" : "border-slate-200 bg-white hover:border-blue-300"
                    )}
                  >
                    <input type="checkbox" className="mt-1" checked={checked} onChange={(event) => toggleScenario(card.id, event.target.checked)} />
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
                  <Input type="number" min={0.1} step={0.1} value={maxCarveGb} onChange={(event) => setMaxCarveGb(event.target.value)} />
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
                      <label key={drawer.id} className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-sm text-slate-700 hover:bg-slate-50">
                        <input type="checkbox" checked={checked} onChange={(event) => toggleDrawer(drawer.id, event.target.checked)} />
                        <span className="truncate">{drawer.name}</span>
                        <span className="ml-auto text-xs text-slate-400">{drawer.drawer_type}</span>
                      </label>
                    );
                  })
                )}
              </div>
            </div>
            <label className="flex cursor-pointer items-start gap-2 rounded-xl border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900">
              <input type="checkbox" className="mt-1" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
              <span>
                我已在 Web 页面显式确认：允许【{name.trim() || "新助手"}】执行以上勾选授权（仅作用于本助手，可随时修改或关闭；未勾选则后端拒绝生效）
              </span>
            </label>
            {scenarioIds.length > 0 && !confirmed && (
              <p className="text-xs text-amber-700">已勾选授权场景，必须同时勾选上方显式确认后才能创建。</p>
            )}
          </section>

          {stepError && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{stepError}</p>}
          <div className="flex flex-wrap justify-between gap-2">
            <Button variant="outline" icon={<ArrowLeft className="h-4 w-4" />} onClick={() => { setStepError(""); setStep(1); }}>
              上一步
            </Button>
            <Button icon={<Sparkles className="h-4 w-4" />} onClick={handleSubmit}>
              创建助手并自动就绪
            </Button>
          </div>
        </div>
      )}

      {step === 3 && (
        <div className="mt-6 space-y-5">
          <div>
            <h4 className="text-base font-bold text-slate-900">自动就绪</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              正在为【{name.trim() || "新助手"}】原子创建人设、绑定模型并初始化授权与技能。
            </p>
          </div>
          <div className="space-y-2" role="status" aria-live="polite">
            {WIZARD_PROGRESS_STEPS.map((label) => (
              <div key={label} className="flex items-center gap-3 rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm">
                {phase === "done" ? (
                  <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white"><Check className="h-4 w-4" /></span>
                ) : phase === "error" ? (
                  <span className="flex h-6 w-6 items-center justify-center rounded-full bg-red-100 text-red-600 text-xs font-bold">!</span>
                ) : (
                  <Spinner className="h-5 w-5 text-blue-600" />
                )}
                <span className="font-medium text-slate-800">{label}</span>
                <span className="ml-auto text-xs text-slate-500">
                  {phase === "done" ? "已完成" : phase === "error" ? "未完成" : "进行中…"}
                </span>
              </div>
            ))}
          </div>

          {phase === "running" && (
            <p className="text-sm text-slate-500">正在调用后端原子创建接口，请稍候（此过程不会伪造成功结果）。</p>
          )}

          {phase === "error" && (
            <>
              <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{submitError || "创建助手失败，请重试"}</p>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="outline" icon={<ArrowLeft className="h-4 w-4" />} onClick={() => { setSubmitError(""); setPhase("idle"); setStep(2); }}>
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
                  <Check className="h-5 w-5" /> 已就绪！
                </div>
                <p className="mt-1 text-sm text-emerald-900">
                  【{createdAgent.name}】已创建完成，角色为「{selectedRole.label}」。接下来可以直接开启对话，或继续配置飞书等通道。
                </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs text-emerald-900">
                  <Badge tone="green">人设已创建</Badge>
                  <Badge tone="green">模型已绑定</Badge>
                  <Badge tone="green">授权与技能已初始化</Badge>
                </div>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <Button size="lg" icon={<MessageSquare className="h-4 w-4" />} onClick={() => onGoChat(createdAgent)}>
                  开启对话
                </Button>
                <Button size="lg" variant="outline" icon={<Bot className="h-4 w-4" />} onClick={() => onGoChannel(createdAgent)}>
                  继续配置通道
                </Button>
              </div>
              <p className="text-center text-xs text-slate-500">
                当前账号：{currentUser.display_name} · 创建人设 → 绑定模型 → 初始化授权与技能 均由后端原子接口完成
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
