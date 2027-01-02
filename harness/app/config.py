from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.platform_limits import default_limit

_DEV_DEFAULT_SECRETS = (
    'dev-internal-service-token-change-me',
    'drawer_hub_secret',
)


class HarnessSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    app_env: str = 'development'
    app_name: str = 'c-p Agent Harness'
    app_version: str = '0.2.0'
    api_v1_prefix: str = '/api/v1'
    harness_database_url: str = 'postgresql+asyncpg://drawer_hub:drawer_hub_secret@db:5432/drawer_hub_harness'
    kernel_base_url: str = 'http://api:8000'
    internal_service_token: str = 'dev-internal-service-token-change-me'
    # Kernel's privacy-gated search may synchronously call the default text_llm
    # (45s timeout) and embedding model (30s timeout) before replying, so the
    # Harness-side HTTP budget must exceed that worst case instead of aborting
    # a still-healthy Kernel request at 30s.
    request_timeout_seconds: float = 90.0
    max_search_hits: int = 8

    # 可选：本地/测试直连模型（不写入数据库，不落日志）。优先级低于 Kernel 模型配置台。
    llm_base_url: str = ''
    llm_api_key: str = ''
    llm_model_id: str = ''
    llm_timeout_seconds: float = Field(default_factory=lambda: float(default_limit('upstream_llm_timeout_seconds', 180)))
    # Concurrency limit for parallel W1 task_execute runs (protects local / small servers).
    max_concurrent_task_runs: int = Field(default_factory=lambda: default_limit('max_concurrent_task_runs', 3))
    # Full-capability open-source Hermes Agent runtime endpoint (read-only /opt/hermes sandbox pool).
    hermes_agent_url: str = ''
    redis_url: str = ''
    max_concurrent_hermes_turns: int = Field(default_factory=lambda: default_limit('max_concurrent_hermes_turns', 8))

    # Collaboration run orchestration (LangGraph + AsyncPostgresSaver).
    # The checkpointer may only connect to the Harness-owned database above, never Kernel DB.
    harness_checkpointer_pool_size: int = 5
    # Fail fast if PostgreSQL checkpointer is unreachable; set HARNESS_ALLOW_INMEMORY_CHECKPOINTER=1
    # only for local unit/dev runs that explicitly accept losing checkpoints on restart.
    harness_allow_inmemory_checkpointer: bool = False
    collab_proposal_ttl_minutes: int = Field(default_factory=lambda: default_limit('proposal_ttl_hours', 24) * 60)
    collab_max_tasks: int = Field(default_factory=lambda: default_limit('collab_max_tasks', 12))
    # Max proposal rounds per run: round 1 drafts, each counter_propose re-drafts (1 -> 2 -> 3).
    collab_max_proposal_rounds: int = 3
    # Guardrail for automatic queued follow-up runs after a completed run.
    collab_max_auto_continue: int = Field(default_factory=lambda: default_limit('collab_max_auto_continue', 5))
    # Optional cost estimation rates (in CNY cents per 1M tokens). Left at 0 so cost_cents stays None
    # unless explicitly configured by the operator (never fabricate fake prices).
    llm_input_cost_per_1m_cents: float = 0.0
    llm_output_cost_per_1m_cents: float = 0.0
    # SSE live stream heartbeat / persisted-event poll interval (also the worst-case
    # cross-worker delivery latency when no in-process bus wake-up arrives).
    collab_sse_heartbeat_seconds: float = 15.0

    def validate_production_security(self) -> None:
        if (self.app_env or '').strip().lower() not in {'prod', 'production'}:
            return
        violations: list[str] = []
        if self.internal_service_token in _DEV_DEFAULT_SECRETS or len(self.internal_service_token) < 32:
            violations.append('INTERNAL_SERVICE_TOKEN')
        if 'drawer_hub_secret' in self.harness_database_url:
            violations.append('HARNESS_DATABASE_URL')
        if violations:
            raise RuntimeError(
                '生产环境 Harness 禁止使用开发默认密钥启动，请通过环境变量注入强密钥：' + ', '.join(violations)
            )

    def harness_psycopg_dsn(self) -> str:
        """Return a psycopg-v3 DSN for the Harness-owned database only.

        ``HARNESS_DATABASE_URL`` is SQLAlchemy/asyncpg flavoured (``postgresql+asyncpg://``).
        LangGraph's ``AsyncPostgresSaver`` uses psycopg v3, so strip the driver suffix.
        """
        url = (self.harness_database_url or '').strip()
        for prefix in ('postgresql+asyncpg://', 'postgresql+psycopg://', 'postgres+psycopg://'):
            if url.startswith(prefix):
                return 'postgresql://' + url[len(prefix):]
        return url


@lru_cache
def get_harness_settings() -> HarnessSettings:
    return HarnessSettings()
