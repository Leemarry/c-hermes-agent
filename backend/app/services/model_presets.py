"""Built-in OpenAI-compatible provider templates. Templates never contain credentials."""

from copy import deepcopy

MODEL_PRESETS = (
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_protocol": "openai_chat",
        "model_id": "deepseek-chat",
    },
    {
        "id": "hunyuan",
        "name": "腾讯云混元",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "api_protocol": "openai_chat",
        "model_id": "hunyuan-turbos-latest",
    },
    {
        "id": "qwen_vl",
        "name": "通义千问 / Qwen-VL",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "api_protocol": "openai_chat",
        "model_id": "qwen-vl-max",
    },
    {
        "id": "ollama",
        "name": "Ollama 本地",
        "base_url": "http://host.docker.internal:11434/v1",
        "api_protocol": "openai_chat",
        "model_id": "qwen2.5:7b",
    },
    {
        "id": "custom_openai",
        "name": "自定义 OpenAI 兼容",
        "base_url": "https://api.example.com/v1",
        "api_protocol": "openai_chat",
        "model_id": "your-model-id",
    },
)


def get_model_presets() -> list[dict[str, str]]:
    return deepcopy(list(MODEL_PRESETS))
