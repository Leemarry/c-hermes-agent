from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class HarnessSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_name: str = 'c-p Agent Harness'
    app_version: str = '0.2.0'
    api_v1_prefix: str = '/api/v1'
    harness_database_url: str = 'postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub_harness'
    kernel_base_url: str = 'http://api:8000'
    internal_service_token: str = 'dev-internal-service-token-change-me'
    request_timeout_seconds: float = 30.0
    max_search_hits: int = 8

    # 可选：本地/测试直连模型（不写入数据库，不落日志）。优先级低于 Kernel 模型配置台。
    llm_base_url: str = ''
    llm_api_key: str = ''
    llm_model_id: str = ''
    llm_timeout_seconds: float = 45.0


@lru_cache
def get_harness_settings() -> HarnessSettings:
    return HarnessSettings()
