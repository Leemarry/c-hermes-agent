import type { ModelPreset } from "@/lib/types";

export function presetFields(preset?: ModelPreset) {
  const custom = !preset || preset.id === "custom_openai";
  const vision = preset?.id === "qwen_vl";
  return {
    provider: custom ? "" : preset.id,
    baseUrl: custom ? "" : preset.base_url,
    apiProtocol: preset?.api_protocol ?? "openai_chat",
    modelId: custom ? "" : preset.model_id,
    modelName: custom ? "" : preset.name,
    slot: vision ? ("vision_vlm" as const) : ("text_llm" as const),
    supportsVision: vision,
    isLocalPrivate: false,
    apiKey: "",
  };
}

export function providerKey(value: string) {
  const key = value.trim().replaceAll(" ", "_");
  return key.startsWith("custom_") ? key : "custom_" + key;
}
