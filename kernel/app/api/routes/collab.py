"""REST routes aggregator for collaborative space goals, tasks, AI runs, proposals, templates, and todos.

Prefix: /api/v1/drawers/{drawer_id}/collab
Strictly aligned with contracts/collab-contracts-spec.md.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes.collab_goals_routes import router as _goals_router
from app.api.routes.collab_proposals_routes import router as _proposals_router
from app.api.routes.collab_runs_routes import router as _runs_router
from app.api.routes.collab_tasks_routes import router as _tasks_router
from app.api.routes.collab_templates import (
    MAX_TEMPLATES_PER_DRAWER,
    _BUILTIN_FLOW_TEMPLATES,
    router as _templates_router,
)
from app.api.routes.collab_todos_and_webhooks import (
    _claim_external_callback_once,
    _verify_external_callback_token,
    global_router,
    router as _callbacks_router,
)
from app.services.audit_service import record_audit
from app.services.collab_service import (
    authorize_collab_drawer,
    create_edge_validated,
    create_proposal_idempotent,
    decide_proposal,
    get_collab_goal_or_404,
    trigger_harness_task_run,
)

router = APIRouter(prefix='/drawers/{drawer_id}/collab', tags=['Collab Tasks'])
router.include_router(_goals_router)
router.include_router(_tasks_router)
router.include_router(_runs_router)
router.include_router(_proposals_router)
router.include_router(_templates_router)
router.include_router(_callbacks_router)

__all__ = [
    'router',
    'global_router',
    'MAX_TEMPLATES_PER_DRAWER',
    '_BUILTIN_FLOW_TEMPLATES',
    '_verify_external_callback_token',
    '_claim_external_callback_once',
    'authorize_collab_drawer',
    'create_edge_validated',
    'create_proposal_idempotent',
    'decide_proposal',
    'get_collab_goal_or_404',
    'record_audit',
    'trigger_harness_task_run',
]
