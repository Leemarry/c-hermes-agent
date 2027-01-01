"""Self-contained single-page HTML report generator for collaboration runs."""
from __future__ import annotations

import html
import json
from datetime import datetime, timezone
from typing import Any

TIER_LABELS = {'verified': '原文 / 工具直读', 'derived': '确定性推导', 'inferred': '合理推断', 'unknown': '未知 / 缺证据'}
TIER_ORDER = ('verified', 'derived', 'inferred', 'unknown')
ACTION_LABELS = {'approve': '同意并应用', 'counter_propose': '提出修改意见', 'reject': '拒绝', 'progress_report': '只读进度汇总（未改计划）'}

_CSS = """
:root{color-scheme:light}*{box-sizing:border-box}
body{margin:0;padding:32px 20px;background:#f6f7f9;color:#1f2937;font-family:"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,sans-serif;line-height:1.6}
main{max-width:960px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:32px;box-shadow:0 6px 24px rgba(15,23,42,.06)}
header{border-bottom:1px solid #e5e7eb;padding-bottom:16px;margin-bottom:24px}
h1{margin:0 0 6px;font-size:24px}h2{font-size:17px;margin:28px 0 10px}
.subtitle{color:#4b5563;margin:0}.meta{display:flex;flex-wrap:wrap;gap:8px 20px;margin-top:12px;font-size:13px;color:#6b7280}
.mono{font-family:Consolas,"SFMono-Regular",monospace;font-size:12px;word-break:break-all}.muted{color:#6b7280;font-size:13px}
section{margin-bottom:8px}table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #eef0f3;vertical-align:top}
th{background:#f9fafb;color:#4b5563;font-weight:600}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;background:#eef2ff;color:#3730a3;font-size:12px}
.badge{display:inline-block;padding:2px 8px;border-radius:6px;font-size:12px;font-weight:600}
.badge.ok{background:#dcfce7;color:#166534}.badge.fail{background:#fee2e2;color:#991b1b}
.tier{display:inline-block;padding:2px 8px;border-radius:6px;font-size:12px}
.tier-verified{background:#e0f2fe;color:#075985}.tier-derived{background:#ede9fe;color:#5b21b6}
.tier-inferred{background:#fef3c7;color:#92400e}.tier-unknown{background:#f3f4f6;color:#4b5563}
.tier-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin:12px 0}
.tier-card{background:#f9fafb;border:1px solid #eef0f3;border-radius:10px;padding:10px;text-align:center}
.tier-count{font-size:22px;font-weight:700}ul{margin:8px 0;padding-left:20px}.arrow{color:#9ca3af}
.summary-box{background:#f9fafb;border:1px solid #eef0f3;border-radius:10px;padding:12px 14px;white-space:pre-wrap}
footer{margin-top:28px;padding-top:12px;border-top:1px solid #e5e7eb;font-size:12px;color:#9ca3af}
"""


def summarize_evidence_tiers(evidence: list[dict[str, Any]]) -> dict[str, int]:
    counts = {tier: 0 for tier in TIER_ORDER}
    for item in evidence or []:
        tier = str(item.get('tier') or 'unknown')
        counts[tier if tier in counts else 'unknown'] += 1
    return counts


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ''), quote=True)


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
    report_title: str = 'AI 协作执行报告',
    task_section_title: str = '任务拆解',
) -> str:
    tier_summary = summarize_evidence_tiers(evidence)
    goal_title = str(goal.get('title') or '协作目标')
    action = str((decision or {}).get('action') or '')
    applied = bool((decision or {}).get('applied'))
    origin_id = goal.get('origin_id')
    task_by_id = {str(t.get('task_id') or t.get('id')): t for t in tasks or []}

    task_rows = [
        f'<tr><td>{i}</td><td><strong>{_e(t.get("title"))}</strong>'
        f'<div class="muted">{_e(t.get("description") or "")}</div></td>'
        f'<td><span class="pill">{_e(t.get("status") or t.get("priority") or "medium")}</span></td>'
        f'<td>{_e(t.get("assignee_user_id") or "待认领")}</td></tr>'
        for i, t in enumerate(tasks or [], 1)
    ] or ['<tr><td colspan="4" class="muted">暂无任务</td></tr>']
    edge_rows = [
        f'<li>{_e(task_by_id.get(str(e.get("from_task_id")), {}).get("title") or e.get("from_task_id"))}'
        f' <span class="arrow">→</span> '
        f'{_e(task_by_id.get(str(e.get("to_task_id")), {}).get("title") or e.get("to_task_id"))}</li>'
        for e in edges or []
    ] or ['<li class="muted">无跨任务依赖</li>']
    check_rows = [
        f'<tr><td><span class="badge {"ok" if c.get("passed") else "fail"}">{"通过" if c.get("passed") else "未通过"}</span></td>'
        f'<td>{_e(c.get("label"))}<div class="muted">{_e(c.get("detail") or "")}</div></td>'
        f'<td><span class="tier tier-{_e(c.get("evidence_tier") or "unknown")}">{_e(TIER_LABELS.get(str(c.get("evidence_tier") or "unknown"), c.get("evidence_tier")))}</span></td></tr>'
        for c in delivery_checks or []
    ] or ['<tr><td colspan="3" class="muted">暂无自检项</td></tr>']
    evidence_rows = [
        f'<tr><td><span class="tier tier-{_e(it.get("tier") or "unknown")}">{_e(TIER_LABELS.get(str(it.get("tier") or "unknown"), it.get("tier")))}</span></td>'
        f'<td>{_e(it.get("key"))}</td><td>{_e(it.get("detail") or "")}</td><td class="mono">{_e(it.get("source") or "")}</td></tr>'
        for it in evidence or []
    ] or ['<tr><td colspan="4" class="muted">暂无证据条目</td></tr>']

    tier_cards = ''.join(
        f'<div class="tier-card"><div class="tier-count">{tier_summary[t]}</div><div class="muted">{_e(TIER_LABELS[t])}</div></div>'
        for t in TIER_ORDER
    )
    extra_html = (
        f'<section><h2>追加要求（本次已合并）</h2><ul>{"".join(f"<li>{_e(x)}</li>" for x in extra_instructions)}</ul></section>'
        if extra_instructions else ''
    )
    note_html = f'<p class="muted">修改意见：{_e(decision_note)}</p>' if decision_note else ''
    origin_html = f'<span>origin_id：<span class="mono">{_e(origin_id)}</span></span>' if origin_id else '<span>origin_id：未继承（新建目标）</span>'
    ts = generated_at or datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    result_line = f'确认结果：{_e(ACTION_LABELS.get(action, action or "未确认"))} · 计划变更{"已应用" if applied else "未应用"}'

    return (
        f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">'
        f'<title>{_e(report_title)} - {_e(goal_title)}</title><style>{_CSS}</style></head><body><main>'
        f'<header><h1>{_e(report_title)}</h1><p class="subtitle">{_e(goal_title)}</p>'
        f'<div class="meta"><span>运行：<span class="mono">{_e(run_id)}</span></span>'
        f'<span>目标：<span class="mono">{_e(goal.get("id") or "")}</span></span>'
        f'<span>空间：<span class="mono">{_e(goal.get("drawer_id") or "")}</span></span>'
        f'{origin_html}<span>生成时间：{_e(ts)}</span></div></header>'
        f'<section><h2>执行摘要</h2><div class="summary-box">{_e(summary)}</div>'
        f'<p class="muted">{result_line}</p>{note_html}</section>{extra_html}'
        f'<section><h2>{_e(task_section_title)}（{len(tasks or [])} 项）</h2>'
        f'<table><thead><tr><th>#</th><th>任务</th><th>状态 / 优先级</th><th>负责人</th></tr></thead>'
        f'<tbody>{"".join(task_rows)}</tbody></table></section>'
        f'<section><h2>依赖关系（{len(edges or [])} 条）</h2><ul>{"".join(edge_rows)}</ul></section>'
        f'<section><h2>交付自检</h2><table><thead><tr><th>结果</th><th>检查项</th><th>证据级别</th></tr></thead>'
        f'<tbody>{"".join(check_rows)}</tbody></table></section>'
        f'<section><h2>四分级证据摘要</h2><div class="tier-grid">{tier_cards}</div>'
        f'<table><thead><tr><th>级别</th><th>键</th><th>说明</th><th>来源</th></tr></thead>'
        f'<tbody>{"".join(evidence_rows)}</tbody></table></section>'
        f'<footer>本报告由 Harness 协作运行自动生成并回存至原协作空间；内容自包含、不含外部脚本；来源与版本血缘随资产版本保留。</footer>'
        f'</main></body></html>'
    )


def report_json_snippet(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True)
