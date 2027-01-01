"use client";
import React, { useState } from "react";
import { CheckCircle2, ShieldAlert, XCircle } from "lucide-react";
import { Badge, Button } from "@/components/ui";

export interface ActionGatePayload {
  gateId: string;
  actionType: string;
  title: string;
  summary: string;
  targetLabel: string;
  riskLevel?: string;
  expiresAt?: string | null;
  status?: string;
  executed?: boolean;
}

export interface ActionGateCardProps {
  gate: ActionGatePayload;
  busy?: boolean;
  readOnly?: boolean;
  onDecide?: (gateId: string, action: "approve" | "reject") => Promise<void> | void;
}

/**
 * 高危外部动作显式确认闸门卡片（如群内公告推送 / 批量提醒负责人）。
 * 未点击「同意执行」前，后台绝不执行任何外部写动作。
 */
export function ActionGateCard({ gate, busy = false, readOnly = false, onDecide }: ActionGateCardProps) {
  const [error, setError] = useState<string | null>(null);
  const resolved = gate.status === "approved" || gate.status === "rejected" || gate.executed !== undefined;
  const approved = gate.status === "approved" || gate.executed === true;

  const act = async (action: "approve" | "reject") => {
    if (!onDecide || busy || readOnly || resolved) return;
    setError(null);
    try {
      await onDecide(gate.gateId, action);
    } catch (err) {
      setError((err as Error)?.message || "提交确认失败，请稍后重试");
    }
  };

  return (
    <div
      role="region"
      aria-label={`高危动作确认：${gate.title}`}
      data-gate-id={gate.gateId}
      className="rounded-2xl border border-amber-500/30 bg-amber-500/[0.06] p-3.5 text-xs"
    >
      <div className="flex flex-wrap items-center gap-2">
        <ShieldAlert className="h-4 w-4 shrink-0 text-amber-700" strokeWidth={1.75} aria-hidden="true" />
        <span className="font-semibold text-[var(--ink-primary)]">{gate.title}</span>
        <Badge tone={resolved ? (approved ? "green" : "gray") : "amber"}>
          {resolved ? (approved ? "已确认执行" : "已拒绝") : "高危动作 · 待确认"}
        </Badge>
      </div>
      <p className="mt-1.5 leading-5 text-[var(--ink-secondary)]">{gate.summary}</p>
      <p className="mt-1 text-[11px] text-[var(--ink-tertiary)]">
        目标范围：{gate.targetLabel || "当前协作空间"}
        {gate.expiresAt ? ` · 有效期至 ${gate.expiresAt.slice(0, 16).replace("T", " ")}` : ""}
      </p>
      {error && <p role="alert" className="mt-2 rounded-lg bg-red-50 px-2.5 py-1.5 text-red-700">{error}</p>}
      {resolved ? (
        <p className="mt-2 inline-flex items-center gap-1 text-[11px] text-[var(--ink-secondary)]">
          {approved ? <CheckCircle2 className="h-3.5 w-3.5 text-[var(--success)]" /> : <XCircle className="h-3.5 w-3.5 text-[var(--ink-tertiary)]" />}
          {approved ? "已按人工确认执行并写入双署名审计。" : "已取消，未执行任何外部写动作。"}
        </p>
      ) : readOnly || !onDecide ? (
        <p className="mt-2 text-[11px] text-[var(--ink-tertiary)]">需拥有编辑权限的成员显式确认后才会执行。</p>
      ) : (
        <div className="mt-2.5 flex flex-wrap items-center justify-end gap-2">
          <Button variant="ghost" size="xs" disabled={busy} onClick={() => void act("reject")}>
            拒绝取消
          </Button>
          <Button variant="primary" size="xs" loading={busy} onClick={() => void act("approve")}>
            同意执行
          </Button>
        </div>
      )}
    </div>
  );
}
