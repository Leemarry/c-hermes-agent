"use client";
import React, { useEffect, useMemo, useState } from "react";
import { AlertCircle, ArrowRight, Check, CheckCircle2, Clock, Pencil } from "lucide-react";
import { AiMark, Badge, Button, Textarea, cn } from "@/components/ui";
import type { CollabTask, CollabUserOption, PlanChangeProposal, ProposalDecisionAction, TaskEdge } from "@/lib/collab-tasks-api";
import {
  describeProposalChange,
  isProposalExpired,
  proposalCountdown,
  proposalStatusLabel,
  type ProposalChangeContext,
} from "./collabTasksLogic";

const EMPTY_EDGES: TaskEdge[] = [];

const STATUS_TONE: Record<string, string> = {
  pending: "blue",
  approved: "green",
  counter_proposed: "amber",
  rejected: "red",
  expired: "gray",
};

const OP_TONE: Record<string, string> = {
  create_task: "blue",
  add_edge: "blue",
  update_task: "amber",
  delete_task: "red",
  remove_edge: "red",
};

function decisionNote(proposal: PlanChangeProposal): string {
  if (proposal.status === "approved") return "已同意，计划已按提案更新。";
  if (proposal.status === "counter_proposed") {
    return proposal.counter_note ? `已提交修改意见：${proposal.counter_note}` : "已提交修改意见，等待 AI 重新拆解。";
  }
  if (proposal.status === "rejected") return "已拒绝，原计划不变。";
  return "原计划不变。";
}

/**
 * 改前 vs 改后 计划对比确认卡：
 * - 清晰列出每条变更的 before → after 字段差异；
 * - 截止时间倒计时，到期（或已作废）整卡灰化、按钮不可点，并提示「已作废，原计划不变」；
 * - 两个按钮：「我说怎么改」（展开意见输入框）与「同意」。
 */
export function PlanChangeProposalCard({
  proposal,
  tasks,
  users,
  edges = EMPTY_EDGES,
  onDecide,
  fixedNow,
  decision,
  readOnly = false,
  readOnlyText,
}: {
  proposal: PlanChangeProposal;
  tasks: CollabTask[];
  users: CollabUserOption[];
  /** 当前依赖边：remove_edge 只给 edge_id 时用于反查两端任务标题。 */
  edges?: TaskEdge[];
  onDecide: (proposalId: string, action: ProposalDecisionAction, counterNote?: string) => Promise<void>;
  /** 单测用：固定“当前时间”，传入后不再每秒跳动。 */
  fixedNow?: number;
  /** 本次会话刚做出的决定：传了就渲染成只读回执卡（保留差异与意见，不再有按钮/倒计时），避免提交后卡片无声消失。 */
  decision?: { action: ProposalDecisionAction; note?: string } | null;
  /** 当前账号不可操作这条提案（目标已归档 / 没有编辑权限）：保留展示但灰化锁定，不能同意 / 修改 / 拒绝。 */
  readOnly?: boolean;
  /** 只读原因文案；不传时沿用「目标已归档，恢复后才能处理这条提案。」。 */
  readOnlyText?: string;
}) {
  const [now, setNow] = useState<number>(() => (fixedNow !== undefined ? fixedNow : Date.now()));
  useEffect(() => {
    if (fixedNow !== undefined) {
      setNow(fixedNow);
      return;
    }
    if (decision) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [fixedNow, decision]);

  const [counterOpen, setCounterOpen] = useState(false);
  const [counterNote, setCounterNote] = useState("");
  const [busy, setBusy] = useState<"approve" | "counter" | null>(null);

  const decided = decision != null;
  const expired = decided ? false : isProposalExpired(proposal, now);
  const pending = !decided && !readOnly && proposal.status === "pending" && !expired;
  const locked = !decided && !pending;
  const countdown = proposalCountdown(proposal.expires_at, now);
  const taskById = useMemo(() => new Map(tasks.map((task) => [task.id, task])), [tasks]);
  const changeContext = useMemo<ProposalChangeContext>(() => {
    const tempTitles = new Map<string, string>();
    for (const change of proposal.changes_json ?? []) {
      if (change.op !== "create_task") continue;
      const after = change.after ?? {};
      const title = String(after.title ?? "新任务");
      for (const candidate of [change.task_id, after.temp_id, after.id]) {
        if (typeof candidate === "string" && candidate.trim()) tempTitles.set(candidate, title);
      }
    }
    return { tempTitles, edgeById: new Map(edges.map((edge) => [edge.id, edge])) };
  }, [proposal.changes_json, edges]);
  const views = useMemo(
    () => (proposal.changes_json || []).map((change, index) => describeProposalChange(change, index, taskById, users, changeContext)),
    [proposal.changes_json, taskById, users, changeContext],
  );
  const decisionLabel = decision ? (decision.action === "counter_propose" ? "已反馈" : decision.action === "reject" ? "已拒绝" : "已同意") : "";
  const decisionTone = decision ? (decision.action === "counter_propose" ? "amber" : decision.action === "reject" ? "red" : "green") : "gray";
  const statusText = decided ? decisionLabel : expired ? "已作废" : proposalStatusLabel(proposal.status);

  const approve = () => {
    if (locked || busy) return;
    setBusy("approve");
    void onDecide(proposal.id, "approve").catch(() => undefined).finally(() => setBusy(null));
  };
  const submitCounter = () => {
    const note = counterNote.trim();
    if (locked || busy || !note) return;
    setBusy("counter");
    void onDecide(proposal.id, "counter_propose", note).catch(() => undefined).finally(() => setBusy(null));
  };

  return (
    <section
      aria-label={decided ? "计划变更处理回执" : "计划变更确认卡"}
      data-proposal-id={proposal.id}
      data-expired={expired ? "true" : "false"}
      data-decision={decision?.action}
      className={cn("ui-card ui-enter p-4", locked && "opacity-60")}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <AiMark className="h-4 w-4 shrink-0 text-[var(--brand)]" />
          <span className="text-[13px] font-semibold text-[var(--ink-primary)]">AI 计划变更提案</span>
          <Badge tone={decided ? decisionTone : expired ? "gray" : STATUS_TONE[proposal.status] ?? "gray"}>{statusText}</Badge>
        </div>
        {pending && (
          <span className="inline-flex items-center gap-1 text-xs tabular-nums text-[var(--ink-secondary)]">
            <Clock className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
            剩余 {countdown.label}
          </span>
        )}
      </div>

      <p className="mt-2 text-[13px] leading-6 text-[var(--ink-primary)]">{proposal.summary}</p>

      {views.length > 0 && (
        <ul className="mt-3 space-y-2">
          {views.map((view) => (
            <li key={view.key} className="rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)] px-3 py-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={OP_TONE[view.op] ?? "gray"}>{view.opLabel}</Badge>
                <span className="min-w-0 break-words text-[13px] font-medium text-[var(--ink-primary)]">{view.title}</span>
              </div>
              {view.rows.length > 0 && (
                <dl className="mt-1.5 space-y-1">
                  {view.rows.map((row) => (
                    <div key={row.label} className="flex flex-wrap items-center gap-1.5 text-xs leading-5">
                      <dt className="w-16 shrink-0 text-[var(--ink-tertiary)]">{row.label}</dt>
                      <dd className="flex min-w-0 flex-wrap items-center gap-1.5">
                        <span className="rounded-[10px] border border-[var(--line-soft)] bg-[var(--surface)] px-1.5 py-0.5 text-[var(--ink-secondary)]">{row.before}</span>
                        <ArrowRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-tertiary)]" strokeWidth={1.75} aria-hidden="true" />
                        <span className="rounded-[10px] bg-[var(--brand-soft)] px-1.5 py-0.5 font-medium text-[var(--brand)]">{row.after}</span>
                      </dd>
                    </div>
                  ))}
                </dl>
              )}
            </li>
          ))}
        </ul>
      )}

      {decision ? (
        <div role="status" className="mt-3 space-y-1.5 text-xs leading-5 text-[var(--ink-secondary)]">
          <p className="flex items-start gap-1.5">
            <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
            <span>
              {decision.action === "counter_propose"
                ? "已提交修改意见，等待 AI 重新拆解。"
                : decision.action === "reject"
                  ? "已拒绝，原计划不变。"
                  : "已同意，计划已按提案更新。"}
            </span>
          </p>
          {decision.action === "counter_propose" && decision.note && (
            <p className="rounded-[10px] border border-[var(--line-soft)] bg-[var(--surface)] px-2.5 py-1.5 text-[var(--ink-primary)]">
              我的修改意见：{decision.note}
            </p>
          )}
        </div>
      ) : locked ? (
        <p role="status" className="mt-3 flex items-start gap-1.5 text-xs leading-5 text-[var(--ink-secondary)]">
          <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.75} aria-hidden="true" />
          <span>{readOnly ? (readOnlyText || "目标已归档，恢复后才能处理这条提案。") : expired ? "已作废，原计划不变" : decisionNote(proposal)}</span>
        </p>
      ) : counterOpen ? (
        <div className="mt-3 space-y-2">
          <Textarea
            aria-label="修改意见"
            rows={3}
            value={counterNote}
            maxLength={500}
            placeholder="说说你想怎么改，比如：把验收拆成两步，截止顺延到周五。"
            onChange={(event) => setCounterNote(event.target.value)}
            disabled={busy !== null}
            autoFocus
          />
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button variant="ghost" size="sm" disabled={busy !== null} onClick={() => setCounterOpen(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={busy === "counter"}
              disabled={!counterNote.trim() || busy !== null}
              onClick={submitCounter}
            >
              提交修改意见
            </Button>
          </div>
        </div>
      ) : (
        <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={busy !== null}
            icon={<Pencil className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => setCounterOpen(true)}
          >
            我说怎么改
          </Button>
          <Button
            variant="primary"
            size="sm"
            loading={busy === "approve"}
            disabled={busy !== null}
            icon={<Check className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={approve}
          >
            同意
          </Button>
        </div>
      )}
    </section>
  );
}
