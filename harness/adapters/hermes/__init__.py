"""Independent Hermes adapter package (HTTP-only, never imports Kernel)."""
from adapters.hermes.adapter import HermesAdapter, build_feishu_reply_card

__all__ = ['HermesAdapter', 'build_feishu_reply_card']
