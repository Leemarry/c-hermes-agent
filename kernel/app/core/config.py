from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')
    app_name: str = 'Enterprise Drawer & LLM Wiki Hub'
    app_version: str = '0.2.0'
    api_v1_prefix: str = '/api/v1'
    debug: bool = False
    database_url: str = 'postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub'
    redis_url: str = 'redis://redis:6379/0'
    minio_endpoint: str = 'minio:9000'
    minio_access_key: str = 'minioadmin'
    minio_secret_key: str = 'minioadmin123'
    minio_bucket: str = 'drawer-assets'
    minio_secure: bool = False
    jwt_secret_key: str = 'dev-change-me-in-production-drawer-hub-secret-key'
    jwt_algorithm: str = 'HS256'
    jwt_expire_minutes: int = 60 * 24 * 7
    model_encryption_key: str | None = None
    hermes_agent_url: str = ''
    hermes_agent_key: str = ''
    hermes_runtime_url: str = ''
    hermes_runtime_key: str = ''
    hermes_feishu_url: str = 'http://hermes-agent:8080'
    assistant_timeout_seconds: int = 900
    hermes_feishu_key: str = ''
    public_base_url: str = ''
    enable_channel_runtime: bool = False
    feishu_oauth_app_id: str = ''
    feishu_oauth_app_secret: str = ''
    feishu_oauth_redirect_uri: str = ''
    feishu_oauth_authorize_url: str = 'https://accounts.feishu.cn/open-apis/authen/v1/authorize'
    feishu_oauth_api_base: str = 'https://open.feishu.cn/open-apis'
    identity_oauth_ttl_seconds: int = 600
    default_user_quota_bytes: int = 10 * 1024 * 1024 * 1024
    org_public_quota_bytes: int = 100 * 1024 * 1024 * 1024
    bootstrap_admin_username: str = 'admin'
    bootstrap_admin_password: str = 'Admin@123456'
    bootstrap_admin_display_name: str = '总监管'
    bootstrap_admin_email: str = 'admin@company.local'
    bootstrap_seed_demo_users: bool = False
    bootstrap_demo_subadmin_password: str = ''
    bootstrap_demo_user_password: str = ''
    enabled_biz: str = ''
    biz_default_enabled_for_tenants: bool = False
    internal_service_token: str = 'dev-internal-service-token-change-me'
    harness_base_url: str = 'http://harness:8200'
    cors_origins: list[str] = [
        'http://localhost:3100',
        'http://127.0.0.1:3100',
        'http://localhost:3000',
    ]

    @property
    def effective_hermes_url(self) -> str:
        return (
            self.hermes_agent_url or self.hermes_feishu_url or 'http://hermes-agent:8080'
        ).rstrip('/')

    @property
    def effective_hermes_key(self) -> str:
        return self.hermes_agent_key or self.hermes_feishu_key

    @property
    def effective_hermes_runtime_url(self) -> str:
        return (self.hermes_runtime_url or self.effective_hermes_url).rstrip('/')

    @property
    def effective_hermes_runtime_key(self) -> str:
        return self.hermes_runtime_key or self.effective_hermes_key


@lru_cache
def get_settings() -> Settings:
    return Settings()
