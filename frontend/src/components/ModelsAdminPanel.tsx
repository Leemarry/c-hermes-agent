"use client";
import React, { useEffect, useState } from "react";
import { Activity, CheckCircle2, Cpu, Eye, EyeOff, Star, XCircle } from "lucide-react";
import { Badge, Button, Card, Field, Input, Select, Skeleton, Textarea, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import { presetFields, providerKey } from "./modelPresetLogic";
import { PromptTemplatesCard } from "./PromptTemplatesCard";
import type { AiModelProvider, ModelPreset } from "@/lib/types";
interface Props {
token: string;
}
const SLOT_LABELS: Record<string, string> = {
text_llm: "文本与知识整理",
vision_vlm: "图片识别",
embedding: "语义检索",
};
const DEFAULT_JSON = JSON.stringify({
  provider: "", base_url: "", api_key: "", api_protocol: "openai_chat",
  model: { id: "", name: "" }, capability_slot: "text_llm",
  supports_vision: false, is_local_private: false, is_default: false,
}, null, 2);
const EYE_BTN = "ui-press absolute right-2 top-1/2 -translate-y-1/2 r1 p-1 c4 hb1 ht6";
export function ModelsAdminPanel({ token }: Props) {
const toast = useToast();
const [providers, setProviders] = useState<AiModelProvider[]>([]);
const [loading, setLoading] = useState(true);
const [busy, setBusy] = useState<string | null>(null);
const [inputMode, setInputMode] = useState<"form" | "json">("form");
const [provider, setProvider] = useState("");
const [baseUrl, setBaseUrl] = useState("");
const [apiKey, setApiKey] = useState("");
const [showKey, setShowKey] = useState(false);
const [apiProtocol, setApiProtocol] = useState("openai_chat");
const [modelId, setModelId] = useState("");
const [modelName, setModelName] = useState("");
const [slot, setSlot] = useState<"text_llm" | "vision_vlm" | "embedding">("text_llm");
const [supportsVision, setSupportsVision] = useState(false);
const [isLocalPrivate, setIsLocalPrivate] = useState(false);
const [jsonInput, setJsonInput] = useState(DEFAULT_JSON);
const [probeResult, setProbeResult] = useState<{ status: string; message: string } | null>(null);
const [presets, setPresets] = useState<ModelPreset[]>([]);
const [presetId, setPresetId] = useState("");
useEffect(() => {
  let active = true;
  api.modelPresets(token).then(
    (items) => { if (active) setPresets(items); },
    () => { if (active) setPresets([]); },
  );
  return () => { active = false; };
}, [token]);
function choosePreset(id: string) {
  const fields = presetFields(presets.find((item) => item.id === id));
  setPresetId(id);
  setProvider(fields.provider);
  setBaseUrl(fields.baseUrl);
  setApiProtocol(fields.apiProtocol);
  setModelId(fields.modelId);
  setModelName(fields.modelName);
  setSlot(fields.slot);
  setSupportsVision(fields.supportsVision);
  setIsLocalPrivate(fields.isLocalPrivate);
  setApiKey(fields.apiKey);
  setShowKey(false);
  setProbeResult(null);
}
const loadProviders = async (silent = false) => {
if (!silent) setLoading(true);
try {
setProviders(await api.listModelProviders(token));
} catch (err) {
toast.error((err as Error).message || "加载模型列表失败");
} finally {
setLoading(false);
}
};
useEffect(() => {
void loadProviders();
}, []);
const run = async (key: string, fn: () => Promise<void>) => {
if (busy) return;
setBusy(key);
try {
await fn();
} finally {
setBusy(null);
}
};
const formPayload = {
  provider, base_url: baseUrl, api_key: apiKey, api_protocol: apiProtocol,
  model_id: modelId, model_name: modelName, capability_slot: slot,
  supports_vision: supportsVision, is_local_private: isLocalPrivate,
};
async function probe() {
  setProbeResult(null);
  try {
    const result = await api.testInlineModel(token, formPayload);
    setProbeResult(result);
    return result.status === "ok";
  } catch {
    setProbeResult({ status: "error", message: "连接失败，请检查服务地址和密钥。" });
    return false;
  }
}
function confirmUpdate(name: string) {
  const current = providers.find((p) => p.provider_key === providerKey(name));
  return !current || window.confirm("即将更新已有模型「" + current.model_name + "」，使用它的助手也会受影响。确认更新？");
}
function switchMode(next: "form" | "json") {
  if (next === inputMode) return;
  if (inputMode === "json" && jsonInput !== DEFAULT_JSON &&
      !window.confirm("切换后将清空未保存的 JSON 配置。继续吗？")) return;
  setInputMode(next);
  setProbeResult(null);
  setShowKey(false);
  setApiKey("");
  setJsonInput(DEFAULT_JSON);
}
const handleSave = (asDefault: boolean) =>
run(asDefault ? "save-default" : "save", async () => {
try {
let saved: AiModelProvider;
if (inputMode === "json") {
let parsed: Record<string, unknown>;
try {
parsed = JSON.parse(jsonInput);
} catch {
throw new Error("JSON 格式有误，请检查逗号或引号是否闭合");
}
if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error("请输入 JSON 对象");
if (!confirmUpdate(String(parsed.provider || "custom_openai"))) return;
parsed.is_default = asDefault || Boolean(parsed.is_default);
saved = await api.importModelJson(token, parsed);
} else {
if (!confirmUpdate(provider)) return;
if (asDefault && !(await probe())) return;
saved = await api.saveModelProvider(token, { ...formPayload, is_default: asDefault });
}
setApiKey("");
setShowKey(false);
setJsonInput(DEFAULT_JSON);
setProbeResult(null);
toast.success(`已保存自定义模型 ${saved.provider_key} (${saved.model_name})`);
await loadProviders(true);
} catch (e) {
toast.error(`保存失败：${(e as Error).message}`);
}
});
const handleTestSaved = (p: AiModelProvider) =>
run(`test-${p.id}`, async () => {
try {
const updated = await api.testSavedModel(token, p.id);
await loadProviders(true);
if (updated.last_test_status === "ok") toast.success(`【${p.model_name}】连通性检测通过`);
else toast.error(`【${p.model_name}】检测失败：${updated.last_test_message || updated.last_test_status}`);
} catch (e) {
toast.error((e as Error).message || "连通性检测失败");
}
});
const handleSetDefault = (p: AiModelProvider) =>
run(`default-${p.id}`, async () => {
try {
await api.setDefaultModel(token, p.id);
toast.success(`已将【${p.model_name}】设为默认模型`);
await loadProviders(true);
} catch (e) {
toast.error((e as Error).message || "设置默认模型失败");
}
});
const formBusy = busy !== null;
const incomplete = inputMode === "form" && ![provider, baseUrl, modelId, modelName].every((v) => v.trim());
const custom = presetId === "custom_openai";
return (
<div className="ui-fade-in v5">
<Card className="p-6">
<div className="f fw ic jb g3">
<div>
<h2 className="f ic g2 text-lg f7 c9">
<Cpu className="h-5 w-5 cb" /> 接入模型
</h2>
<p className="m1 tx c5">
选择模型服务，填写密钥，检测通过后再设为默认。
</p>
</div>
<div className="f r2 b b2 s50 p-1 tm" role="tablist" aria-label="配置输入方式">
{(["form", "json"] as const).map((m) => (
<button
key={m} type="button" role="tab" aria-selected={inputMode === m} disabled={formBusy} onClick={() => switchMode(m)}
className={cn(
"ui-press r1 px-4 pv fm ta d1",
inputMode === m ? "bw c9 ss ring-1 ring-slate-200/70" : "c6 ht9"
)}
>
{m === "form" ? "使用向导" : "高级 JSON"}
</button>
))}
</div>
</div>
{inputMode === "form" ? (
<div className="ui-fade-in mt-5 v3" onChange={() => setProbeResult(null)}>
<Field label="选择模型服务">
<Select value={presetId} onChange={(e) => choosePreset(e.target.value)} disabled={formBusy}>
<option value="">请选择服务</option>
{!presets.some((item) => item.id === "custom_openai") && <option value="custom_openai">手动填写</option>}
{presets.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
</Select>
</Field>
<Field label="主要用途">
<Select value={slot} onChange={(e) => {
  setSlot(e.target.value as typeof slot);
  if (e.target.value === "embedding") setSupportsVision(false);
}} disabled={formBusy}>
{Object.entries(SLOT_LABELS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
</Select>
</Field>
<div className="gd gc g3 md:grid-cols-2">
<Field label="模型 ID">
<Input value={modelId} onChange={(e) => setModelId(e.target.value)} disabled={formBusy} placeholder="填写服务商的模型 ID" />
</Field>
<Field label="显示名称">
<Input value={modelName} onChange={(e) => setModelName(e.target.value)} disabled={formBusy} placeholder="例如，部门知识助手" />
</Field>
</div>
<details key={presetId} open={custom} className="v3">
<summary className="cp tm c7">高级设置</summary>
<Field label="配置标识（同名会更新已有配置）">
<Input value={provider} onChange={(e) => setProvider(e.target.value)} disabled={formBusy} placeholder="例如 team_chat" />
</Field>
<Field label="服务地址">
<Input value={baseUrl} onChange={(e) => {
  setBaseUrl(e.target.value);
  setApiKey("");
  setShowKey(false);
  setIsLocalPrivate(false);
}} disabled={formBusy} placeholder="https://…/v1" />
</Field>
<Field label="接口协议">
<Select value={apiProtocol} onChange={(e) => setApiProtocol(e.target.value)} disabled={formBusy}>
<option value="openai_chat">常用兼容接口（Chat Completions）</option>
<option value="openai_responses">Responses API</option>
</Select>
</Field>
<div className="f fw gap-5 pt-1 tx c7">
<label className="f cp ic g2">
<input type="checkbox" disabled={formBusy || slot === "embedding"} checked={supportsVision} onChange={(e) => setSupportsVision(e.target.checked)} className="hx wx" />
<span>支持多模态看图 / OCR（未单配视觉模型时自动兼任图库识图）</span>
</label>
<label className="f cp ic g2">
<input type="checkbox" disabled={formBusy} checked={isLocalPrivate} onChange={(e) => setIsLocalPrivate(e.target.checked)} className="hx wx" />
<span>标记为内网/本地私有合规模型（可用于设置为 `local_only` 的保密抽屉）</span>
</label>
</div>
</details>
{baseUrl && <p className="tx c5 break-all">请求将发送至 {baseUrl}</p>}
<Field label="服务密钥（加密保存）">
<div className="relative">
<Input type={showKey ? "text" : "password"} value={apiKey} onChange={(e) => setApiKey(e.target.value)}
disabled={formBusy} placeholder="填写服务商提供的 API Key" className="pr-10" />
<button type="button" onClick={() => setShowKey((v) => !v)}
aria-label={showKey ? "隐藏 密钥" : "显示 密钥"} title={showKey ? "隐藏 密钥" : "显示 密钥"} className={EYE_BTN}>
{showKey ? <EyeOff className="hx wx" /> : <Eye className="hx wx" />}
</button>
</div>
</Field>
<p className="tx c5">切换服务、地址或输入方式将清空输入的密钥。新增模型请使用不同的配置标识。</p>
</div>
) : (
<div className="ui-fade-in m4">
<Textarea rows={11} value={jsonInput} onChange={(e) => setJsonInput(e.target.value)} disabled={formBusy}
className="r3 bg-slate-950 p-4 f0 tx ce3 disabled:opacity-70" />
</div>
)}
{probeResult && (
<div
className={cn(
"ui-fade-in m4 f ic g2 r2 b px-4 y2 tm",
probeResult.status === "ok" ? "border-emerald-200 be50 text-emerald-800" : "border-red-200 br50 text-red-800"
)}
>
{probeResult.status === "ok" ? <CheckCircle2 className="hx wx s0" /> : <XCircle className="hx wx s0" />}
<span>{probeResult.message}</span>
</div>
)}
<div className="mt-5 gd gc g3 sm:grid-cols-3">
{inputMode === "form" && (
<Button variant="outline" size="lg" disabled={formBusy || incomplete} loading={busy === "probe"} icon={<Activity className="hx wx" />} onClick={() => void run("probe", async () => { await probe(); })}>
{busy === "probe" ? "正在检测连通性…" : "连通性检测"}
</Button>
)}
<Button variant="primary-soft" size="lg" className="py-2.5" loading={busy === "save"} disabled={formBusy || incomplete} onClick={() => void handleSave(false)}>
保存配置
</Button>
<Button variant="primary" size="lg" className="py-2.5" loading={busy === "save-default"} disabled={formBusy || incomplete} onClick={() => void handleSave(true)}>
{inputMode === "form" ? "测试连通并设为默认" : "保存并设为默认"}
</Button>
</div>
</Card>
<Card className="p-5">
<h3 className="f7 c9">已接入模型列表</h3>
<div className="mt-3 dv ds1">
{loading ? (
<div className="v3 y2">
{[0, 1].map((i) => (
<div key={i} className="f ic jb g3">
<div className="f1 v2">
<Skeleton className="hx w-1/3" />
<Skeleton className="hy w-2/3" />
</div>
<Skeleton className="h-7 w-24" />
</div>
))}
</div>
) : providers.length === 0 ? (
<p className="py-6 tcc tm c4">暂未配置模型，请在上方添加 DeepSeek / 混元 / Qwen-VL 等模型。</p>
) : (
providers.map((p) => {
const ok = p.last_test_status === "ok";
const failed = p.last_test_status === "failed" || p.last_test_status === "error";
return (
<div key={p.id} className="-mx-2 f fw ic jb g3 r2 p2 y3 tm tc hb7">
<div>
<div className="f fw ic g2">
<span className="f6 c9">{p.model_name}</span>
<code className="rd s1 p1 y1 tx c7">{p.provider_key}</code>
<Badge tone="indigo">{SLOT_LABELS[p.capability_slot] || p.capability_slot}</Badge>
{p.supports_vision && p.capability_slot !== "embedding" && <Badge tone="purple">支持看图/OCR</Badge>}
{p.is_default && <Badge tone="green"><Star className="hy wy" /> 当前默认</Badge>}
{p.is_local_private && <span className="rf bg-slate-800 p2 y1 tx cw">内网合规</span>}
</div>
<div className="m1 f fw ic gap-x-1 tx c5">
model.id: {p.model_id} · {p.base_url} · Key: {p.api_key_masked || "未设置"} · 状态：
<Badge tone={ok ? "green" : failed ? "red" : "gray"} className="text-[11px]">
<span className={cn("h-1.5 w-1.5 rf", ok ? "bg-emerald-500" : failed ? "bg-red-500" : "bg-slate-400")} />
{ok ? "检测通过" : failed ? "检测失败" : "未检测"}
</Badge>
{p.last_test_message && <span className="text-slate-400">({p.last_test_message})</span>}
</div>
</div>
<div className="f g2">
<Button variant="outline" loading={busy === `test-${p.id}`} disabled={busy === `default-${p.id}`} onClick={() => void handleTestSaved(p)}>
连通性检测
</Button>
{!p.is_default && (
<Button variant="dark" loading={busy === `default-${p.id}`} disabled={busy === `test-${p.id}`} onClick={() => void handleSetDefault(p)}>
设为默认
</Button>
)}
</div>
</div>
);
})
)}
</div>
</Card>
<PromptTemplatesCard token={token} />
</div>
);
}