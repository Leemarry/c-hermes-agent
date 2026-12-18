"use client";
import React, { useEffect, useState } from "react";
import { Activity, CheckCircle2, Cpu, Eye, EyeOff, Star, XCircle } from "lucide-react";
import { Badge, Button, Card, Field, Input, Select, Skeleton, Textarea, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { AiModelProvider } from "@/lib/types";
interface Props {
token: string;
}
const SLOT_LABELS: Record<string, string> = {
text_llm: "文本编译 & LLM Wiki 槽位",
vision_vlm: "图库多模态识图 (VL) 槽位",
embedding: "语义向量 (Embedding) 槽位",
};
const DEFAULT_JSON = JSON.stringify(
{
provider: "qwen_vl",
base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1",
api_key: "sk-xxx",
api_protocol: "openai_chat",
model: { id: "qwen-vl-max", name: "通义千问 Qwen-VL-Max" },
capability_slot: "vision_vlm",
supports_vision: true,
is_local_private: false,
is_default: true,
},
null,
2
);
const EYE_BTN = "ui-press absolute right-2 top-1/2 -translate-y-1/2 r1 p-1 c4 hb1 ht6";
export function ModelsAdminPanel({ token }: Props) {
const toast = useToast();
const [providers, setProviders] = useState<AiModelProvider[]>([]);
const [loading, setLoading] = useState(true);
const [busy, setBusy] = useState<string | null>(null);
const [inputMode, setInputMode] = useState<"form" | "json">("form");
const [provider, setProvider] = useState("deepseek");
const [baseUrl, setBaseUrl] = useState("https://api.deepseek.com/v1");
const [apiKey, setApiKey] = useState("");
const [showKey, setShowKey] = useState(false);
const [apiProtocol, setApiProtocol] = useState("openai_chat");
const [modelId, setModelId] = useState("deepseek-chat");
const [modelName, setModelName] = useState("DeepSeek V3");
const [slot, setSlot] = useState<"text_llm" | "vision_vlm" | "embedding">("text_llm");
const [supportsVision, setSupportsVision] = useState(true);
const [isLocalPrivate, setIsLocalPrivate] = useState(false);
const [jsonInput, setJsonInput] = useState(DEFAULT_JSON);
const [probeResult, setProbeResult] = useState<{ status: string; message: string } | null>(null);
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
const handleInlineTest = () =>
run("probe", async () => {
setProbeResult(null);
try {
setProbeResult(
await api.testInlineModel(token, {
provider, base_url: baseUrl, api_key: apiKey, api_protocol: apiProtocol,
model_id: modelId, model_name: modelName, capability_slot: slot,
supports_vision: supportsVision, is_local_private: isLocalPrivate,
})
);
} catch (e) {
setProbeResult({ status: "error", message: (e as Error).message || "连通性检测失败" });
}
});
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
parsed.is_default = asDefault || Boolean(parsed.is_default);
saved = await api.importModelJson(token, parsed);
} else {
saved = await api.saveModelProvider(token, {
provider, base_url: baseUrl, api_key: apiKey, api_protocol: apiProtocol,
model_id: modelId, model_name: modelName, capability_slot: slot,
supports_vision: supportsVision, is_local_private: isLocalPrivate, is_default: asDefault,
});
}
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
const formBusy = busy === "save" || busy === "save-default";
return (
<div className="ui-fade-in v5">
<Card className="p-6">
<div className="f fw ic jb g3">
<div>
<h2 className="f ic g2 text-lg f7 c9">
<Cpu className="h-5 w-5 cb" /> 自定义模型底座
</h2>
<p className="m1 tx c5">
支持 DeepSeek / 腾讯混元 / 通义千问 VL / Ollama 等 OpenAI 兼容协议；保存时会自动为 provider 添加 <code>custom_</code> 前缀避免冲突。
</p>
</div>
<div className="f r2 b b2 s50 p-1 tm" role="tablist" aria-label="配置输入方式">
{(["form", "json"] as const).map((m) => (
<button
key={m} type="button" role="tab" aria-selected={inputMode === m} onClick={() => setInputMode(m)}
className={cn(
"ui-press r1 px-4 pv fm ta d1",
inputMode === m ? "bw c9 ss ring-1 ring-slate-200/70" : "c6 ht9"
)}
>
{m === "form" ? "表单输入" : "JSON 输入"}
</button>
))}
</div>
</div>
{inputMode === "form" ? (
<div className="ui-fade-in mt-5 v3">
<div className="gd gc g3 md:grid-cols-2">
<Field label="provider（保存自动加 custom_ 前缀）">
<Input value={provider} onChange={(e) => setProvider(e.target.value)} disabled={formBusy}
placeholder="请输入自定义模型 provider，例如 deepseek / hunyuan / qwen_vl" />
</Field>
<Field label="能力槽位 (capability_slot)">
<Select value={slot} onChange={(e) => setSlot(e.target.value as typeof slot)} disabled={formBusy}>
<option value="text_llm">文本整理 & LLM Wiki (text_llm)</option>
<option value="vision_vlm">图库多模态识图 (vision_vlm)</option>
<option value="embedding">语义向量模型 (embedding)</option>
</Select>
</Field>
</div>
<Field label="base_url">
<Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} disabled={formBusy} placeholder="请输入自定义模型 base_url" />
</Field>
<div className="gd gc g3 md:grid-cols-2">
<Field label="api_key（加密存储）">
<div className="relative">
<Input type={showKey ? "text" : "password"} value={apiKey} onChange={(e) => setApiKey(e.target.value)}
disabled={formBusy} placeholder="请输入自定义模型 api_key" className="pr-10" />
<button type="button" tabIndex={-1} onClick={() => setShowKey((v) => !v)}
aria-label={showKey ? "隐藏 api_key" : "显示 api_key"} title={showKey ? "隐藏 api_key" : "显示 api_key"} className={EYE_BTN}>
{showKey ? <EyeOff className="hx wx" /> : <Eye className="hx wx" />}
</button>
</div>
</Field>
<Field label="api 协议">
<Select value={apiProtocol} onChange={(e) => setApiProtocol(e.target.value)} disabled={formBusy}>
<option value="openai_chat">openai_chat (OpenAI Chat Completions 兼容)</option>
<option value="openai_responses">openai_responses (Responses API)</option>
</Select>
</Field>
</div>
<div className="gd gc g3 md:grid-cols-2">
<Field label="model.id">
<Input value={modelId} onChange={(e) => setModelId(e.target.value)} disabled={formBusy} placeholder="请输入自定义模型 model.id" />
</Field>
<Field label="model.name">
<Input value={modelName} onChange={(e) => setModelName(e.target.value)} disabled={formBusy} placeholder="请输入自定义模型 model.name" />
</Field>
</div>
<div className="f fw gap-5 pt-1 tx c7">
<label className="f cp ic g2">
<input type="checkbox" checked={supportsVision} onChange={(e) => setSupportsVision(e.target.checked)} className="hx wx" />
<span>支持多模态看图 / OCR（未单配视觉模型时自动兼任图库识图）</span>
</label>
<label className="f cp ic g2">
<input type="checkbox" checked={isLocalPrivate} onChange={(e) => setIsLocalPrivate(e.target.checked)} className="hx wx" />
<span>标记为内网/本地私有合规模型（可用于设置为 `local_only` 的保密抽屉）</span>
</label>
</div>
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
<Button variant="outline" size="lg" loading={busy === "probe"} icon={<Activity className="hx wx" />} onClick={() => void handleInlineTest()}>
{busy === "probe" ? "正在检测连通性…" : "连通性检测"}
</Button>
)}
<Button variant="primary-soft" size="lg" className="py-2.5" loading={busy === "save"} disabled={busy === "save-default"} onClick={() => void handleSave(false)}>
保存配置
</Button>
<Button variant="primary" size="lg" className="py-2.5" loading={busy === "save-default"} disabled={busy === "save"} onClick={() => void handleSave(true)}>
添加为默认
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
const failed = Boolean(p.last_test_status) && !ok;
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
</div>
);
}