"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2, Save, Wifi } from "lucide-react";
import { Button, Input, Modal, Select, useToast } from "@/components/ui";
import {
  buildAgentModelUpdate,
  modelFormFromAgent,
  type ModelFormState,
} from "@/components/agentHubLogic";
import { api } from "@/lib/api";
import type { AgentHubItem, AiModelProvider, ChatAssistant, ModelPreset, UserModelProfile } from "@/lib/types";

interface ChatAssistantModelModalProps {
  token: string;
  assistant: ChatAssistant;
  onClose: () => void;
  onSaved: () => void;
  onOpenModelsAdmin?: () => void;
}

const EMPTY_FORM: ModelFormState = {
  mode: "pool",
  provider_id: "",
  base_url: "",
  model_id: "",
  api_protocol: "openai_chat",
  api_key: "",
  clear_api_key: false,
  temperature: "",
  max_tokens: "",
};

export function ChatAssistantModelModal({
  token,
  assistant,
  onClose,
  onSaved,
  onOpenModelsAdmin,
}: ChatAssistantModelModalProps) {
  const toast = useToast();
  const isBuiltin = assistant.kind === "builtin";
  const mountId = assistant.mount_id || "";
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [providers, setProviders] = useState<AiModelProvider[]>([]);
  const [myModels, setMyModels] = useState<UserModelProfile[]>([]);
  const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [agent, setAgent] = useState<AgentHubItem | null>(null);
  const [form, setForm] = useState<ModelFormState>(EMPTY_FORM);
  const [defaultProviderId, setDefaultProviderId] = useState("");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError("");
    const tasks: Array<Promise<void>> = [
      api
        .listModelProviders(token)
        .then((rows) => {
          if (cancelled) return;
          const list = Array.isArray(rows) ? rows : [];
          setProviders(list);
          const textList = list.filter((row) => row.capability_slot === "text_llm");
          const current = textList.find((row) => row.is_default)?.id || textList[0]?.id || "";
          setDefaultProviderId((prev) => prev || current);
        })
        .catch((err) => {
          if (!cancelled) setError(err instanceof Error ? err.message : "读取模型列表失败");
        }),
    ];
    if (!isBuiltin && mountId) {
      tasks.push(
        api.listMyModels(token).then((rows) => {
          if (!cancelled) setMyModels(Array.isArray(rows) ? rows : []);
        }).catch(() => {}),
        api.modelPresets(token).then((rows) => {
          if (!cancelled) setPresets(Array.isArray(rows) ? rows : []);
        }).catch(() => {}),
        api.listAgentHub(token).then((rows) => {
          if (cancelled) return;
          const found = (Array.isArray(rows) ? rows : []).find((item) => item.mount_id === mountId) || null;
          setAgent(found);
          if (found) setForm(modelFormFromAgent(found));
        }).catch((err) => {
          if (!cancelled) setError(err instanceof Error ? err.message : "读取助手模型配置失败");
        }),
      );
    }
    Promise.all(tasks).finally(() => {
      if (!cancelled) setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [assistant.id, isBuiltin, mountId, token]);

  const textProviders = useMemo(
    () => providers.filter((row) => row.capability_slot === "text_llm"),
    [providers],
  );

  const patch = (next: Partial<ModelFormState>) => {
    setError("");
    setNotice("");
    setForm((prev) => ({ ...prev, ...next }));
  };

  const handleSaveDefault = async () => {
    if (!defaultProviderId || saving) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      await api.setDefaultModel(token, defaultProviderId);
      const changed = textProviders.find((row) => row.id === defaultProviderId);
      setNotice(`已将「${changed?.display_name || changed?.model_name || "所选模型"}」设为快问默认文本模型`);
      toast.success("默认文本模型已更新");
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存默认模型失败");
    } finally {
      setSaving(false);
    }
  };

  const handleTestDefault = async () => {
    if (!defaultProviderId || testing) return;
    setTesting(true);
    setError("");
    setNotice("");
    try {
      const result = await api.testSavedModel(token, defaultProviderId);
      setNotice(result.last_test_message || (result.last_test_status === "ok" ? "连通性检测通过" : "检测完成"));
    } catch (err) {
      setError(err instanceof Error ? err.message : "连通性检测失败");
    } finally {
      setTesting(false);
    }
  };

  const handleSaveMount = async () => {
    if (!mountId || saving) return;
    const built = buildAgentModelUpdate(form);
    if (!built.ok || !built.payload) {
      setError(built.error || "模型配置不合法");
      return;
    }
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const updated = await api.updateAgentHubModel(token, mountId, built.payload);
      setAgent(updated);
      setForm(modelFormFromAgent(updated));
      setNotice(`已更新【${assistant.name}】的模型配置并立即生效`);
      toast.success("模型配置已保存");
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存模型配置失败");
    } finally {
      setSaving(false);
    }
  };

  const handleTestMount = async () => {
    if (!mountId || testing) return;
    const built = buildAgentModelUpdate(form);
    if (!built.ok || !built.payload) {
      setError(built.error || "模型配置不合法");
      return;
    }
    setTesting(true);
    setError("");
    setNotice("");
    try {
      const result = await api.testAgentHubModel(token, mountId, built.payload);
      setNotice(result.message || "连通性检测通过");
      toast.success("模型连通性检测通过");
    } catch (err) {
      setError(err instanceof Error ? err.message : "连通性检测失败");
    } finally {
      setTesting(false);
    }
  };

  const title = `调整「${assistant.name}」的模型`;
  return (
    <Modal onClose={onClose} label={title} className="max-w-lg">
      <div className="space-y-4 p-5">
        <div>
          <h2 className="text-base font-semibold text-slate-900">{title}</h2>
          <p className="mt-1 text-xs text-slate-500">
            {isBuiltin
              ? "快问内置助手使用公司默认文本模型；修改后仅影响默认文本生成，不改变权限隔离。"
              : "只调整当前助手的模型来源，保存后立即生效；不会影响其他助手。"}
          </p>
        </div>

        {loading ? (
          <div className="flex items-center gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3 py-3 text-xs text-slate-500">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />正在读取当前模型配置…
          </div>
        ) : isBuiltin ? (
          <div className="space-y-3">
            {textProviders.length === 0 ? (
              <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-3 text-xs leading-5 text-amber-900">
                <p>公司模型池还没有可用的文本模型。</p>
                {onOpenModelsAdmin ? (
                  <Button size="xs" variant="outline" onClick={onOpenModelsAdmin}>
                    去模型池配置后回来
                  </Button>
                ) : (
                  <p>请先让有模型池管理权限的同事配置公司文本模型。</p>
                )}
              </div>
            ) : (
              <>
                <label className="block text-xs font-medium text-slate-600">
                  公司默认文本模型
                  <Select
                    aria-label="选择默认文本模型"
                    className="mt-1"
                    value={defaultProviderId}
                    onChange={(event) => {
                      setDefaultProviderId(event.target.value);
                      setNotice("");
                      setError("");
                    }}
                    disabled={saving || testing}
                  >
                    {textProviders.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.display_name} · {provider.model_name}
                        {provider.is_default ? "（当前默认）" : ""}
                      </option>
                    ))}
                  </Select>
                </label>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outline" onClick={() => void handleTestDefault()} disabled={saving || testing || !defaultProviderId}>
                    {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wifi className="h-3.5 w-3.5" />}
                    测试连通性
                  </Button>
                  <Button size="sm" onClick={() => void handleSaveDefault()} disabled={saving || testing || !defaultProviderId}>
                    {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                    保存并生效
                  </Button>
                </div>
              </>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => patch({ mode: "pool" })}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${form.mode === "pool" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600"}`}
              >
                使用公司模型池
              </button>
              <button
                type="button"
                onClick={() => patch({ mode: "custom" })}
                className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${form.mode === "custom" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600"}`}
              >
                独立自定义 Key
              </button>
            </div>
            {form.mode === "pool" ? (
              <label className="block text-xs font-medium text-slate-600">
                公司文本模型池
                <Select
                  aria-label="选择公司模型池"
                  className="mt-1"
                  value={form.provider_id}
                  onChange={(event) => patch({ provider_id: event.target.value })}
                  disabled={saving || testing}
                >
                  <optgroup label="公司模型池">
                    <option value="">跟随公司默认模型（无需单独选）</option>
                    {textProviders.map((provider) => (
                      <option key={provider.id} value={provider.id}>
                        {provider.display_name} · {provider.model_name}
                      </option>
                    ))}
                  </optgroup>
                  {myModels.length > 0 && (
                    <optgroup label="我的自定义模型">
                      {myModels.map((profile) => (
                        <option key={profile.id} value={`my:${profile.id}`}>
                          {profile.name} · {profile.model_id}
                        </option>
                      ))}
                    </optgroup>
                  )}
                </Select>
              </label>
            ) : (
              <div className="space-y-2.5 rounded-xl border border-slate-200 p-3">
                {presets.length > 0 && (
                  <label className="block text-xs font-medium text-slate-600">
                    快速填充预设
                    <Select
                      aria-label="快速填充模型预设"
                      className="mt-1"
                      value=""
                      onChange={(event) => {
                        const preset = presets.find((item) => item.id === event.target.value);
                        if (preset) {
                          patch({
                            base_url: preset.base_url || "",
                            model_id: preset.model_id || "",
                            api_protocol: preset.api_protocol === "openai_responses" ? "openai_responses" : "openai_chat",
                          });
                        }
                      }}
                      disabled={saving}
                    >
                      <option value="">选择预设自动填入</option>
                      {presets.map((preset) => (
                        <option key={preset.id} value={preset.id}>{preset.name || preset.model_id || preset.id}</option>
                      ))}
                    </Select>
                  </label>
                )}
                <Input
                  aria-label="模型接口地址"
                  className="ui-input-sm"
                  value={form.base_url}
                  onChange={(event) => patch({ base_url: event.target.value })}
                  placeholder="https://api.example.com/v1"
                  disabled={saving}
                />
                <Input
                  aria-label="模型名称"
                  className="ui-input-sm"
                  value={form.model_id}
                  onChange={(event) => patch({ model_id: event.target.value })}
                  placeholder="deepseek-chat"
                  disabled={saving}
                />
                <Select
                  aria-label="模型接口协议"
                  className="ui-input-sm"
                  value={form.api_protocol}
                  onChange={(event) => patch({ api_protocol: event.target.value as ModelFormState["api_protocol"] })}
                  disabled={saving}
                >
                  <option value="openai_chat">OpenAI Chat Completions</option>
                  <option value="openai_responses">OpenAI Responses</option>
                </Select>
                <Input
                  aria-label="独立自定义 Key"
                  type="password"
                  autoComplete="new-password"
                  className="ui-input-sm"
                  value={form.api_key}
                  onChange={(event) => patch({ api_key: event.target.value })}
                  placeholder={agent?.has_api_key ? "已保存密钥（留空保持不变）" : "填写模型服务密钥"}
                  disabled={saving}
                />
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="outline" onClick={() => void handleTestMount()} disabled={saving || testing || !agent}>
                {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Wifi className="h-3.5 w-3.5" />}
                测试连通性
              </Button>
              <Button size="sm" onClick={() => void handleSaveMount()} disabled={saving || testing || !agent}>
                {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                保存并生效
              </Button>
            </div>
          </div>
        )}

        {error && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{error}</p>}
        {notice && !error && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">{notice}</p>}

        <div className="flex justify-end">
          <Button size="sm" variant="outline" onClick={onClose}>关闭</Button>
        </div>
      </div>
    </Modal>
  );
}
