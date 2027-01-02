"""Facade re-exporting pure-Python Office / PDF / XMind deliverable builders and visual QA."""
from __future__ import annotations

from app.office_artifacts_base import (
    OFFICE_MIME_TYPES,
    DeliverableBlock,
    parse_deliverable_blocks,
)
from app.office_artifacts_docs import build_docx_bytes, build_xlsx_bytes
from app.office_artifacts_pdf import build_pdf_bytes, visual_self_check_deliverable
from app.office_artifacts_slides import build_pptx_bytes, build_xmind_bytes

__all__ = [
    'DeliverableBlock',
    'OFFICE_MIME_TYPES',
    'build_docx_bytes',
    'build_pdf_bytes',
    'build_pptx_bytes',
    'build_xlsx_bytes',
    'build_xmind_bytes',
    'parse_deliverable_blocks',
    'visual_self_check_deliverable',
]
