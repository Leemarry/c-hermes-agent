"use client";
import React, { useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Copy, MessageSquare, Plus, Sparkles } from "lucide-react";
import {
  ROLE_PRESET_CARDS, SCENARIO_CARDS, SKILL_OPTIONS, WIZARD_PROGRESS_STEPS, applyRolePreset,
  buildMcpSnippet, buildWizardRequest, rolePreset, type WizardDraft,
} from "@/components/agentHubLogic";
import { AiMark, Badge, Button, CloseButton, Field, InfoTip, Input, Modal, Select, Spinner, Textarea, cn, copyToClipboard } from "@/components/ui";
import { api } from "@/lib/api";
import { drawerTypeLabel } from "@/lib/displayLabels";
import type {
  AgentHubItem, AgentHubWizardRequest, AgentRolePreset, AiModelProvider, Drawer, ModelPreset,
  SystemCapabilities, User, UserModelProfile,
} from "@/lib/types";
interface AgentWizardModalProps {
  token: string; currentUser: User; accessibleDrawers: Drawer[]; discoverableDrawers?: Drawer[]; providers: AiModelProvider[];
  myModels?: UserModelProfile[]; presets: ModelPreset[]; capabilities: SystemCapabilities | null; onClose: () => void;
  onCreated: (agent: AgentHubItem) => void; onMyModelsChanged?: () => void | Promise<void>; onGoChat: (agent: AgentHubItem) => void;
  onGoChannel: (agent: AgentHubItem) => void; onOpenModelsAdmin?: () => void; onOpenChannelsAdmin?: () => void;
  onApplyDrawer?: (drawer: Drawer) => void;
}
const initialPreset = applyRolePreset("default");
const ICON = { className: "h-4 w-4", strokeWidth: 1.75 } as const;
const ICON_SM = { className: "h-3.5 w-3.5", strokeWidth: 1.75 } as const;
function TextField({ label, ...rest }: { label: React.ReactNode } & React.ComponentProps<typeof Input>) {
  return (
    <Field label={label}>
      <Input {...rest} />
    </Field>
  );
}
function SelectField({ label, children, ...rest }: { label: React.ReactNode; children?: React.ReactNode } & React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <Field label={label}>
      <Select {...rest}>{children}</Select>
    </Field>
  );
}
function SimpleCheck({ checked, onChange, className, children }: { checked: boolean; onChange: (checked: boolean) => void; className?: string; children: React.ReactNode }) {
  return (
    <label className={cn("flex cursor-pointer items-start gap-2 text-sm text-slate-700", className)}>
      <input type="checkbox" className="mt-0.5 accent-[#0071e3]" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span>{children}</span>
    </label>
  );
}
function CheckRow({ checked, onChange, title, hint, desc }: { checked: boolean; onChange: (checked: boolean) => void; title: string; hint?: string; desc?: string }) {
  return (
    <label className="ui-row flex cursor-pointer gap-2.5 border-t border-black/[0.05] px-3 py-2.5 first:border-t-0">
      <input type="checkbox" className="mt-0.5 accent-[#0071e3]" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="min-w-0">
        <span className="flex flex-wrap items-center gap-1.5 text-sm font-semibold text-slate-900">
          {title}
          {hint && <span className="text-[11px] font-normal text-slate-500">{hint}</span>}
        </span>
        {desc && <span className="mt-0.5 block text-xs text-slate-500">{desc}</span>}
      </span>
    </label>
  );
}
export function AgentWizardModal({
  token, currentUser, accessibleDrawers, discoverableDrawers = [], providers, myModels = [], presets, capabilities,
  onClose, onCreated, onMyModelsChanged, onGoChat, onGoChannel, onOpenModelsAdmin, onOpenChannelsAdmin, onApplyDrawer,
}: AgentWizardModalProps) {
  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [rolePresetId, setRolePresetId] = useState<AgentRolePreset>("default");
  const [name, setName] = useState(initialPreset.name);
  const [avatar, setAvatar] = useState(initialPreset.avatar);
  const [systemPrompt, setSystemPrompt] = useState(initialPreset.system_prompt);
  const [selectedSkills, setSelectedSkills] = useState<string[]>(initialPreset.bound_skill_ids_json);
  const [drawerIds, setDrawerIds] = useState<string[]>([]);
  const [useCustomModel, setUseCustomModel] = useState(false); const [saveCustomToLibrary, setSaveCustomToLibrary] = useState(true);
  const [customProfileName, setCustomProfileName] = useState(""); const [modelProviderId, setModelProviderId] = useState("");
  const [customBaseUrl, setCustomBaseUrl] = useState(""); const [customModelId, setCustomModelId] = useState("");
  const [customApiProtocol, setCustomApiProtocol] = useState<"openai_chat" | "openai_responses">("openai_chat");
  const [customApiKey, setCustomApiKey] = useState(""); const [customTemperature, setCustomTemperature] = useState("");
  const [customMaxTokens, setCustomMaxTokens] = useState("");
  const [scenarioIds, setScenarioIds] = useState<string[]>([]); const [confirmed, setConfirmed] = useState(false);
  const [maxCarveGb, setMaxCarveGb] = useState("1");
  const [stepError, setStepError] = useState(""); const [phase, setPhase] = useState<"idle" | "running" | "done" | "error">("idle");
  const [submitError, setSubmitError] = useState(""); const [createdAgent, setCreatedAgent] = useState<AgentHubItem | null>(null);
  const [mcpCopied, setMcpCopied] = useState(false);
  const mountedRef = useRef(true);
  useEffect(() => { mountedRef.current = true; return () => { mountedRef.current = false; }; }, []);
  const textProviders = providers.filter((provider) => provider.capability_slot === "text_llm");
  const hasCollab = scenarioIds.includes("collab");
  const selectedRole = rolePreset(rolePresetId);
  const skillEnabled = capabilities?.assistant_features?.skill_install;
  const handleClose = () => { if (phase !== "running") onClose(); };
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
  const setChecked = (setter: React.Dispatch<React.SetStateAction<string[]>>, id: string, checked: boolean) =>
    setter((prev) => (checked ? Array.from(new Set([...prev, id])) : prev.filter((item) => item !== id)));
  const toggleSkill = (id: string, checked: boolean) => { setConfirmed(false); setChecked(setSelectedSkills, id, checked); };
  const toggleScenario = (id: string, checked: boolean) => { setConfirmed(false); setChecked(setScenarioIds, id, checked); };
  const toggleDrawer = (id: string, checked: boolean) => { setConfirmed(false); setChecked(setDrawerIds, id, checked); };
  const buildDraft = (): WizardDraft => ({
    name, role_preset: rolePresetId, avatar, system_prompt: systemPrompt,
    bound_skill_ids_json: skillEnabled ? selectedSkills : [],
    default_drawer_ids_json: drawerIds,
    use_custom_model: useCustomModel, model_provider_id: useCustomModel ? null : modelProviderId || null,
    custom_base_url: customBaseUrl, custom_model_id: customModelId, custom_api_protocol: customApiProtocol,
    custom_api_key: customApiKey, custom_temperature: customTemperature, custom_max_tokens: customMaxTokens,
    scenario_ids: scenarioIds.filter((id) => {
      const scenario = SCENARIO_CARDS.find((card) => card.id === id);
      return !!scenario && (!scenario.feature || capabilities?.assistant_features?.[scenario.feature] === true);
    }),
    drawer_ids: drawerIds, max_carve_gb: maxCarveGb, confirmed_in_web: confirmed,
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
  const submitDraft = () => {
    const built = buildWizardRequest(buildDraft());
    if (!built.ok || !built.payload) {
      setStepError(built.error || "请检查助手创建参数");
      return null;
    }
    setStepError("");
    return built.payload;
  };
  const handleSubmit = () => {
    const payload = submitDraft();
    if (payload) void runCreate(payload);
  };
  const handleRetry = () => {
    const payload = submitDraft();
    if (payload) { void runCreate(payload); return; }
    setPhase("idle");
    setStep(2);
  };
  const nextFromStep1 = () => {
    if (!name.trim()) { setStepError("请先填写助手名称"); return; }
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
  return (
    <Modal label="新建助手" className="max-h-[92vh] max-w-5xl overflow-auto p-6" onClose={handleClose}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-slate-900"><Sparkles {...ICON} className="h-5 w-5 text-[#0071e3]" /> 新建助手</h3>
          <p className="mt-1 text-sm text-slate-500">
            {step === 1 && "第 1 步 / 共 3 步 · 选择角色并命名"}
            {step === 2 && `第 2 步 / 共 3 步 · 模型、${skillEnabled ? "技能、" : ""}抽屉与授权`}
            {step === 3 && "第 3 步 / 共 3 步 · 创建结果"}
          </p>
        </div>
        <CloseButton onClick={handleClose} disabled={phase === "running"} />
      </div>
      <div className="mt-4 flex flex-wrap items-center gap-1.5" aria-label="新建助手步骤">
        {WIZARD_PROGRESS_STEPS.map((label, index) => {
          const number = index + 1;
          const active = step === number;
          const finished = step > number || (step === 3 && phase === "done");
          return (
            <div key={label} aria-current={active ? "step" : undefined} className={cn("flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition", active ? "bg-[#0071e3]/10 text-[#0062c4]" : finished ? "bg-emerald-50 text-emerald-700" : "bg-black/[0.04] text-slate-500")}>
              <span className={cn("flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[11px]", active ? "bg-[#0071e3] text-white" : finished ? "bg-emerald-600 text-white" : "bg-black/[0.07] text-slate-600")}>
                {finished ? <Check className="h-3 w-3" strokeWidth={2} /> : number}
              </span>
              <span className="truncate">{label}</span>
            </div>
          );
        })}
      </div>
      {step === 1 && (
        <div className="mt-5 space-y-4">
          <div>
            <h4 className="ui-title flex items-center gap-1.5">你想让我成为谁？<InfoTip label="选择预设角色会填入名称和默认提示词，之后都可以修改。">选角色会填入名称和提示词</InfoTip></h4>
          </div>
          <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {ROLE_PRESET_CARDS.map((card) => {
              const active = rolePresetId === card.id;
              return (
                <button key={card.id} type="button" aria-pressed={active} onClick={() => selectRole(card.id)} className={cn("ui-row rounded-2xl border p-3 text-left transition", active ? "border-[#0071e3]/50 bg-[#0071e3]/[0.06]" : "border-black/[0.06] bg-white hover:border-black/[0.14]")}>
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
            <TextField label="助手名称" value={name} onChange={(event) => { setName(event.target.value); setConfirmed(false); }} placeholder="给助手起个名字" maxLength={120} autoFocus />
            <TextField label="角色头像标识（自动生成，可留空）" value={avatar} onChange={(event) => setAvatar(event.target.value)} placeholder="例如 pm / developer" maxLength={120} />
          </div>
          <Field label="默认提示词 / 人设">
            <Textarea rows={3} value={systemPrompt} onChange={(event) => setSystemPrompt(event.target.value)} placeholder="告诉助手它擅长什么、回答时应遵循什么规则" />
          </Field>
          {stepError && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{stepError}</p>}
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" onClick={handleClose}>取消</Button>
            <Button icon={<ArrowRight {...ICON} />} onClick={nextFromStep1}> 下一步：模型、{skillEnabled ? "技能、" : ""}抽屉与授权 </Button>
          </div>
        </div>
      )}
      {step === 2 && (
        <div className="mt-5 grid gap-6 xl:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.65fr)]">
          <div className="space-y-5">
            <div>
              <h4 className="ui-title">模型、{skillEnabled ? "技能、" : ""}抽屉与授权</h4>
              <p className="mt-0.5 text-sm text-slate-500"> 为【{name.trim() || "新助手"}】选择默认模型、{skillEnabled ? "技能、" : ""}可访问抽屉与授权范围。只会开放你勾选并在此确认的权限。 </p>
            </div>
            {skillEnabled && (
              <section className="space-y-2">
                <div className="ui-group-label">默认技能（已按「{selectedRole.label}」预选）</div>
                <div className="rounded-2xl border border-black/[0.06]">
                  {SKILL_OPTIONS.map((skill) => (
                    <CheckRow key={skill.id} checked={selectedSkills.includes(skill.id)} onChange={(checked) => toggleSkill(skill.id, checked)} title={skill.label} desc={skill.description} />
                  ))}
                </div>
              </section>
            )}
            <section className="space-y-3">
              <div className="ui-title">默认模型</div>
              <SelectField label="已保存模型（公司模型池 / 我的自定义模型）" value={modelProviderId} disabled={useCustomModel} onChange={(event) => setModelProviderId(event.target.value)}>
                <optgroup label="公司模型池">
                  <option value="">继承租户默认推荐模型</option>
                  {textProviders.map((provider) => (
                    <option key={provider.id} value={provider.id}>{provider.display_name} · {provider.model_name}{provider.is_default ? "（租户默认）" : ""}</option>
                  ))}
                </optgroup>
                {myModels.length > 0 && (
                  <optgroup label="我的自定义模型">
                    {myModels.map((profile) => (
                      <option key={profile.id} value={`my:${profile.id}`}>{profile.name} · {profile.model_id}{profile.api_key_masked ? ` (${profile.api_key_masked})` : ""}</option>
                    ))}
                  </optgroup>
                )}
              </SelectField>
              {!useCustomModel && capabilities && !capabilities.has_default_text_model && textProviders.length === 0 && (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  <span>当前租户尚未配置默认文本模型；可先创建后由管理员配置，或勾选下方「独立自定义 Key」当场指定模型。</span>
                  {onOpenModelsAdmin && (
                    <Button size="xs" variant="outline" onClick={() => { onClose(); onOpenModelsAdmin(); }}>前往模型池 <ArrowRight className="h-3 w-3" strokeWidth={1.75} /></Button>
                  )}
                </div>
              )}
              <SimpleCheck checked={useCustomModel} onChange={setUseCustomModel}>改用独立自定义 Key 模型（仅作用于本助手）</SimpleCheck>
              {useCustomModel && (
                <div className="space-y-3 border-t border-black/[0.05] pt-3">
                  <TextField label="自定义模型名称（保存后便于其他助手选用）" value={customProfileName} onChange={(event) => setCustomProfileName(event.target.value)} placeholder="例如：DeepSeek 个人 Key（留空默认用模型名）" />
                  <SimpleCheck checked={saveCustomToLibrary} onChange={setSaveCustomToLibrary}>同时保存到「我的自定义模型」列表，后续新建或切换助手可直接选用</SimpleCheck>
                  {presets.length > 0 && (
                    <SelectField label="从厂商预设快速填充（可选）" defaultValue="" onChange={(event) => { const preset = presets.find((item) => item.id === event.target.value); if (preset) { setCustomBaseUrl(preset.base_url); setCustomModelId(preset.model_id); setCustomApiProtocol(preset.api_protocol); } }}>
                      <option value="">选择预设自动填入接口地址与模型名</option>
                      {presets.map((preset) => <option key={preset.id} value={preset.id}>{preset.name}</option>)}
                    </SelectField>
                  )}
                  <TextField label="接口地址 Base URL" value={customBaseUrl} onChange={(event) => setCustomBaseUrl(event.target.value)} placeholder="https://api.example.com/v1" />
                  <div className="grid gap-3 sm:grid-cols-2">
                    <TextField label="模型名称 Model ID" value={customModelId} onChange={(event) => setCustomModelId(event.target.value)} placeholder="deepseek-chat" />
                    <SelectField label="接口协议" value={customApiProtocol} onChange={(event) => setCustomApiProtocol(event.target.value as typeof customApiProtocol)}>
                      <option value="openai_chat">OpenAI Chat Completions</option>
                      <option value="openai_responses">OpenAI Responses</option>
                    </SelectField>
                  </div>
                  <TextField label="私有 API Key（加密保存，不在页面回显）" type="password" autoComplete="new-password" value={customApiKey} onChange={(event) => setCustomApiKey(event.target.value)} placeholder="输入私有 API Key" />
                  <div className="grid gap-3 sm:grid-cols-2">
                    <TextField label="temperature（0–2，可选）" type="number" step="0.1" min={0} max={2} value={customTemperature} onChange={(event) => setCustomTemperature(event.target.value)} />
                    <TextField label="max_tokens（可选）" type="number" min={1} max={200000} value={customMaxTokens} onChange={(event) => setCustomMaxTokens(event.target.value)} />
                  </div>
                  <p className="text-xs text-slate-500">是否允许私有模型 Key 由租户策略决定；如被禁止，后端会明确拦截并提示。</p>
                </div>
              )}
            </section>
            <section className="space-y-2">
              <div>
                <div className="ui-title">允许它帮我做什么（白话授权）</div>
                <p className="mt-0.5 text-xs text-slate-500">你选择的权限会按当前账号和抽屉范围生效。</p>
              </div>
              <div className="rounded-2xl border border-black/[0.06]">
                {SCENARIO_CARDS.filter((card) => !card.feature || capabilities?.assistant_features?.[card.feature]).map((card) => (
                  <CheckRow key={card.id} checked={scenarioIds.includes(card.id)} onChange={(checked) => toggleScenario(card.id, checked)} title={card.title} hint={card.hint} desc={card.description} />
                ))}
              </div>
              {hasCollab && (
                <div className="max-w-xs">
                  <TextField label="建协同空间最大划拨额度（GB）" type="number" min={0.1} step={0.1} value={maxCarveGb} onChange={(event) => { setMaxCarveGb(event.target.value); setConfirmed(false); }} />
                </div>
              )}
            </section>
            <section className="space-y-2">
              <div>
                <div className="ui-title flex items-center gap-1.5">可访问抽屉（可选）<InfoTip label="不勾选表示不额外限定抽屉，但仍受你本人实时抽屉权限约束；个人私有抽屉始终仅本人可见。">不选即不额外限定</InfoTip></div>
              </div>
              <div className="max-h-36 overflow-auto rounded-2xl border border-black/[0.06] p-1">
                {accessibleDrawers.length === 0 ? (
                  <p className="px-2 py-1 text-xs text-slate-500">暂无可选抽屉</p>
                ) : accessibleDrawers.map((drawer) => (
                  <label key={drawer.id} className="ui-row flex cursor-pointer items-center gap-2 rounded-xl px-2 py-1.5 text-sm text-slate-700">
                    <input type="checkbox" className="accent-[#0071e3]" checked={drawerIds.includes(drawer.id)} onChange={(event) => toggleDrawer(drawer.id, event.target.checked)} />
                    <span className="truncate">{drawer.name}</span>
                    <span className="ml-auto shrink-0 text-xs text-slate-500">{drawerTypeLabel(drawer.drawer_type)}</span>
                  </label>
                ))}
              </div>
              {discoverableDrawers.length > 0 && (
                <div className="rounded-2xl bg-amber-50/70 px-3 py-2">
                  <p className="text-[11px] font-medium text-amber-900">未加入的抽屉（申请通过后才可授权给助手）</p>
                  <div className="mt-1.5 space-y-1">
                    {discoverableDrawers.map((drawer) => (
                      <div key={drawer.id} className="flex items-center justify-between gap-2 text-xs text-amber-900">
                        <span className="truncate">{drawer.name}</span>
                        {onApplyDrawer && (
                          <Button size="xs" variant="outline" onClick={() => { onClose(); onApplyDrawer(drawer); }}>申请加入</Button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
              <SimpleCheck className="rounded-2xl bg-[#0071e3]/[0.06] px-3 py-2.5 text-blue-900" checked={confirmed} onChange={setConfirmed}>
                我已在 Web 页面显式确认：允许【{name.trim() || "新助手"}】使用以上勾选的权限（仅作用于本助手，可随时修改或关闭）
              </SimpleCheck>
              {scenarioIds.length > 0 && !confirmed && <p className="text-xs text-amber-700">已勾选授权场景，必须同时勾选上方显式确认后才能创建。</p>}
            </section>
            {stepError && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{stepError}</p>}
            <div className="flex flex-wrap justify-between gap-2">
              <Button variant="outline" icon={<ArrowLeft {...ICON} />} onClick={() => { setStepError(""); setConfirmed(false); setStep(1); }}> 上一步 </Button>
              <Button icon={<Sparkles {...ICON} />} onClick={handleSubmit}>创建助手</Button>
            </div>
          </div>
          <aside className="self-start space-y-4 rounded-2xl border border-black/[0.06] p-4">
            <div className="flex items-start gap-2.5">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full border border-black/[0.06] bg-white text-[#1d1d1f]"><AiMark {...ICON} /></span>
              <div>
                <h4 className="ui-title flex items-center gap-1.5">创建后连接助手<InfoTip label="飞书配对和外部 MCP 接入会绑定到新助手。先完成创建，再生成真实配对码或配置接入权限。">先创建，再连接</InfoTip></h4>
              </div>
            </div>
            <section className="space-y-1.5 border-t border-black/[0.05] pt-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-800">飞书机器人</span>
                <Badge tone={capabilities?.feishu_bot_qr_enabled ? "green" : "gray"}>{capabilities?.feishu_bot_qr_enabled ? "通道已开通" : "待管理员开通"}</Badge>
              </div>
              <p className="text-xs leading-5 text-slate-600"> {capabilities?.feishu_bot_qr_enabled ? "创建完成后可启动扫码绑定，配对码由服务端按需生成并设置有效期。" : "管理员配置飞书接入服务后，可在助手详情中启动绑定。"} </p>
              {!capabilities?.feishu_bot_qr_enabled && onOpenChannelsAdmin && (
                <Button className="w-full" size="xs" variant="outline" onClick={() => { onClose(); onOpenChannelsAdmin(); }}>
                  前往通道配置 <ArrowRight className="h-3 w-3" strokeWidth={1.75} />
                </Button>
              )}
            </section>
            <section className="space-y-1.5 border-t border-black/[0.05] pt-3">
              <div className="text-xs font-semibold text-slate-800">外部 Agent · MCP <InfoTip label="配置地址会使用当前站点。复制内容中的令牌是占位文本，需在 Web 授权后替换为已授权令牌。">令牌需 Web 授权后替换</InfoTip></div>
              <Button className="w-full" size="sm" variant="outline" icon={<Copy {...ICON_SM} />} onClick={() => void copyMcpTemplate()}> {mcpCopied ? "配置模板已复制" : "复制 MCP 配置模板"} </Button>
            </section>
            <p className="flex items-center gap-1.5 border-t border-black/[0.05] pt-3 text-xs leading-5 text-blue-900"><InfoTip label="只有你在 Web 页面显式确认的能力和抽屉范围会对助手生效。没有有效授权的 MCP 请求会被拒绝。">仅 Web 显式确认后生效</InfoTip><span>仅 Web 显式确认后生效</span></p>
          </aside>
        </div>
      )}
      {step === 3 && (
        <div className="mt-6 space-y-5">
          <div>
            <h4 className="ui-title">{phase === "running" ? "正在创建助手" : phase === "error" ? "创建未完成" : "创建结果"}</h4>
            <p className="mt-0.5 text-sm text-slate-500">
              {phase === "running" ? `正在创建【${name.trim() || "新助手"}】，请稍候。` : phase === "error" ? "请检查提示后重试，或返回修改设置。" : "助手创建完成。"}
            </p>
          </div>
          <div className="flex items-center gap-3 rounded-2xl border border-black/[0.06] px-4 py-3 text-sm" role="status" aria-live="polite">
            {phase === "done" ? <span className="flex h-6 w-6 items-center justify-center rounded-full bg-emerald-600 text-white"><Check className="h-4 w-4" strokeWidth={2} /></span>
              : phase === "error" ? <span className="flex h-6 w-6 items-center justify-center rounded-full bg-red-100 text-xs font-bold text-red-600">!</span>
              : <Spinner className="h-5 w-5 text-[#0071e3]" />}
            <span className="font-medium text-slate-800">{phase === "done" ? "创建成功" : phase === "error" ? "创建失败" : "正在提交"}</span>
          </div>
          {phase === "error" && (
            <>
              <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{submitError || "创建助手失败，请重试"}</p>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="outline" icon={<ArrowLeft {...ICON} />} onClick={() => { setSubmitError(""); setPhase("idle"); setStep(2); }}> 返回修改 </Button>
                <Button icon={<Plus {...ICON} />} onClick={handleRetry}>重试创建</Button>
              </div>
            </>
          )}
          {phase === "done" && createdAgent && (
            <>
              <div className="rounded-2xl bg-emerald-50 p-4">
                <div className="flex items-center gap-2 text-lg font-bold text-emerald-800"><Check {...ICON} className="h-5 w-5" /> 已创建</div>
                <p className="mt-1 text-sm text-emerald-900"> 【{createdAgent.name}】已创建完成，角色为「{selectedRole.label}」。可以继续使用快问，或前往配置飞书通道。 </p>
                <div className="mt-2 flex flex-wrap gap-2 text-xs text-emerald-900"><Badge tone="green">创建成功</Badge></div>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                <Button size="lg" icon={<MessageSquare {...ICON} />} onClick={() => onGoChat(createdAgent)}>打开快问</Button>
                {capabilities?.feishu_bot_qr_enabled && (
                  <Button size="lg" variant="outline" icon={<AiMark {...ICON} />} onClick={() => onGoChannel(createdAgent)}>继续配置通道</Button>
                )}
              </div>
              <p className="text-center text-xs text-slate-500">创建人：{currentUser.display_name}</p>
            </>
          )}
          {phase === "done" && !createdAgent && (
            <p role="alert" className="rounded-xl bg-amber-50 p-3 text-sm text-amber-800">未收到后端返回的创建结果，请返回重试。</p>
          )}
        </div>
      )}
    </Modal>
  );
}
