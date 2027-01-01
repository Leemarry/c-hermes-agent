"use client";
import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, ListTodo, Send, XCircle } from "lucide-react";
import { AiMark, Button, Input, cn } from "@/components/ui";
import { expiryClockLabel, isProposalExpired, proposalCountdown, statusFromError } from "./spaceChatLogic";

export interface ProposalRefCardProps {
  proposalId: string;
  summary: string;
  expiresAt?: string | null;
  status?: string | null;
  changesCount?: number | null;
  /** 固定「当前时间」用于测试/截图；不传时挂载后每秒走动。 */
  nowMs?: number | null;
  busy?: boolean;
  onDecide?: (action: "approve" | "counter_propose", counterNote?: string) => void | Promise<void>;
  onOpenTaskGraph?: () => void;
}

const STATUS_TEXT: Record<string, string> = {
  pending: "",
  approved: "已同意 · 变更已回写任务图",
  counter_proposed: "已提交你的改法 · 等待 AI 重新起草",
  rejected: "已驳回 · 原计划不变",
  expired: "已作废，原计划不变",
};
const STATUS_CLS: Record<string, string> = {
  pending: "text-amber-800",
  approved: "text-emerald-700",
  counter_proposed: "text-[#0062c4]",
  rejected: "text-red-700",
  expired: "text-[var(--ink-tertiary)]",
};

/**
 * 消息内嵌的「计划变更对比确认卡」引用：摘要 + 倒计时 + 直接点「同意 / 我说怎么改」。
 * 到期自动灰化不可点并提示「已作废，原计划不变」；确认结果由上层回写任务图。
 */
export function ProposalRefCard({
  proposalId,
  summary,
  expiresAt,
  status,
  changesCount,
  nowMs,
  busy = false,
  onDecide,
  onOpenTaskGraph,
}: ProposalRefCardProps) {
  const [decided, setDecided] = useState<string | null>(null);
  const [clock, setClock] = useState<number | null>(nowMs ?? null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [note, setNote] = useState("");
  const [localBusy, setLocalBusy] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  // 同步防重入：极快的连续双击不会在 state 还没刷新时提交两次确认。
  const decidingRef = useRef(false);

  useEffect(() => {
    if (nowMs !== undefined && nowMs !== null) {
      setClock(nowMs);
      return;
    }
    setClock(Date.now());
    const timer = window.setInterval(() => setClock(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [nowMs]);

  const serverStatus = status || "pending";
  const baseStatus = decided ?? serverStatus;
  const expiredNow = baseStatus === "pending" && clock !== null && isProposalExpired(expiresAt, clock);
  const effectiveStatus = baseStatus === "pending" && expiredNow ? "expired" : baseStatus;
  const pending = effectiveStatus === "pending";
  const working = busy || localBusy;
  const countdown = clock !== null ? proposalCountdown(expiresAt, clock) : null;
  const staticExpiry = expiryClockLabel(expiresAt);
  const statusText = pending
    ? countdown
      ? countdown.label
      : staticExpiry
        ? `有效至 ${staticExpiry}`
        : "等待确认"
    : STATUS_TEXT[effectiveStatus] || STATUS_TEXT.pending;

  const decide = async (action: "approve" | "counter_propose", counterNote?: string) => {
    if (!pending || working || !onDecide || decidingRef.current) return;
    decidingRef.current = true;
    setLocalError(null);
    setLocalBusy(true);
    try {
      await onDecide?.(action, counterNote);
      setDecided(action === "approve" ? "approved" : "counter_proposed");
      setNoteOpen(false);
    } catch (err) {
      if (statusFromError(err) === 409) setDecided("expired");
      setLocalError((err as Error)?.message || "确认失败，请稍后重试");
    } finally {
      decidingRef.current = false;
      setLocalBusy(false);
    }
  };

  const submitCounter = () => {
    const text = note.trim();
    if (!text) {
      setLocalError("先写下你希望怎么改，再提交。");
      return;
    }
    void decide("counter_propose", text);
  };

  return (
    <section
      data-proposal-id={proposalId}
      data-proposal-status={effectiveStatus}
      aria-label={`提案确认卡：${summary}`}
      className={cn(
        "mt-1.5 max-w-[92%] rounded-2xl border p-3.5",
        pending ? "border-[var(--brand)]/25 bg-[var(--brand-soft)]" : "border-[var(--line-soft)] bg-white",
        (effectiveStatus === "expired" || effectiveStatus === "rejected") && "opacity-75",
      )}
    >
      <div className="flex flex-wrap items-center gap-2">
        <AiMark className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" />
        <span className="text-[13px] font-semibold text-[var(--ink-primary)]">AI 想改计划</span>
        {typeof changesCount === "number" && changesCount > 0 && <span className="ui-chip">涉及 {changesCount} 项变更</span>}
        <span className="min-w-0 flex-1" />
        {effectiveStatus === "approved" && <CheckCircle2 className="h-4 w-4 text-emerald-600" aria-hidden="true" />}
        {effectiveStatus === "expired" && <XCircle className="h-4 w-4 text-[var(--ink-tertiary)]" aria-hidden="true" />}
      </div>

      <p className="mt-1.5 whitespace-pre-wrap break-words text-sm leading-6 text-[var(--ink-primary)]">{summary}</p>

      <p role="status" className={cn("mt-1.5 flex items-center gap-1 text-xs tabular-nums", STATUS_CLS[effectiveStatus] || STATUS_CLS.pending)}>
        <Clock className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        {statusText}
        {pending && <span className="text-[var(--ink-tertiary)]">（到期自动作废）</span>}
      </p>
      {pending && staticExpiry && clock !== null && (
        <p className="mt-0.5 text-[11px] text-[var(--ink-tertiary)]">有效至 {staticExpiry}</p>
      )}

      {pending && !onDecide && (
        <p className="mt-2 text-xs text-[var(--ink-tertiary)]">当前入口为只读，请到聊天里的提案确认卡上选择「同意」或「我说怎么改」。</p>
      )}

      {pending && onDecide && (
        <>
          {noteOpen && (
            <div className="mt-2">
              <Input
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="说说你希望怎么改，例如：把验收拆成两步"
                aria-label="我说怎么改"
                disabled={working}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.nativeEvent.isComposing) {
                    event.preventDefault();
                    submitCounter();
                  }
                }}
              />
            </div>
          )}
          {localError && (
            <p role="alert" className="mt-1.5 text-xs text-red-700">
              {localError}
            </p>
          )}
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            <Button size="xs" variant="primary" loading={working} onClick={() => void decide("approve")}>
              同意
            </Button>
            <Button size="xs" variant="outline" aria-expanded={noteOpen} disabled={working} onClick={() => setNoteOpen((value) => !value)}>
              我说怎么改
            </Button>
            {noteOpen && (
              <Button size="xs" variant="soft" icon={<Send className="h-3.5 w-3.5" />} loading={working} onClick={submitCounter}>
                提交改法
              </Button>
            )}
          </div>
        </>
      )}

      {!pending && effectiveStatus !== "expired" && onOpenTaskGraph && (
        <div className="mt-2">
          <Button size="xs" variant="soft" icon={<ListTodo className="h-3.5 w-3.5" />} onClick={onOpenTaskGraph}>
            查看任务图
          </Button>
        </div>
      )}
    </section>
  );
}
