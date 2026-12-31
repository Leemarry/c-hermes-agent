"""Standalone test bootstrap for massage_store business service.

Static/unit tests always run. Full cross-service integration tests require a running
Kernel + Harness + a dedicated test database, and are opt-in via RUN_BUSINESS_INTEGRATION=1
(they were written for the old same-process host and are kept for the next integration pass).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

MODULE_ROOT = Path(__file__).resolve().parents[1]
if str(MODULE_ROOT) not in sys.path:
    sys.path.insert(0, str(MODULE_ROOT))

_INTEGRATION_FILES = {
    'test_ai_triage.py',
    'test_isolation.py',
    'test_mcp_delegation.py',
    'test_module_switch.py',
    'test_state_machine.py',
}

collect_ignore = [] if os.environ.get('RUN_BUSINESS_INTEGRATION') == '1' else sorted(_INTEGRATION_FILES)
