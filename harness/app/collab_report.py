"""Self-contained single-page HTML report generator for collaboration runs.

Security constraints (01-contracts-spec.md section 5):
- No external CDN scripts/styles/fonts/images; everything is inline.
- No ``<script>`` at all; a strict CSP meta further blocks network access.
- Every dynamic value is HTML-escaped; the report carries origin/goal lineage and the
  four-tier evidence summary so the frontend can render it inside a sandboxed iframe.
"""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any

TIER_LABELS: dict[str, str] = {
    'verified': '原文 / 工具直读',
    'derived': '确定性推导',
    'inferred': '合理推断',
    'unknown': '未知 / 缺证据',
}
TIER_ORDER = ('verified', 'derived', 'inferred', 'unknown')

ACTION_LABELS = {
    'approve': '同意并应用',
    'counter_propose': '提出修改意见',
    'reject': '拒绝',
}


def summarize_evidence_tiers(evidence: list[dict[str, Any]]) -> dict[str, int]:
    counts = {tier: 0 for tier in TIER_ORDER}
    for item in evidence or []:
        tier = str(item.get('tier') or 'unknown')
        if tier not in counts:
            tier = 'unknown'
        counts[tier] += 1
    return counts


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ''), quote=True)


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')


def build_report_html(
    *,
    run_id: str,
    goal: dict[str, Any],
    summary: str,
    tasks: list[dict[str, Any]],
    edges: list[dict[str, Any]],
    evidence: list[dict[str, Any]],
    delivery_checks: list[dict[str, Any]],
    decision: dict[str, Any],
    decision_note: str = '',
    extra_instructions: list[str] | None = None,
    generated_at: str | None = None,
) -> str:
    tier_summary = summarize_evidence_tiers(evidence)
    goal_title = str(goal.get('title') or '协作目标')
    action = str((decision or {}).get('action') or '')
    applied = bool((decision or {}).get('applied'))
    origin_id = goal.get('origin_id')
    task_by_id = {str(t.get('task_id')): t for t in tasks or []}

    task_rows = []
    for idx, task in enumerate(tasks or [], start=1):
        task_rows.append(
            '<tr>'
            f'<td>{idx}</td>'
            f'<td><strong>{_e(task.get("title"))}</strong>'
            f'<div class="muted">{_e(task.get("description") or "")}</div></td>'
            f'<td><span class="pill">{_e(task.get("priority") or "medium")}</span></td>'
            f'<td>{_e(task.get("assignee_user_id") or "待认领")}</td>'
            '</tr>'
        )
    if not task_rows:
        task_rows.append('<tr><td colspan="4" class="muted">暂无任务</td></tr>')

    edge_rows = []
    for edge in edges or []:
        from_task = task_by_id.get(str(edge.get('from_task_id')), {})
        to_task = task_by_id.get(str(edge.get('to_task_id')), {})
        edge_rows.append(
            f'<li>{_e(from_task.get("title") or edge.get("from_task_id"))}'
            f' <span class="arrow">→</span> '
            f'{_e(to_task.get("title") or edge.get("to_task_id"))}</li>'
        )
    if not edge_rows:
        edge_rows.append('<li class="muted">无跨任务依赖</li>')

    check_rows = []
    for check in delivery_checks or []:
        passed = bool(check.get('passed'))
        tier = str(check.get('evidence_tier') or 'unknown')
        check_rows.append(
            '<tr>'
            f'<td><span class="badge {"ok" if passed else "fail"}">{"通过" if passed else "未通过"}</span></td>'
            f'<td>{_e(check.get("label"))}<div class="muted">{_e(check.get("detail") or "")}</div></td>'
            f'<td><span class="tier tier-{_e(tier)}">{_e(TIER_LABELS.get(tier, tier))}</span></td>'
            '</tr>'
        )
    if not check_rows:
        check_rows.append('<tr><td colspan="3" class="muted">暂无自检项</td></tr>')

    evidence_rows = []
    for item in evidence or []:
        tier = str(item.get('tier') or 'unknown')
        evidence_rows.append(
            '<tr>'
            f'<td><span class="tier tier-{_e(tier)}">{_e(TIER_LABELS.get(tier, tier))}</span></td>'
            f'<td>{_e(item.get("key"))}</td>'
            f'<td>{_e(item.get("detail") or "")}</td>'
            f'<td class="mono">{_e(item.get("source") or "")}</td>'
            '</tr>'
        )
    if not evidence_rows:
        evidence_rows.append('<tr><td colspan="4" class="muted">暂无证据条目</td></tr>')

    tier_cards = ''.join(
        f'<div class="tier-card"><div class="tier-count">{tier_summary.get(tier, 0)}</div>'
        f'<div class="muted">{_e(TIER_LABELS[tier])}</div></div>'
        for tier in TIER_ORDER
    )
    extra_html = ''
    if extra_instructions:
        items = ''.join(f'<li>{_e(x)}</li>' for x in extra_instructions)
        extra_html = f'<section><h2>追加要求（本次已合并）</h2><ul>{items}</ul></section>'
    note_html = f'<p class="muted">修改意见：{_e(decision_note)}</p>' if decision_note else ''
    origin_html = f'<span>origin_id：<span class="mono">{_e(origin_id)}</span></span>' if origin_id else '<span>origin_id：未继承（新建目标）</span>'

    doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<title>AI 协作执行报告 - {_e(goal_title)}</title>
<style>
:root {{ color-scheme: light; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; padding: 32px 20px; background: #f6f7f9; color: #1f2937;
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif; line-height: 1.6; }}
main {{ max-width: 960px; margin: 0 auto; background: #ffffff; border: 1px solid #e5e7eb;
  border-radius: 14px; padding: 32px; box-shadow: 0 6px 24px rgba(15, 23, 42, 0.06); }}
header {{ border-bottom: 1px solid #e5e7eb; padding-bottom: 16px; margin-bottom: 24px; }}
h1 {{ margin: 0 0 6px; font-size: 24px; }}
h2 {{ font-size: 17px; margin: 28px 0 10px; }}
.subtitle {{ color: #4b5563; margin: 0; }}
.meta {{ display: flex; flex-wrap: wrap; gap: 8px 20px; margin-top: 12px; font-size: 13px; color: #6b7280; }}
.mono {{ font-family: Consolas, "SFMono-Regular", monospace; font-size: 12px; word-break: break-all; }}
.muted {{ color: #6b7280; font-size: 13px; }}
section {{ margin-bottom: 8px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #eef0f3; vertical-align: top; }}
th {{ background: #f9fafb; color: #4b5563; font-weight: 600; }}
.pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; background: #eef2ff; color: #3730a3; font-size: 12px; }}
.badge {{ display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 12px; font-weight: 600; }}
.badge.ok {{ background: #dcfce7; color: #166534; }}
.badge.fail {{ background: #fee2e2; color: #991b1b; }}
.tier {{ display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 12px; border: 1px solid transparent; }}
.tier-verified {{ background: #e0f2fe; color: #075985; }}
.tier-derived {{ background: #ede9fe; color: #5b21b6; }}
.tier-inferred {{ background: #fef3c7; color: #92400e; }}
.tier-unknown {{ background: #f3f4f6; color: #4b5563; }}
.tier-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 12px 0; }}
.tier-card {{ background: #f9fafb; border: 1px solid #eef0f3; border-radius: 10px; padding: 10px; text-align: center; }}
.tier-count {{ font-size: 22px; font-weight: 700; }}
ul {{ margin: 8px 0; padding-left: 20px; }}
.arrow {{ color: #9ca3af; }}
.summary-box {{ background: #f9fafb; border: 1px solid #eef0f3; border-radius: 10px; padding: 12px 14px; }}
footer {{ margin-top: 28px; padding-top: 12px; border-top: 1px solid #e5e7eb; font-size: 12px; color: #9ca3af; }}
</style>
</head>
<body>
<main>
  <header>
    <h1>AI 协作执行报告</h1>
    <p class="subtitle">{_e(goal_title)}</p>
    <div class="meta">
      <span>运行：<span class="mono">{_e(run_id)}</span></span>
      <span>目标：<span class="mono">{_e(goal.get("id") or "")}</span></span>
      <span>空间：<span class="mono">{_e(goal.get("drawer_id") or "")}</span></span>
      {origin_html}
      <span>生成时间：{_e(generated_at or _iso_now())}</span>
    </div>
  </header>

  <section>
    <h2>执行摘要</h2>
    <div class="summary-box">{_e(summary)}</div>
    <p class="muted">确认结果：{_e(ACTION_LABELS.get(action, action or "未确认"))} · 计划变更{"已应用" if applied else "未应用"}</p>
    {note_html}
  </section>

  {extra_html}

  <section>
    <h2>任务拆解（{len(tasks or [])} 项）</h2>
    <table>
      <thead><tr><th>#</th><th>任务</th><th>优先级</th><th>负责人</th></tr></thead>
      <tbody>{''.join(task_rows)}</tbody>
    </table>
  </section>

  <section>
    <h2>依赖关系（{len(edges or [])} 条）</h2>
    <ul>{''.join(edge_rows)}</ul>
  </section>

  <section>
    <h2>交付自检</h2>
    <table>
      <thead><tr><th>结果</th><th>检查项</th><th>证据级别</th></tr></thead>
      <tbody>{''.join(check_rows)}</tbody>
    </table>
  </section>

  <section>
    <h2>四分级证据摘要</h2>
    <div class="tier-grid">{tier_cards}</div>
    <table>
      <thead><tr><th>级别</th><th>键</th><th>说明</th><th>来源</th></tr></thead>
      <tbody>{''.join(evidence_rows)}</tbody>
    </table>
  </section>

  <footer>
    本报告由 Harness 协作运行自动生成并回存至原协作空间；内容自包含、不含外部脚本；来源与版本血缘随资产版本保留。
  </footer>
</main>
</body>
</html>
"""
    return doc


def report_json_snippet(data: dict[str, Any]) -> str:
    """Small helper used by tests/debug to serialize metadata safely."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True)
