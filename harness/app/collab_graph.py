"""LangGraph collaboration run flow facade (Harness-only).

Coordinates breakdown, progress_report, action_gate, and task_execute sub-graphs.
"""
from __future__ import annotations

from typing import Any

from app.llm import complete_text
from app.collab_graph_helpers import *  # noqa: F401,F403
from app.collab_graph_helpers import (
    CollabRunError,
    CollabRunState,
    PrivacyGateError,
    RunContext,
    STEP_APPLY_DECISION,
    STEP_AWAIT_ACTION_GATE,
    STEP_AWAIT_APPROVAL,
    STEP_BREAKDOWN,
    STEP_DELIVERY_CHECK,
    STEP_DRAFT_PROPOSAL,
    STEP_EXECUTE_ACTION_GATE,
    STEP_PREPARE_ACTION_GATE,
    STEP_PROGRESS_REPORT,
    STEP_REPORT,
    STEP_RESEARCH,
    STEP_TASK_DELIVERY_CHECK,
    STEP_TASK_EXECUTE,
    STEP_TASK_PUBLISH,
    STEP_TASK_REPORT,
    STEP_TASK_RESEARCH,
    _build_changes,
    _extract_json_payload,
    _filter_acyclic_edges,
    _is_placeholder_description,
    _is_placeholder_title,
    _normalize_breakdown,
    _run_llm_completion,
    _sanitize_hits,
    is_acyclic,
)
from app.collab_graph_plan_steps import (
    _find_proposal,
    step_apply_decision,
    step_breakdown,
    step_delivery_check,
    step_draft_proposal,
    step_execute_action_gate,
    step_prepare_action_gate,
    step_progress_report,
    step_report,
    step_research,
)
from app.collab_graph_task_steps import (
    _try_execute_task_via_hermes,
    step_task_delivery_check,
    step_task_execute,
    step_task_publish,
    step_task_report,
    step_task_research,
)

_DEFAULT_COMPLETE_TEXT = complete_text

def step_await_approval(state: CollabRunState) -> dict[str, Any]:
    """PURE interrupt node: zero side effects (LangGraph re-runs from top on resume)."""
    from langgraph.types import interrupt

    rv = interrupt({
        'proposal_id': state.get('proposal_id'), 'goal_id': state.get('goal_id'),
        'expires_at': state.get('proposal_expires_at'), 'summary': state.get('summary', ''),
        'change_count': len(state.get('changes_json') or []),
        'proposal_round': int(state.get('proposal_round') or 1),
        'max_proposal_rounds': int(state.get('max_proposal_rounds') or 3),
    })
    if not isinstance(rv, dict):
        return {'decision': {'action': '', 'counter_note': '', 'invalid': True, 'extra_instructions': [], 'inbox_item_ids': []}}
    action = str(rv.get('action') or '').strip()
    return {'decision': {
        'proposal_id': str(rv.get('proposal_id') or state.get('proposal_id') or ''),
        'action': action if action in DECISION_ACTIONS else '',
        'counter_note': str(rv.get('counter_note') or '').strip(),
        'extra_instructions': [str(x) for x in (rv.get('extra_instructions') or [])],
        'inbox_item_ids': [str(x) for x in (rv.get('inbox_item_ids') or [])],
    }}



def step_await_action_gate(state: CollabRunState) -> dict[str, Any]:
    """PURE interrupt node for high-risk external action confirmation: zero side effects."""
    from langgraph.types import interrupt

    pending = dict(state.get('pending_action') or {})
    rv = interrupt({
        'gate_kind': 'external_action',
        'gate_id': pending.get('gate_id'),
        'action_type': pending.get('action_type'),
        'title': pending.get('title'),
        'summary': pending.get('summary'),
        'target_label': pending.get('target_label'),
        'risk_level': 'high',
        'expires_at': pending.get('expires_at'),
    })
    if not isinstance(rv, dict):
        return {'action_gate_decision': {'action': 'reject', 'note': '', 'invalid': True}}
    action = str(rv.get('action') or '').strip()
    return {'action_gate_decision': {
        'gate_id': str(rv.get('gate_id') or pending.get('gate_id') or ''),
        'action': action if action in ('approve', 'reject') else 'reject',
        'note': str(rv.get('note') or '').strip(),
        'inbox_item_ids': [str(x) for x in (rv.get('inbox_item_ids') or [])],
    }}



def route_entry(state: CollabRunState) -> str:
    return 'task_execute' if state.get('mode') == 'task_execute' else 'default'


def route_after_research(state: CollabRunState) -> str:
    mode = state.get('mode')
    if mode == 'progress_report':
        return 'progress_report'
    if mode == 'action_gate':
        return 'action_gate'
    return 'breakdown'


def route_after_delivery_check(state: CollabRunState) -> str:
    applied = state.get('decision_applied') or {}
    if state.get('delivery_passed') and applied.get('ok'):
        if applied.get('action') == 'approve':
            return 'report'
        if applied.get('action') == 'counter_propose' and int(state.get('proposal_round') or 1) <= int(state.get('max_proposal_rounds') or 3):
            return 'revise'
    return 'end'


def build_collab_graph(checkpointer: Any) -> Any:
    from langgraph.graph import END, START, StateGraph

    graph = StateGraph(CollabRunState, context_schema=RunContext)
    for name, fn in ((STEP_RESEARCH, step_research), (STEP_PROGRESS_REPORT, step_progress_report), (STEP_BREAKDOWN, step_breakdown),
                     (STEP_DRAFT_PROPOSAL, step_draft_proposal), (STEP_AWAIT_APPROVAL, step_await_approval),
                     (STEP_APPLY_DECISION, step_apply_decision), (STEP_DELIVERY_CHECK, step_delivery_check), (STEP_REPORT, step_report),
                     (STEP_PREPARE_ACTION_GATE, step_prepare_action_gate), (STEP_AWAIT_ACTION_GATE, step_await_action_gate),
                     (STEP_EXECUTE_ACTION_GATE, step_execute_action_gate),
                     (STEP_TASK_RESEARCH, step_task_research), (STEP_TASK_EXECUTE, step_task_execute),
                     (STEP_TASK_DELIVERY_CHECK, step_task_delivery_check), (STEP_TASK_PUBLISH, step_task_publish),
                     (STEP_TASK_REPORT, step_task_report)):
        graph.add_node(name, fn)
    graph.add_conditional_edges(START, route_entry, {'task_execute': STEP_TASK_RESEARCH, 'default': STEP_RESEARCH})
    graph.add_conditional_edges(STEP_RESEARCH, route_after_research, {
        'progress_report': STEP_PROGRESS_REPORT, 'action_gate': STEP_PREPARE_ACTION_GATE, 'breakdown': STEP_BREAKDOWN,
    })
    graph.add_edge(STEP_PROGRESS_REPORT, END)
    graph.add_edge(STEP_PREPARE_ACTION_GATE, STEP_AWAIT_ACTION_GATE)
    graph.add_edge(STEP_AWAIT_ACTION_GATE, STEP_EXECUTE_ACTION_GATE)
    graph.add_edge(STEP_EXECUTE_ACTION_GATE, END)
    graph.add_edge(STEP_TASK_RESEARCH, STEP_TASK_EXECUTE)
    graph.add_edge(STEP_TASK_EXECUTE, STEP_TASK_DELIVERY_CHECK)
    graph.add_edge(STEP_TASK_DELIVERY_CHECK, STEP_TASK_PUBLISH)
    graph.add_edge(STEP_TASK_PUBLISH, STEP_TASK_REPORT)
    graph.add_edge(STEP_TASK_REPORT, END)
    graph.add_edge(STEP_BREAKDOWN, STEP_DRAFT_PROPOSAL)
    graph.add_edge(STEP_DRAFT_PROPOSAL, STEP_AWAIT_APPROVAL)
    graph.add_edge(STEP_AWAIT_APPROVAL, STEP_APPLY_DECISION)
    graph.add_edge(STEP_APPLY_DECISION, STEP_DELIVERY_CHECK)
    graph.add_conditional_edges(STEP_DELIVERY_CHECK, route_after_delivery_check, {'report': STEP_REPORT, 'revise': STEP_BREAKDOWN, 'end': END})
    graph.add_edge(STEP_REPORT, END)
    return graph.compile(checkpointer=checkpointer)
