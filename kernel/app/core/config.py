from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.platform_limits import default_limit

_DEV_DEFAULT_SECRETS = (
    'dev-change-me-in-production-drawer-hub-secret-key',
    'dev-internal-service-token-change-me',
    'Admin@123456',
    'minioadmin123',
    'drawer_hub_secret',
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')
    app_env: str = 'development'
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
    hermes_runtime_url: str = ''
    assistant_timeout_seconds: int = 900
    public_base_url: str = ''
    enable_channel_runtime: bool = False
    default_user_quota_bytes: int = Field(default_factory=lambda: default_limit('default_user_quota_gb') * 1024 * 1024 * 1024)
    org_public_quota_bytes: int = Field(default_factory=lambda: default_limit('org_public_quota_gb') * 1024 * 1024 * 1024)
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
    kernel_delegate_llm_to_harness: bool = False
    collab_external_callback_secret: str = ''
    cors_origins: list[str] = [
        'http://localhost:3100',
        'http://127.0.0.1:3100',
        'http://localhost:3000',
    ]

    def validate_production_security(self) -> None:
        """Fail fast when APP_ENV=production boots with default dev secrets or weak passwords."""
        if (self.app_env or '').strip().lower() not in {'prod', 'production'}:
            return
        violations: list[str] = []
        if self.jwt_secret_key in _DEV_DEFAULT_SECRETS or len(self.jwt_secret_key) < 32:
            violations.append('JWT_SECRET_KEY')
        if self.internal_service_token in _DEV_DEFAULT_SECRETS or len(self.internal_service_token) < 32:
            violations.append('INTERNAL_SERVICE_TOKEN')
        if self.bootstrap_admin_password in _DEV_DEFAULT_SECRETS or len(self.bootstrap_admin_password) < 10:
            violations.append('BOOTSTRAP_ADMIN_PASSWORD')
        if self.minio_secret_key in _DEV_DEFAULT_SECRETS:
            violations.append('MINIO_SECRET_KEY')
        if 'drawer_hub_secret' in self.database_url:
            violations.append('DATABASE_URL')
        if violations:
            raise RuntimeError(
                '生产环境禁止使用开发默认密钥/弱口令启动，请通过环境变量注入强密钥：' + ', '.join(violations)
            )

    @property
    def effective_hermes_url(self) -> str:
        return (self.hermes_agent_url or 'http://hermes-agent:8080').rstrip('/')

    @property
    def effective_hermes_runtime_url(self) -> str:
        return (self.hermes_runtime_url or self.effective_hermes_url).rstrip('/')


@lru_cache
def get_settings() -> Settings:
    return Settings()
