"use client";
import React from "react";
import { FileText, Reply } from "lucide-react";
import { AiMark, Button } from "@/components/ui";
import type { SpaceChatMessage } from "@/lib/space-chat-api";
import { ProposalRefCard } from "./ProposalRefCard";
import { ActionGateCard } from "../run-progress/ActionGateCard";
import { ReportPreviewCard } from "../run-progress/ReportPreviewCard";
import type { EvidenceTier } from "../run-progress/runProgressLogic";
import {
  chatSenderName,
  isAssistantMention,
  isOwnMessage,
  messagePreview,
  messageTimeLabel,
  normalizeSpaceChatPayload,
} from "./spaceChatLogic";

export interface ReportOpenPayload {
  assetId: string;
  title: string;
  html?: string | null;
  originId?: string | null;
  evidenceSummary?: Partial<Record<EvidenceTier, number>> | null;
}

export interface SpaceChatMessageItemProps {
  message: SpaceChatMessage;
  currentUserId?: string;
  displayNameById?: Record<string, string>;
  replyTarget?: SpaceChatMessage | null;
  nowMs?: number | null;
  reportHtml?: string | null;
  reportLoading?: boolean;
  reportSaving?: boolean;
  reportSaved?: boolean;
  proposalBusy?: boolean;
  actionGateBusy?: boolean;
  onReply?: (message: SpaceChatMessage) => void;
  onOpenAsset?: (assetId: string) => void;
  onOpenReport?: (assetId: string) => void;
  onOpenReportTab?: (report: ReportOpenPayload) => void;
  onLoadReport?: (assetId: string) => void | Promise<void>;
  onSaveReport?: (assetId: string, html: string, title: string) => void | Promise<void>;
  onOpenTaskGraph?: () => void;
  onDecideProposal?: (proposalId: string, action: "approve" | "counter_propose", note?: string, runId?: string | null) => void | Promise<void>;
  onActionGateDecide?: (gateId: string, action: "approve" | "reject", runId?: string | null) => void | Promise<void>;
}

/** 单条站内轻群聊消息：文字 / 文件引用 / @助手指令 / 提案确认卡引用 / HTML 报告卡引用 / 系统消息。 */
export function SpaceChatMessageItem({
  message,
  currentUserId,
  displayNameById,
  replyTarget,
  nowMs,
  reportHtml,
  reportLoading,
  reportSaving,
  reportSaved,
  proposalBusy,
  actionGateBusy,
  onReply,
  onOpenAsset,
  onOpenReport,
  onOpenReportTab,
  onLoadReport,
  onSaveReport,
  onOpenTaskGraph,
  onDecideProposal,
  onActionGateDecide,
}: SpaceChatMessageItemProps) {
  const payload = normalizeSpaceChatPayload(message.payload_json);
  const senderName = chatSenderName(message, { currentUserId, displayNameById });
  const time = messageTimeLabel(message.created_at);
  const mentioned = isAssistantMention(message);

  if (message.msg_type === "system_event" || message.sender_type === "system") {
    return (
      <div className="ui-msg-in flex justify-center py-0.5" data-message-id={message.id} data-msg-type="system_event">
        <span className="max-w-[90%] rounded-full bg-black/[0.04] px-3 py-1 text-center text-[11px] leading-4 text-[var(--ink-tertiary)]">
          {message.content_text}
        </span>
      </div>
    );
  }

  const replyBlock = replyTarget ? (
    <div className="mb-1 max-w-full rounded-xl border-l-2 border-black/10 bg-black/[0.035] px-2.5 py-1 text-xs text-[var(--ink-secondary)]">
      <span className="font-medium text-[var(--ink-secondary)]">
        回复 {chatSenderName(replyTarget, { currentUserId, displayNameById })}：
      </span>
      <span>{messagePreview(replyTarget)}</span>
    </div>
  ) : null;

  const replyButton = onReply ? (
    <button
      type="button"
      onClick={() => onReply(message)}
      aria-label={`回复 ${senderName}`}
      title="回复这条消息"
      className="ui-press inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[11px] text-[var(--ink-tertiary)] hover:bg-black/[0.05] hover:text-[var(--ink-secondary)]"
    >
      <Reply className="h-3 w-3" aria-hidden="true" />
      回复
    </button>
  ) : null;

  if (message.msg_type === "asset_ref") {
    const assetId = typeof payload.asset_id === "string" ? payload.asset_id : "";
    const assetTitle = String(payload.asset_title || message.content_text || "引用文件");
    return (
      <div className="ui-msg-in" data-message-id={message.id} data-msg-type="asset_ref">
        <div className="mb-0.5 flex flex-wrap items-center gap-2 pl-0.5 text-[11px] text-[var(--ink-tertiary)]">
          <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
          <span>{time}</span>
          {replyButton}
        </div>
        {replyBlock}
        <div className="inline-flex max-w-[92%] items-center gap-2.5 rounded-2xl border border-[var(--line-soft)] bg-white px-3 py-2">
          <FileText className="h-4 w-4 shrink-0 text-[var(--brand)]" aria-hidden="true" />
          <div className="min-w-0">
            <p className="truncate text-[13px] font-medium text-[var(--ink-primary)]" title={assetTitle}>
              {assetTitle}
            </p>
            {message.content_text && message.content_text !== assetTitle && (
              <p className="truncate text-xs text-[var(--ink-secondary)]">{message.content_text}</p>
            )}
          </div>
          {assetId && onOpenAsset && (
            <Button variant="soft" size="xs" onClick={() => onOpenAsset(assetId)}>
              查看文件
            </Button>
          )}
        </div>
      </div>
    );
  }

  if (message.msg_type === "action_gate_card") {
    const gateId = typeof payload.gate_id === "string" ? payload.gate_id : message.id;
    const runId = typeof payload.run_id === "string" ? payload.run_id : null;
    return (
      <div className="ui-msg-in" data-message-id={message.id} data-msg-type="action_gate_card">
        <div className="mb-0.5 flex flex-wrap items-center gap-2 pl-0.5 text-[11px] text-[var(--ink-tertiary)]">
          <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
          <span>{time}</span>
          {replyButton}
        </div>
        {replyBlock}
        <ActionGateCard
          gate={{
            gateId,
            actionType: String(payload.action_type || "space_chat_broadcast"),
            title: String(payload.title || message.content_text || "高危外部动作确认"),
            summary: String(payload.summary || message.content_text || ""),
            targetLabel: String(payload.target_label || "当前协作空间"),
            riskLevel: String(payload.risk_level || "high"),
            expiresAt: typeof payload.expires_at === "string" ? payload.expires_at : null,
            status: typeof payload.status === "string" ? payload.status : "pending",
          }}
          busy={actionGateBusy}
          onDecide={onActionGateDecide && runId ? (id, act) => onActionGateDecide(id, act, runId) : undefined}
        />
      </div>
    );
  }

  if (message.msg_type === "proposal_card") {
    const proposalId = typeof payload.proposal_id === "string" ? payload.proposal_id : "";
    const summary = String(payload.proposal_summary || message.content_text || "计划变更待确认");
    const runId = typeof payload.run_id === "string" ? payload.run_id : null;
    return (
      <div className="ui-msg-in" data-message-id={message.id} data-msg-type="proposal_card">
        <div className="mb-0.5 flex flex-wrap items-center gap-2 pl-0.5 text-[11px] text-[var(--ink-tertiary)]">
          <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
          <span>{time}</span>
          {replyButton}
        </div>
        {replyBlock}
        <ProposalRefCard
          proposalId={proposalId || message.id}
          summary={summary}
          expiresAt={typeof payload.expires_at === "string" ? payload.expires_at : null}
          status={typeof payload.proposal_status === "string" ? payload.proposal_status : "pending"}
          changesCount={typeof payload.changes_count === "number" ? payload.changes_count : null}
          nowMs={nowMs}
          busy={proposalBusy}
          onDecide={proposalId && onDecideProposal ? (action, note) => onDecideProposal(proposalId, action, note, runId) : undefined}
          onOpenTaskGraph={onOpenTaskGraph}
        />
      </div>
    );
  }

  if (message.msg_type === "report_card") {
    const assetId = String(payload.report_asset_id || payload.asset_id || "");
    const title = String(payload.report_title || message.content_text || "单页 HTML 报告");
    const originId = typeof payload.origin_id === "string" ? payload.origin_id : null;
    const rawSummary = payload.evidence_summary;
    const evidenceSummary =
      rawSummary && typeof rawSummary === "object" && !Array.isArray(rawSummary)
        ? (rawSummary as Partial<Record<EvidenceTier, number>>)
        : null;
    return (
      <div className="ui-msg-in" data-message-id={message.id} data-msg-type="report_card">
        <div className="mb-0.5 flex flex-wrap items-center gap-2 pl-0.5 text-[11px] text-[var(--ink-tertiary)]">
          <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
          <span>{time}</span>
          {replyButton}
        </div>
        {replyBlock}
        <div className="max-w-[92%]">
          <ReportPreviewCard
            title={title}
            html={reportHtml}
            assetId={assetId || null}
            originId={originId}
            evidenceSummary={evidenceSummary}
            defaultOpen={!(onOpenReportTab || onOpenReport)}
            loading={reportLoading}
            saving={reportSaving}
            saved={reportSaved}
            onLoad={assetId && onLoadReport ? () => onLoadReport(assetId) : undefined}
            onSaveToSpace={assetId && onSaveReport ? () => onSaveReport(assetId, reportHtml || "", title) : undefined}
            onOpenAsset={onOpenAsset}
            onOpenReport={
              assetId && (onOpenReportTab || onOpenReport)
                ? () => {
                    if (onOpenReportTab) {
                      onOpenReportTab({ assetId, title, html: reportHtml ?? null, originId, evidenceSummary });
                    } else {
                      onOpenReport?.(assetId);
                    }
                  }
                : undefined
            }
          />
        </div>
      </div>
    );
  }

  const textBody = (
    <p className="whitespace-pre-wrap break-words text-sm leading-6">{message.content_text}</p>
  );

  if (message.sender_type === "agent") {
    return (
      <div className="ui-msg-in flex items-start gap-2" data-message-id={message.id} data-msg-type={message.msg_type}>
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[var(--brand-soft)] text-[var(--brand)]">
          <AiMark className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="mb-0.5 flex flex-wrap items-center gap-2 text-[11px] text-[var(--ink-tertiary)]">
            <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
            {mentioned && <span className="ui-chip">@助手</span>}
            <span>{time}</span>
            {replyButton}
          </div>
          {replyBlock}
          <div className="ui-bubble-ai inline-block max-w-[90%]">{textBody}</div>
        </div>
      </div>
    );
  }

  if (isOwnMessage(message, currentUserId)) {
    return (
      <div className="ui-msg-in flex flex-col items-end gap-0.5" data-message-id={message.id} data-msg-type={message.msg_type}>
        <div className="flex items-center gap-2 pr-0.5 text-[11px] text-[var(--ink-tertiary)]">
          {mentioned && <span className="ui-chip">@助手</span>}
          <span>{time}</span>
          {replyButton}
        </div>
        <div className="flex max-w-[85%] flex-col items-end">
          {replyBlock}
          <div className="ui-bubble-user">{textBody}</div>
        </div>
      </div>
    );
  }

  return (
    <div className="ui-msg-in flex flex-col gap-0.5" data-message-id={message.id} data-msg-type={message.msg_type}>
      <div className="flex flex-wrap items-center gap-2 pl-0.5 text-[11px] text-[var(--ink-tertiary)]">
        <span className="font-medium text-[var(--ink-secondary)]">{senderName}</span>
        {mentioned && <span className="ui-chip">@助手</span>}
        <span>{time}</span>
        {replyButton}
      </div>
      <div className="flex max-w-[88%] flex-col">
        {replyBlock}
        <div className="ui-bubble-ai">{textBody}</div>
      </div>
    </div>
  );
}
