from __future__ import annotations

import uuid
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_TENANT_ID = uuid.UUID('00000000-0000-0000-0000-000000000001')
DEFAULT_TENANT_ID_STR = str(DEFAULT_TENANT_ID)


class BusinessSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    module_id: str = 'massage_store'
    service_version: str = '0.1.0'
    database_url: str = 'postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub_massage'
    kernel_base_url: str = 'http://api:8000'
    harness_base_url: str = 'http://harness:8200'
    public_api_base_url: str = ''
    public_web_entry_url: str = ''
    internal_service_token: str = 'dev-internal-service-token-change-me'
    request_timeout_seconds: float = 30.0


@lru_cache
def get_business_settings() -> BusinessSettings:
    return BusinessSettings()
