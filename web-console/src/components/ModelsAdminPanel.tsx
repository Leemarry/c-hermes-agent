"use client";
import React, { useEffect, useState } from "react";
import { Activity, CheckCircle2, Cpu, Eye, EyeOff, Star, XCircle } from "lucide-react";
import { Badge, Button, Card, Field, InfoTip, Input, Select, Skeleton, Textarea, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { presetFields, providerKey } from "./modelPresetLogic";
import type { AiModelProvider, ModelPreset } from "@/lib/types";
interface Props { token: string; }
const SLOT_LABELS: Record<string, string> = { text_llm: "文本与知识整理", vision_vlm: "图片识别", embedding: "语义检索", rerank: "语义精排" };
const DEFAULT_JSON = JSON.stringify({ provider: "", base_url: "", api_key: "", api_protocol: "openai_chat", model: { id: "", name: "" }, capability_slot: "text_llm", supports_vision: false, is_local_private: false, is_default: false }, null, 2);
type Slot = "text_llm" | "vision_vlm" | "embedding" | "rerank";
type ModelFields = { provider: string; baseUrl: string; apiKey: string; apiProtocol: string; modelId: string; modelName: string; slot: Slot; supportsVision: boolean; isLocalPrivate: boolean };
const EMPTY_FIELDS: ModelFields = { provider: "", baseUrl: "", apiKey: "", apiProtocol: "openai_chat", modelId: "", modelName: "", slot: "text_llm", supportsVision: false, isLocalPrivate: false };
function readJsonObject(text: string): Record<string, unknown> {
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { throw new Error("JSON 格式有误，请检查逗号或引号是否闭合"); }
  if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error("请输入 JSON 对象");
  return parsed as Record<string, unknown>;
}
function CheckRow({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: (next: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-xs text-[#666668]"><input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} className="h-4 w-4" /><span>{label}</span></label>
  );
}
function ProviderRow({ p, busy, onTest, onDefault }: { p: AiModelProvider; busy: string | null; onTest: () => void; onDefault: () => void }) {
  const ok = p.last_test_status === "ok";
  const failed = p.last_test_status === "failed" || p.last_test_status === "error";
  return (
    <div className="ui-row flex flex-wrap items-center justify-between gap-3 px-2 py-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-semibold text-[#111112]">{p.model_name}</span>
          <code className="rounded-md bg-black/[0.04] px-1.5 py-0.5 text-[11px] text-[#666668]">{p.provider_key}</code>
          <Badge tone="indigo">{SLOT_LABELS[p.capability_slot] || p.capability_slot}</Badge>
          {p.supports_vision && p.capability_slot !== "embedding" && p.capability_slot !== "rerank" && <Badge tone="purple">支持看图/OCR</Badge>}
          {p.is_default && <Badge tone="green"><Star className="h-3 w-3" strokeWidth={1.75} /> 当前默认</Badge>}
          {p.is_local_private && <span className="ui-chip">内网合规</span>}
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-x-1 text-xs text-[#8e8e93]">
          model.id: {p.model_id} · {p.base_url} · Key: {p.api_key_masked || "未设置"} · 状态：
          <Badge tone={ok ? "green" : failed ? "red" : "gray"}>
            <span className={cn("h-1.5 w-1.5 rounded-full", ok ? "bg-emerald-500" : failed ? "bg-red-500" : "bg-slate-400")} />{ok ? "检测通过" : failed ? "检测失败" : "未检测"}
          </Badge>
          {p.last_test_message && <span>({p.last_test_message})</span>}
        </div>
      </div>
      <div className="flex shrink-0 gap-2">
        <Button variant="outline" size="xs" loading={busy === `test-${p.id}`} disabled={busy === `default-${p.id}`} onClick={onTest}>连通性检测</Button>
        {!p.is_default && <Button variant="dark" size="xs" loading={busy === `default-${p.id}`} disabled={busy === `test-${p.id}`} onClick={onDefault}>设为默认</Button>}
      </div>
    </div>
  );
}
export function ModelsAdminPanel({ token }: Props) {
  const toast = useToast();
  const [providers, setProviders] = useState<AiModelProvider[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null);
  const [inputMode, setInputMode] = useState<"form" | "json">("form");
  const [fields, setFields] = useState<ModelFields>(EMPTY_FIELDS);
  const [showKey, setShowKey] = useState(false);
  const [jsonInput, setJsonInput] = useState(DEFAULT_JSON);
  const [probeResult, setProbeResult] = useState<{ status: string; message: string } | null>(null);
  const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [presetId, setPresetId] = useState("");
  const { provider, baseUrl, apiKey, apiProtocol, modelId, modelName, slot, supportsVision, isLocalPrivate } = fields;
  const update = (patch: Partial<ModelFields>) => setFields((prev) => ({ ...prev, ...patch }));
  useEffect(() => {
    let active = true;
    api.modelPresets(token).then( (items) => { if (active) setPresets(items); }, () => { if (active) setPresets([]); }, );
    return () => { active = false; };
  }, [token]);
  function choosePreset(id: string) {
    const f = presetFields(presets.find((item) => item.id === id));
    setPresetId(id);
    update({ provider: f.provider, baseUrl: f.baseUrl, apiProtocol: f.apiProtocol, modelId: f.modelId, modelName: f.modelName, slot: f.slot, supportsVision: f.supportsVision, isLocalPrivate: f.isLocalPrivate });
    setProbeResult(null);
  }
  function changeSlot(next: Slot) {
    update({ slot: next, supportsVision: next === "embedding" || next === "rerank" ? false : supportsVision });
  }
  const loadProviders = async (silent = false) => {
    if (!silent) setLoading(true);
    try { setProviders(await api.listModelProviders(token)); }
    catch (err) { toast.error((err as Error).message || "加载模型列表失败"); }
    finally { setLoading(false); }
  };
  useEffect(() => { void loadProviders(); }, []);
  const run = async (key: string, fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(key);
    try { await fn(); } finally { setBusy(null); }
  };
  const resolvedModelName = modelName.trim() || modelId.trim();
  const resolvedProvider = provider.trim() || modelId.trim();
  const formPayload = {
    provider: resolvedProvider,
    base_url: baseUrl.trim(),
    api_key: apiKey,
    api_protocol: apiProtocol,
    model_id: modelId.trim(),
    model_name: resolvedModelName,
    capability_slot: slot,
    supports_vision: supportsVision,
    is_local_private: isLocalPrivate,
  };
  function parseJsonPayload(): Record<string, unknown> {
    const parsed = readJsonObject(jsonInput);
    const modelObj = (parsed.model && typeof parsed.model === "object" ? parsed.model : {}) as Record<string, unknown>;
    return {
      provider: String(parsed.provider || "custom_openai"),
      base_url: String(parsed.base_url || ""),
      api_key: String(parsed.api_key || ""),
      api_protocol: String(parsed.api_protocol || parsed.protocol || "openai_chat"),
      model_id: String(parsed.model_id || modelObj.id || ""),
      model_name: String(parsed.model_name || modelObj.name || parsed.model_id || modelObj.id || "Model"),
      capability_slot: String(parsed.capability_slot || "text_llm"),
      supports_vision: Boolean(parsed.supports_vision ?? true),
      is_local_private: Boolean(parsed.is_local_private ?? false),
    };
  }
  async function probe() {
    setProbeResult(null);
    try {
      const payload = inputMode === "json" ? parseJsonPayload() : formPayload;
      if (!String(payload.base_url || "").trim() || !String(payload.model_id || "").trim()) {
        setProbeResult({ status: "error", message: "请先填写 base_url 和 model.id 后再检测连通性。" });
        return false;
      }
      const result = await api.testInlineModel(token, payload);
      setProbeResult(result);
      return result.status === "ok";
    } catch (e) {
      setProbeResult({ status: "error", message: (e as Error).message || "连接失败，请检查服务地址和密钥。" });
      return false;
    }
  }
  function confirmUpdate(name: string) {    const current = providers.find((p) => p.provider_key === providerKey(name));
    return !current || window.confirm("即将更新已有模型「" + current.model_name + "」，使用它的助手也会受影响。确认更新？");
  }
  function switchMode(next: "form" | "json") {
    if (next === inputMode) return;
    if (inputMode === "json" && jsonInput !== DEFAULT_JSON && !window.confirm("切换后将清空未保存的 JSON 配置。继续吗？")) return;
    setInputMode(next);
    setProbeResult(null);
    setShowKey(false);
    update({ apiKey: "" });
    setJsonInput(DEFAULT_JSON);
  }
  const handleSave = (asDefault: boolean) =>
    run(asDefault ? "save-default" : "save", async () => {
      try {
        let saved: AiModelProvider;
        if (inputMode === "json") {
          const parsed = readJsonObject(jsonInput);
          if (!confirmUpdate(String(parsed.provider || "custom_openai"))) return;
          parsed.is_default = asDefault || Boolean(parsed.is_default);
          saved = await api.importModelJson(token, parsed);
        } else {
          if (!confirmUpdate(resolvedProvider)) return;
          if (asDefault && !(await probe())) return;
          saved = await api.saveModelProvider(token, { ...formPayload, is_default: asDefault });
        }
        setShowKey(false);
        update({ apiKey: "" });
        setJsonInput(DEFAULT_JSON);
        setProbeResult(null);
        toast.success(`已保存自定义模型 ${saved.provider_key} (${saved.model_name})`);
        await loadProviders(true);
      } catch (e) { toast.error(`保存失败：${(e as Error).message}`); }
    });
  const handleTestSaved = (p: AiModelProvider) =>
    run(`test-${p.id}`, async () => {
      try {
        const updated = await api.testSavedModel(token, p.id);
        await loadProviders(true);
        if (updated.last_test_status === "ok") toast.success(`【${p.model_name}】连通性检测通过`);
        else toast.error(`【${p.model_name}】检测失败：${updated.last_test_message || updated.last_test_status}`);
      } catch (e) { toast.error((e as Error).message || "连通性检测失败"); }
    });
  const handleSetDefault = (p: AiModelProvider) =>
    run(`default-${p.id}`, async () => {
      try {
        await api.setDefaultModel(token, p.id);
        toast.success(`已将【${p.model_name}】设为默认模型`);
        await loadProviders(true);
      } catch (e) { toast.error((e as Error).message || "设置默认模型失败"); }
    });
  const formBusy = busy !== null;
  const incomplete = inputMode === "form" && (!baseUrl.trim() || !modelId.trim());
  const actionsDisabled = formBusy || incomplete;
  return (
    <div className="ui-fade-in space-y-4">
      <Card className="p-6">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-1.5">
            <h2 className="flex items-center gap-2 whitespace-nowrap text-lg font-bold tracking-tight text-[#111112]">
              <Cpu className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} /> 接入模型
            </h2>
            <InfoTip label="直接填接口地址、模型 ID 和 API Key，点「连通性检测」通过即可保存设为全公司默认。">直接填接口地址、模型 ID 和 API Key，点「连通性检测」通过即可保存设为全公司默认。</InfoTip>
          </div>
          <div role="tablist" aria-label="配置输入方式" className="inline-flex shrink-0 gap-0.5 rounded-full bg-black/[0.05] p-[3px]">
            {(["form", "json"] as const).map((m) => (
              <button key={m} type="button" role="tab" aria-selected={inputMode === m} disabled={formBusy} onClick={() => switchMode(m)} className={cn("ui-tab disabled:opacity-50", inputMode === m && "ui-tab-active")}>
                {m === "form" ? "使用向导" : "高级 JSON"}
              </button>
            ))}
          </div>
        </div>
        {inputMode === "form" ? (
          <div className="ui-fade-in mt-5 space-y-3" onChange={() => setProbeResult(null)}>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Field label="选择模型服务（快捷预设，可选）">
                <Select value={presetId} onChange={(e) => choosePreset(e.target.value)} disabled={formBusy}>
                  <option value="">直接手动填写（或选常用预设）</option>
                  {!presets.some((item) => item.id === "custom_openai") && <option value="custom_openai">手动填写（OpenAI 兼容）</option>}
                  {presets.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
                </Select>
              </Field>
              <Field label="主要用途">
                <Select value={slot} onChange={(e) => changeSlot(e.target.value as Slot)} disabled={formBusy}>
                  {Object.entries(SLOT_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
                </Select>
              </Field>
            </div>
            <Field label="接口地址 Base URL（必填）">
              <Input value={baseUrl} onChange={(e) => update({ baseUrl: e.target.value })} disabled={formBusy} placeholder="https://api.example.com/v1" />
            </Field>
            <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
              <Field label="模型 ID（必填）">
                <Input value={modelId} onChange={(e) => update({ modelId: e.target.value })} disabled={formBusy} placeholder="填写服务商的模型 ID" />
              </Field>
              <Field label="显示名称（可选，留空自动用模型 ID）">
                <Input value={modelName} onChange={(e) => update({ modelName: e.target.value })} disabled={formBusy} placeholder="例如，公司默认文本模型" />
              </Field>
            </div>
            <Field label="服务密钥 API Key（加密保存）">
              <div className="relative">
                <Input type={showKey ? "text" : "password"} value={apiKey} onChange={(e) => update({ apiKey: e.target.value })} disabled={formBusy} placeholder="填写服务商提供的 API Key" className="pr-10" />
                <button type="button" onClick={() => setShowKey((v) => !v)} aria-label={showKey ? "隐藏 密钥" : "显示 密钥"} title={showKey ? "隐藏 密钥" : "显示 密钥"} className="ui-icon-btn absolute right-1 top-1/2 h-8 w-8 -translate-y-1/2">
                  {showKey ? <EyeOff className="h-4 w-4" strokeWidth={1.75} /> : <Eye className="h-4 w-4" strokeWidth={1.75} />}
                </button>
              </div>
            </Field>
            <details>
              <summary className="cursor-pointer select-none text-xs font-medium text-[#666668] transition-colors hover:text-[#111112]">高级设置（接口协议、配置标识与合规标记，可选）</summary>
              <div className="mt-3 space-y-3">
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  <Field label="接口协议">
                    <Select value={apiProtocol} onChange={(e) => update({ apiProtocol: e.target.value })} disabled={formBusy}>
                      <option value="openai_chat">常用兼容接口（Chat Completions）</option>
                      <option value="openai_responses">Responses API</option>
                    </Select>
                  </Field>
                  <Field label="配置标识（可选，留空自动生成；同名会覆盖）">
                    <Input value={provider} onChange={(e) => update({ provider: e.target.value })} disabled={formBusy} placeholder="留空自动使用模型 ID" />
                  </Field>
                </div>
                <div className="flex flex-wrap gap-x-5 gap-y-2">
                  <CheckRow label="支持多模态看图 / OCR（未单配视觉模型时自动兼任图库识图）" checked={supportsVision} disabled={formBusy || slot === "embedding" || slot === "rerank"} onChange={(v) => update({ supportsVision: v })} />
                  <CheckRow label="标记为内网/本地私有合规模型（可用于设置为 `local_only` 的保密空间）" checked={isLocalPrivate} disabled={formBusy} onChange={(v) => update({ isLocalPrivate: v })} />
                </div>
              </div>
            </details>
            {incomplete ? (
              <div className="flex items-center gap-1.5 text-xs text-[#666668]">
                <InfoTip label="填写「接口地址 Base URL」和「模型 ID」后，下方「连通性检测」和保存按钮即可点击。">填写「接口地址 Base URL」和「模型 ID」后，下方「连通性检测」和保存按钮即可点击。</InfoTip>
                <span className="whitespace-nowrap">先填接口地址与模型 ID</span>
              </div>
            ) : (
              <p className="break-all text-xs text-[#666668]">请求将发送至 {baseUrl.trim()}</p>
            )}
          </div>
        ) : (
          <div className="ui-fade-in mt-4">
            <Textarea rows={11} value={jsonInput} onChange={(e) => setJsonInput(e.target.value)} disabled={formBusy} className="rounded-xl bg-[#f5f5f7] p-4 font-mono text-xs leading-relaxed disabled:opacity-70" />
          </div>
        )}
        {probeResult && (
          <div className={cn("ui-fade-in mt-4 flex items-center gap-2 rounded-2xl px-4 py-2.5 text-sm", probeResult.status === "ok" ? "bg-emerald-50 text-emerald-800" : "bg-red-50 text-red-700")}>
            {probeResult.status === "ok" ? <CheckCircle2 className="h-4 w-4 shrink-0" strokeWidth={1.75} /> : <XCircle className="h-4 w-4 shrink-0" strokeWidth={1.75} />}
            <span>{probeResult.message}</span>
          </div>
        )}
        <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Button variant="outline" size="lg" disabled={actionsDisabled} loading={busy === "probe"} icon={<Activity className="h-4 w-4" strokeWidth={1.75} />} onClick={() => void run("probe", async () => { await probe(); })}>
            {busy === "probe" ? "正在检测连通性…" : "连通性检测"}
          </Button>
          <Button variant="primary-soft" size="lg" loading={busy === "save"} disabled={actionsDisabled} onClick={() => void handleSave(false)}>保存配置</Button>
          <Button variant="primary" size="lg" loading={busy === "save-default"} disabled={actionsDisabled} onClick={() => void handleSave(true)}>
            {inputMode === "form" ? "测试连通并设为默认" : "保存并设为默认"}
          </Button>
        </div>
      </Card>
      <Card className="p-5">
        <h3 className="text-sm font-semibold text-[#111112]">已接入模型列表</h3>
        <div className="mt-3 divide-y divide-black/[0.05]">
          {loading ? (
            <div className="space-y-3 py-2">
              {[0, 1].map((i) => (
                <div key={i} className="flex items-center justify-between gap-3">
                  <div className="flex-1 space-y-2"><Skeleton className="h-4 w-1/3" /><Skeleton className="h-3 w-2/3" /></div>
                  <Skeleton className="h-7 w-24" />
                </div>
              ))}
            </div>
          ) : providers.length === 0 ? (
            <p className="py-6 text-center text-sm text-[#8e8e93]">暂未配置模型，请在上方添加 DeepSeek / 混元 / Qwen-VL 等模型。</p>
          ) : (
            providers.map((p) => <ProviderRow key={p.id} p={p} busy={busy} onTest={() => void handleTestSaved(p)} onDefault={() => void handleSetDefault(p)} />)
          )}
        </div>
      </Card>
    </div>
  );
}
