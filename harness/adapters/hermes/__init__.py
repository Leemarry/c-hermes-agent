"""Independent Hermes execution engine adapter package (HTTP-only, never imports Kernel)."""
from adapters.hermes.adapter import (
    ExecutionEngineAdapter,
    HermesAdapter,
    HermesAgentAdapter,
    build_feishu_reply_card,
)

__all__ = [
    'ExecutionEngineAdapter',
    'HermesAdapter',
    'HermesAgentAdapter',
    'build_feishu_reply_card',
]
