"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, AtSign, FileText, Loader2, MessageSquare, PanelRightOpen, Paperclip, RefreshCw, ShieldAlert, X } from "lucide-react";
import { Button, EmptyState, Skeleton, cn } from "@/components/ui";
import {
  decideProposalAndResume,
  fetchReportHtml,
  listChatMessages,
  listSpaceProposals,
  saveReportToSpace,
  sendChatMessage,
  type ChatMessageCreateBody,
  type SpaceChatMessage,
} from "@/lib/space-chat-api";
import { SpaceChatMessageItem, type ReportOpenPayload } from "./SpaceChatMessageItem";
import {
  StructuredComposerInput,
  type StructuredComposerInputHandle,
} from "../composer/StructuredComposerInput";
import {
  DEFAULT_SLASH_COMMANDS,
  EMPTY_COMPOSER_VALUE,
  assistantCandidate,
  type ComposerCandidate,
  type ComposerInputValue,
} from "../composer/structuredComposerLogic";
import {
  SPACE_CHAT_BOUNDARIES,
  accessErrorMeta,
  applyProposalStatusOverrides,
  buildOutgoingMessage,
  chatSenderName,
  findReplyTarget,
  groupMessagesByDay,
  mergeMessages,
  messagePreview,
  normalizeSpaceChatPayload,
  spaceChatEligible,
  statusFromError,
} from "./spaceChatLogic";

export interface SpaceChatPanelProps {
  token?: string;
  drawerId: string;
  drawerName: string;
  /** 嵌在协作办公页里时，外层细页头已经显示空间名，卡片头不再重复「空间名 · 群聊」。 */
  hideDrawerName?: boolean;
  /** 站内轻群聊只绑定 collab 协作空间（drawer_type='collab'），其它类型直接拒绝进入。 */
  drawerType?: string;
  currentUserId?: string;
  displayNameById?: Record<string, string>;
  /** 当前协作空间里可被引用的文件（文件引用消息用，也作为 @ 提及候选）。 */
  spaceAssets?: Array<{ id: string; title: string }>;
  /** 可用的技能（斜杠 `/` 菜单候选）；不传时仍提供内置协作命令。 */
  skills?: Array<{ id: string; name: string; hint?: string }>;
  /** 提供 initialMessages 时跳过首次加载（离线预览 / 测试）；不提供时挂载后自动拉取。 */
  initialMessages?: SpaceChatMessage[];
  /** 首屏第一页之后是否还有更早消息的游标（离线预览 / 测试注入用；正常由列表接口返回）。 */
  initialNextCursor?: string | null;
  /** 外部实时通道（如 Harness 回调 / SSE）推来的新消息：按 id 去重合并进消息流。 */
  incomingMessages?: SpaceChatMessage[];
  /** 自动刷新最新消息的间隔（毫秒）；只在有 token 且未传 initialMessages 时生效，0 / 不传关闭。 */
  pollIntervalMs?: number;
  /** 外部递增此数字时增量刷新最新消息，不卸载组件、不丢滚动位置与已缓存报告。 */
  refreshNonce?: number;
  /** Harness 网关前缀（与 UnifiedComposer 同一参数）；透传给 decide 后的 resume 调用。 */
  harnessBase?: string;
  initialErrorStatus?: number | null;
  nowMs?: number | null;
  reportHtmlById?: Record<string, string>;
  /** 传入统一超级输入框（UnifiedComposer）等自定义输入区时替换内置消息输入条。 */
  composerSlot?: React.ReactNode;
  onSend?: (body: ChatMessageCreateBody) => Promise<SpaceChatMessage | null | void> | SpaceChatMessage | null | void;
  onDecideProposal?: (proposalId: string, action: "approve" | "counter_propose", note?: string, runId?: string | null) => Promise<unknown> | unknown;
  onActionGateDecide?: (gateId: string, action: "approve" | "reject", runId?: string | null) => Promise<void> | void;
  actionGateBusyId?: string | null;
  onLoadReport?: (assetId: string) => Promise<string> | string;
  onSaveReport?: (assetId: string, html: string, title: string) => Promise<void> | void;
  onOpenAsset?: (assetId: string) => void;
  onOpenReport?: (assetId: string) => void;
  onOpenReportTab?: (report: ReportOpenPayload) => void;
  onOpenTaskGraph?: () => void;
  previewTabCount?: number;
  previewOpen?: boolean;
  onTogglePreview?: () => void;
  className?: string;
}

const SPACE_CHAT_ASSISTANT_CANDIDATE = assistantCandidate();

/**
 * 站内轻群聊面板（严格 6 项边界）：
 * 绑定协作空间 · 文字 / 文件引用 / 回复 · 快捷 @助手 · 消息内渲染提案确认卡与 HTML 报告卡 ·
 * 确认结果回写任务图 · 被移出空间后 403 实时失效（读取与发送都立刻切到无权限态）。
 * 只做 6 项边界内的事，不提供任何独立社交关系或音视频能力。
 */
export function SpaceChatPanel({
  token,
  drawerId,
  drawerName,
  hideDrawerName = false,
  drawerType = "collab",
  currentUserId,
  displayNameById,
  spaceAssets,
  skills,
  initialMessages,
  initialNextCursor = null,
  incomingMessages,
  pollIntervalMs = 0,
  refreshNonce = 0,
  harnessBase = "",
  initialErrorStatus = null,
  nowMs,
  reportHtmlById,
  composerSlot,
  onSend,
  onDecideProposal,
  onActionGateDecide,
  actionGateBusyId = null,
  onLoadReport,
  onSaveReport,
  onOpenAsset,
  onOpenReport,
  onOpenReportTab,
  onOpenTaskGraph,
  previewTabCount = 0,
  previewOpen = false,
  onTogglePreview,
  className,
}: SpaceChatPanelProps) {
  const eligible = spaceChatEligible(drawerType);
  const controlledInitial = initialMessages !== undefined;
  const [messages, setMessages] = useState<SpaceChatMessage[]>(() => mergeMessages([], initialMessages || []));
  const [loading, setLoading] = useState<boolean>(!controlledInitial && eligible && Boolean(token && drawerId));
  const [refreshing, setRefreshing] = useState(false);
  const [olderLoading, setOlderLoading] = useState(false);
  const [nextCursor, setNextCursor] = useState<string | null>(initialNextCursor);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(initialErrorStatus);
  const [errorDetail, setErrorDetail] = useState<string | null>(null);
  const [loadRound, setLoadRound] = useState(0);
  const [composerValue, setComposerValue] = useState<ComposerInputValue>(EMPTY_COMPOSER_VALUE);
  const composerValueRef = useRef<ComposerInputValue>(EMPTY_COMPOSER_VALUE);
  const [replyTarget, setReplyTarget] = useState<SpaceChatMessage | null>(null);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const [assetMenuOpen, setAssetMenuOpen] = useState(false);
  const [reportHtmlMap, setReportHtmlMap] = useState<Record<string, string>>({});
  const [reportLoading, setReportLoading] = useState<Record<string, boolean>>({});
  const [reportSaving, setReportSaving] = useState<Record<string, boolean>>({});
  const [reportSaved, setReportSaved] = useState<Record<string, boolean>>({});
  const [proposalBusyMap, setProposalBusyMap] = useState<Record<string, boolean>>({});
  const [proposalNotice, setProposalNotice] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<StructuredComposerInputHandle | null>(null);
  const assetBtnRef = useRef<HTMLButtonElement | null>(null);
  const assetMenuRef = useRef<HTMLDivElement | null>(null);
  const prevDrawerRef = useRef(drawerId);
  const refreshingRef = useRef(false);
  // 群聊消息落库后不可改写；提案真实状态（已同意/已改/已拒绝/已过期）由这里记住并覆盖消息里的 pending。
  const proposalOverridesRef = useRef<Record<string, string>>({});
  const syncedProposalIdsRef = useRef("");

  const mergeIncoming = useCallback((incoming: readonly SpaceChatMessage[], replace = false) => {
    setMessages((prev) => applyProposalStatusOverrides(
      replace ? [...incoming] : mergeMessages(prev, incoming),
      proposalOverridesRef.current,
    ));
  }, []);

  const recordProposalStatus = useCallback((proposalId: string, status: string) => {
    if (!proposalId || !status) return;
    proposalOverridesRef.current = { ...proposalOverridesRef.current, [proposalId]: status };
    setMessages((prev) => prev.map((item) => {
      if (item.msg_type !== "proposal_card") return item;
      const payload = normalizeSpaceChatPayload(item.payload_json);
      if (payload.proposal_id !== proposalId) return item;
      return { ...item, payload_json: { ...payload, proposal_status: status } };
    }));
  }, []);

  const scrollToBottom = () => {
    if (typeof window === "undefined") return;
    window.requestAnimationFrame(() => {
      const el = listRef.current;
      if (el) el.scrollTop = el.scrollHeight;
    });
  };

  const handleComposerChange = useCallback(
    (value: ComposerInputValue) => {
      composerValueRef.current = value;
      setComposerValue(value);
      setSendError((prev) => (prev ? null : prev));
    },
    [],
  );

  // 切换协作空间：清空上一个空间的消息与本地状态，不能把别的空间的消息混进来。
  useEffect(() => {
    if (prevDrawerRef.current === drawerId) return;
    prevDrawerRef.current = drawerId;
    setMessages([]);
    setNextCursor(initialNextCursor);
    setHistoryError(null);
    setLoading(!controlledInitial && eligible && Boolean(token && drawerId));
    composerValueRef.current = EMPTY_COMPOSER_VALUE;
    setComposerValue(EMPTY_COMPOSER_VALUE);
    composerRef.current?.clear();
    setReplyTarget(null);
    setSendError(null);
    setReportHtmlMap({});
    setReportLoading({});
    setReportSaving({});
    setReportSaved({});
    setProposalBusyMap({});
    setProposalNotice(null);
    setErrorStatus(initialErrorStatus);
    setErrorDetail(null);
    proposalOverridesRef.current = {};
    syncedProposalIdsRef.current = "";
  }, [drawerId, initialNextCursor, controlledInitial, eligible, token, initialErrorStatus]);

  // 外部实时推送 / 父组件补充的历史消息：只按 id 去重合并，不覆盖本地已发送的消息。
  useEffect(() => {
    if (!incomingMessages || incomingMessages.length === 0) return;
    mergeIncoming(incomingMessages);
  }, [incomingMessages, mergeIncoming]);

  useEffect(() => {
    if (initialMessages === undefined || initialMessages.length === 0) return;
    mergeIncoming(initialMessages);
  }, [initialMessages, mergeIncoming]);

  const refreshMessages = useCallback(async () => {
    if (!eligible || !token || !drawerId || refreshingRef.current) return;
    refreshingRef.current = true;
    setRefreshing(true);
    setHistoryError(null);
    try {
      const page = await listChatMessages(token, drawerId);
      mergeIncoming(page.messages);
      setNextCursor(page.next_cursor);
    } catch (err: unknown) {
      const status = statusFromError(err);
      if (status === 403) {
        setErrorStatus(403);
        setErrorDetail((err as Error)?.message || null);
      } else {
        setHistoryError((err as Error)?.message || "刷新消息失败，请稍后重试");
      }
    } finally {
      refreshingRef.current = false;
      setRefreshing(false);
    }
  }, [eligible, token, drawerId, mergeIncoming]);

  const loadOlderMessages = async () => {
    if (!eligible || !token || !drawerId || !nextCursor || olderLoading) return;
    setOlderLoading(true);
    setHistoryError(null);
    try {
      const page = await listChatMessages(token, drawerId, { cursor: nextCursor, limit: 50 });
      mergeIncoming(page.messages);
      setNextCursor(page.next_cursor);
    } catch (err: unknown) {
      const status = statusFromError(err);
      if (status === 403) {
        setErrorStatus(403);
        setErrorDetail((err as Error)?.message || null);
      } else {
        setHistoryError((err as Error)?.message || "加载更早消息失败，请稍后重试");
      }
    } finally {
      setOlderLoading(false);
    }
  };

  useEffect(() => {
    if (controlledInitial || !eligible || !token || !drawerId) return;
    let cancelled = false;
    setLoading(true);
    setErrorStatus(null);
    setErrorDetail(null);
    setHistoryError(null);
    listChatMessages(token, drawerId)
      .then((page) => {
        if (cancelled) return;
        mergeIncoming(page.messages);
        setNextCursor(page.next_cursor);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setErrorStatus(statusFromError(err) ?? -1);
        setErrorDetail((err as Error)?.message || null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [controlledInitial, eligible, token, drawerId, loadRound, mergeIncoming]);

  // 提案卡在群聊里只是入口，真实状态在 collab_proposals；进入/刷新后按服务端状态覆盖 pending。
  useEffect(() => {
    if (controlledInitial || !eligible || !token || !drawerId) return;
    const pendingIds = messages
      .filter((message) => {
        if (message.msg_type !== "proposal_card") return false;
        const payload = normalizeSpaceChatPayload(message.payload_json);
        const proposalId = typeof payload.proposal_id === "string" ? payload.proposal_id : "";
        if (!proposalId) return false;
        const known = proposalOverridesRef.current[proposalId];
        const current = known || (typeof payload.proposal_status === "string" ? payload.proposal_status : "pending");
        return current === "pending";
      })
      .map((message) => String(normalizeSpaceChatPayload(message.payload_json).proposal_id || ""))
      .filter(Boolean)
      .sort();
    if (pendingIds.length === 0) return;
    const syncKey = `${drawerId}:${pendingIds.join(",")}`;
    if (syncedProposalIdsRef.current === syncKey) return;
    syncedProposalIdsRef.current = syncKey;
    let cancelled = false;
    listSpaceProposals(token, drawerId)
      .then((proposals) => {
        if (cancelled) return;
        const statusById = new Map(proposals.map((item) => [item.id, item.status]));
        for (const proposalId of pendingIds) {
          const status = statusById.get(proposalId);
          if (status && status !== "pending") recordProposalStatus(proposalId, status);
        }
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (statusFromError(err) === 403) {
          setErrorStatus(403);
          setErrorDetail((err as Error)?.message || null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [messages, controlledInitial, eligible, token, drawerId, loadRound, recordProposalStatus]);

  useEffect(() => {
    if (refreshNonce <= 0 || controlledInitial || !eligible || !token || !drawerId) return;
    void refreshMessages();
  }, [refreshNonce, controlledInitial, eligible, token, drawerId, refreshMessages]);

  useEffect(() => {
    if (!pollIntervalMs || pollIntervalMs <= 0 || controlledInitial || !eligible || !token || !drawerId || errorStatus !== null) return;
    const timer = window.setInterval(() => {
      void refreshMessages();
    }, pollIntervalMs);
    return () => window.clearInterval(timer);
  }, [pollIntervalMs, controlledInitial, eligible, token, drawerId, errorStatus, refreshMessages]);

  useEffect(() => {
    if (!assetMenuOpen) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (assetBtnRef.current?.contains(target) || assetMenuRef.current?.contains(target)) return;
      setAssetMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setAssetMenuOpen(false);
    };
    const onViewportChange = () => setAssetMenuOpen(false);
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onViewportChange);
    window.addEventListener("scroll", onViewportChange, true);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onViewportChange);
      window.removeEventListener("scroll", onViewportChange, true);
    };
  }, [assetMenuOpen]);

  const appendMessage = (message: SpaceChatMessage) => mergeIncoming([message]);

  const performSend = useCallback(
    async (body: ChatMessageCreateBody): Promise<boolean> => {
      setSending(true);
      setSendError(null);
      try {
        if (!onSend && !token) {
          // 没有接入发送通道时不假装发出去，留草稿并明确报错。
          setSendError("尚未连接服务，消息没有发出");
          return false;
        }
        let created: SpaceChatMessage | null | void = null;
        if (onSend) created = await onSend(body);
        else created = await sendChatMessage(token as string, drawerId, body);
        if (created && typeof created === "object" && typeof created.id === "string") {
          appendMessage(created);
        } else if (!onSend) {
          // 服务端未返回消息体时先乐观上屏；刷新后按 id 去重合并。
          appendMessage({
            id: `local-${Date.now()}`,
            drawer_id: drawerId,
            sender_type: "user",
            sender_user_id: currentUserId ?? null,
            msg_type: body.msg_type,
            content_text: body.content_text,
            reply_to_message_id: body.reply_to_message_id ?? null,
            payload_json: body.payload_json ?? {},
            mentions_assistant: body.mentions_assistant ?? false,
            created_at: new Date().toISOString(),
          });
        }
        return true;
      } catch (err) {
        const status = statusFromError(err);
        if (status === 403) {
          // 权限随空间实时失效：发送被拒立刻切到无权限态，不再显示输入框。
          setErrorStatus(403);
          setErrorDetail((err as Error)?.message || null);
          return false;
        }
        setSendError((err as Error)?.message || "发送失败，请稍后重试");
        return false;
      } finally {
        setSending(false);
      }
    },
    [onSend, token, drawerId, currentUserId],
  );

  const handleSendText = async () => {
    if (sending) return;
    const current = composerValueRef.current;
    const body = buildOutgoingMessage({
      text: current.text,
      replyToMessageId: replyTarget?.id ?? null,
      mentionsAssistant: current.assistantMentioned,
      structured: current,
    });
    if (!body) return;
    const ok = await performSend(body);
    if (ok) {
      composerRef.current?.clear();
      composerValueRef.current = EMPTY_COMPOSER_VALUE;
      setComposerValue(EMPTY_COMPOSER_VALUE);
      setReplyTarget(null);
      scrollToBottom();
    }
  };

  const handleSendAsset = async (asset: { id: string; title: string }) => {
    setAssetMenuOpen(false);
    if (sending) return;
    const body = buildOutgoingMessage({ asset, replyToMessageId: replyTarget?.id ?? null });
    if (!body) return;
    const ok = await performSend(body);
    if (ok) {
      setReplyTarget(null);
      scrollToBottom();
    }
  };

  const handleMentionAssistant = () => {
    const editor = composerRef.current;
    if (!editor) return;
    // 快捷按钮也必须插入结构化 @助手 Token，而不是往正文拼字符串。
    editor.insertCandidate(SPACE_CHAT_ASSISTANT_CANDIDATE);
  };

  const composerCandidates = useMemo<ComposerCandidate[]>(() => {
    const list: ComposerCandidate[] = [SPACE_CHAT_ASSISTANT_CANDIDATE];
    for (const [userId, displayName] of Object.entries(displayNameById || {})) {
      if (!userId || !displayName || userId === currentUserId) continue;
      list.push({
        id: userId,
        trigger: "@",
        kind: "member",
        label: displayName,
        description: "空间成员",
        keywords: [userId, "成员", "member"],
        invokesAssistant: false,
      });
    }
    for (const asset of spaceAssets || []) {
      if (!asset?.id || !asset?.title) continue;
      list.push({
        id: asset.id,
        trigger: "@",
        kind: "file",
        label: asset.title,
        description: "引用空间文件",
        keywords: [asset.id, "文件", "file"],
        invokesAssistant: false,
      });
    }
    for (const command of DEFAULT_SLASH_COMMANDS) list.push(command);
    for (const skill of skills || []) {
      if (!skill?.id || !skill?.name) continue;
      list.push({
        id: skill.id,
        trigger: "/",
        kind: "skill",
        label: skill.name,
        description: skill.hint || "调用技能",
        keywords: [skill.id, "技能", "skill"],
        invokesAssistant: true,
      });
    }
    return list;
  }, [displayNameById, currentUserId, spaceAssets, skills]);

  const handleDecideProposal = async (
    proposalId: string,
    action: "approve" | "counter_propose",
    note?: string,
    runId?: string | null,
  ) => {
    setProposalNotice(null);
    setProposalBusyMap((prev) => ({ ...prev, [proposalId]: true }));
    try {
      if (onDecideProposal) {
        await onDecideProposal(proposalId, action, note, runId);
        return;
      }
      if (!token) throw new Error("尚未连接服务，无法提交确认");
      const result = await decideProposalAndResume(token, drawerId, proposalId, action, { counterNote: note, runId, harnessBase });
      if (result.resumeError) setProposalNotice(`计划已确认，但通知 AI 继续执行失败：${result.resumeError}`);
      recordProposalStatus(proposalId, action === "approve" ? "approved" : "counter_proposed");
    } catch (err) {
      // 确认瞬间被移出空间：和发消息一样立刻切到无权限态（权限随空间实时失效）。
      if (statusFromError(err) === 403) {
        setErrorStatus(403);
        setErrorDetail((err as Error)?.message || null);
      }
      throw err;
    } finally {
      setProposalBusyMap((prev) => {
        const next = { ...prev };
        delete next[proposalId];
        return next;
      });
    }
  };

  const handleLoadReport = async (assetId: string) => {
    if (reportLoading[assetId]) return;
    setReportLoading((prev) => ({ ...prev, [assetId]: true }));
    try {
      let html = "";
      if (onLoadReport) html = await onLoadReport(assetId);
      else if (token) html = await fetchReportHtml(token, assetId);
      else throw new Error("尚未连接服务，无法加载报告");
      if (html) setReportHtmlMap((prev) => ({ ...prev, [assetId]: html }));
      else setSendError("报告内容为空，未能加载预览");
    } catch (err) {
      const status = statusFromError(err);
      if (status === 403) {
        setErrorStatus(403);
        setErrorDetail((err as Error)?.message || null);
      } else {
        setSendError((err as Error)?.message || "报告加载失败，请稍后重试");
      }
    } finally {
      setReportLoading((prev) => {
        const next = { ...prev };
        delete next[assetId];
        return next;
      });
    }
  };

  const handleSaveReport = async (assetId: string, html: string, title: string) => {
    if (reportSaving[assetId] || reportSaved[assetId]) return;
    setReportSaving((prev) => ({ ...prev, [assetId]: true }));
    try {
      if (onSaveReport) await onSaveReport(assetId, html, title);
      else if (token) await saveReportToSpace(token, drawerId, { html, title });
      else throw new Error("尚未连接服务，无法回存空间");
      setReportSaved((prev) => ({ ...prev, [assetId]: true }));
      setSendError(null);
    } catch (err) {
      if (statusFromError(err) === 403) {
        setErrorStatus(403);
        setErrorDetail((err as Error)?.message || null);
      } else {
        setSendError((err as Error)?.message || "回存空间失败，请稍后重试");
      }
    } finally {
      setReportSaving((prev) => {
        const next = { ...prev };
        delete next[assetId];
        return next;
      });
    }
  };

  if (!eligible) {
    return (
      <section className={cn("ui-card flex flex-col items-center gap-2 px-4 py-10 text-center", className)} aria-label="站内轻群聊">
        <ShieldAlert className="h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.5} aria-hidden="true" />
        <h3 className="text-sm font-semibold text-[var(--ink-primary)]">站内轻群聊只绑定协作空间</h3>
        <p className="max-w-sm text-xs leading-5 text-[var(--ink-secondary)]">当前入口不是协作空间，无法创建或进入群聊。请先进入一个协作空间再来。</p>
      </section>
    );
  }

  if (errorStatus !== null) {
    const notice = accessErrorMeta(errorStatus === -1 ? null : errorStatus, errorDetail);
    return (
      <section className={cn("ui-card flex flex-col items-center gap-2 px-4 py-10 text-center", className)} aria-label="站内轻群聊" data-access-error={errorStatus}>
        <ShieldAlert className="h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.5} aria-hidden="true" />
        <h3 className="text-sm font-semibold text-[var(--ink-primary)]">{notice.title}</h3>
        <p className="max-w-sm text-xs leading-5 text-[var(--ink-secondary)]">{notice.message}</p>
        <Button variant="outline" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => setLoadRound((v) => v + 1)}>重新检查权限</Button>
      </section>
    );
  }
  const grouped = groupMessagesByDay(messages, nowMs ?? Date.now());
  return (
    <section className={cn("ui-card flex min-h-[420px] flex-col overflow-hidden", className)} aria-label={`协作群聊：${drawerName}`} data-drawer-id={drawerId}>
      <header className="flex flex-wrap items-center gap-2 border-b border-[var(--line-soft)] px-4 py-3">
        <MessageSquare className="h-4 w-4 shrink-0 text-[var(--ink-secondary)]" aria-hidden="true" />
        <h3 className="min-w-0 truncate text-[15px] font-semibold tracking-tight text-[var(--ink-primary)]">{hideDrawerName ? "群聊" : `${drawerName} · 群聊`}</h3>
        <span className="ui-chip">仅本空间成员可见</span>
        <span className="min-w-0 flex-1" />
        {previewTabCount > 0 && onTogglePreview && (
          <Button variant={previewOpen ? "primary-soft" : "outline"} size="xs" icon={<PanelRightOpen className="h-3.5 w-3.5" />} onClick={onTogglePreview} aria-expanded={previewOpen}>
            {previewOpen ? "预览中" : "预览"} ({previewTabCount})
          </Button>
        )}
        {token && (
          <button type="button" onClick={() => void refreshMessages()} disabled={refreshing || loading} aria-label="刷新消息" title="刷新消息（看看 AI 是否已回复或写回卡片）" className="ui-press inline-flex h-7 w-7 items-center justify-center rounded-full text-[var(--ink-tertiary)] hover:bg-black/[0.05] disabled:opacity-40">
            <RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} aria-hidden="true" />
          </button>
        )}
        <span className="text-[11px] text-[var(--ink-tertiary)]">权限随空间实时生效</span>
      </header>
      <div ref={listRef} role="log" aria-live="polite" aria-label="群聊消息流" className="flex-1 space-y-3 overflow-y-auto px-4 py-3">
        {!loading && nextCursor && <div className="flex justify-center"><Button variant="ghost" size="xs" loading={olderLoading} onClick={() => void loadOlderMessages()}>加载更早消息</Button></div>}
        {historyError && <p role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-center text-xs text-red-700">{historyError}</p>}
        {loading ? (
          <div className="space-y-3" aria-label="正在加载消息"><Skeleton className="h-9 w-2/3" /><Skeleton className="ml-auto h-9 w-1/2" /><Skeleton className="h-16 w-3/4" /></div>
        ) : messages.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center">
            <EmptyState icon={MessageSquare}>
              <p className="text-sm font-medium text-[var(--ink-primary)]">还没有消息</p>
              <p className="max-w-sm text-xs leading-5">在这里聊文字、引用空间文件或 @助手 拆解任务；卡片上的确认结果会直接回写任务图。</p>
            </EmptyState>
            <ul className="mt-1 flex flex-wrap justify-center gap-1.5" aria-label="站内轻群聊只做这些">
              {SPACE_CHAT_BOUNDARIES.map((item) => <li key={item} className="ui-chip">{item}</li>)}
            </ul>
          </div>
        ) : grouped.map((group) => (
          <div key={group.dayKey} className="space-y-3">
            <div className="flex items-center gap-2" aria-hidden="true">
              <span className="h-px flex-1 bg-black/[0.05]" /><span className="text-[11px] text-[var(--ink-tertiary)]">{group.label}</span><span className="h-px flex-1 bg-black/[0.05]" />
            </div>
            {group.messages.map((message) => {
              const payload = normalizeSpaceChatPayload(message.payload_json);
              const reportAssetId = message.msg_type === "report_card" ? String(payload.report_asset_id || payload.asset_id || "") : "";
              const proposalId = message.msg_type === "proposal_card" ? String(payload.proposal_id || "") : "";
              const gateId = message.msg_type === "action_gate_card" ? String(payload.gate_id || "") : "";
              return (
                <SpaceChatMessageItem
                  key={message.id} message={message} currentUserId={currentUserId} displayNameById={displayNameById}
                  replyTarget={findReplyTarget(messages, message.reply_to_message_id)} nowMs={nowMs}
                  reportHtml={reportAssetId ? reportHtmlMap[reportAssetId] ?? reportHtmlById?.[reportAssetId] ?? null : null}
                  reportLoading={Boolean(reportLoading[reportAssetId])} reportSaving={Boolean(reportSaving[reportAssetId])}
                  reportSaved={Boolean(reportSaved[reportAssetId])} proposalBusy={Boolean(proposalBusyMap[proposalId])}
                  actionGateBusy={Boolean(gateId && actionGateBusyId === gateId)}
                  onReply={(target) => { setReplyTarget(target); composerRef.current?.focus(); }}
                  onOpenAsset={onOpenAsset} onOpenReport={onOpenReport} onOpenReportTab={onOpenReportTab}
                  onLoadReport={handleLoadReport} onSaveReport={handleSaveReport} onOpenTaskGraph={onOpenTaskGraph}
                  onDecideProposal={handleDecideProposal} onActionGateDecide={onActionGateDecide}
                />
              );
            })}
          </div>
        ))}
      </div>
      {proposalNotice && <p role="status" className="mx-4 mb-2 rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">{proposalNotice}</p>}
      {composerSlot ? <div className="border-t border-[var(--line-soft)] px-3 pb-3 pt-2">{composerSlot}</div> : (
        <form onSubmit={(e) => { e.preventDefault(); void handleSendText(); }} className="border-t border-[var(--line-soft)] px-3 pb-3 pt-2">
          {replyTarget && (
            <div className="mb-2 flex items-center gap-2 rounded-full border border-black/[0.06] bg-[#fafafa] px-3 py-1.5 text-xs text-[var(--ink-secondary)]">
              <span className="min-w-0 flex-1 truncate">回复 {chatSenderName(replyTarget, { currentUserId, displayNameById })}：{messagePreview(replyTarget, 40)}</span>
              <button type="button" onClick={() => setReplyTarget(null)} aria-label="取消回复" title="取消回复" className="ui-press rounded-full p-0.5 hover:bg-black/[0.06]"><X className="h-3.5 w-3.5" aria-hidden="true" /></button>
            </div>
          )}
          {sendError && <p role="alert" className="mb-2 rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{sendError}</p>}
          <div className="ui-composer flex items-end gap-1.5 py-1.5 pl-4 pr-2">
            <StructuredComposerInput
              ref={composerRef} candidates={composerCandidates} onValueChange={handleComposerChange}
              onSubmit={() => { void handleSendText(); }} ariaLabel="输入群聊消息" placeholder="发消息，输入 @ 提及助手/成员，输入 / 使用命令…"
              className="flex-1" editorClassName="min-h-[24px] max-h-32"
            />
            <div className="flex shrink-0 items-center gap-0.5">
              <button type="button" onClick={handleMentionAssistant} aria-label="快捷 @助手" title="快捷 @助手" className="ui-press inline-flex h-8 items-center gap-1 rounded-full px-2 text-xs font-medium text-[var(--ink-secondary)] hover:bg-black/[0.05]">
                <AtSign className="h-3.5 w-3.5" aria-hidden="true" />助手
              </button>
              <div className="relative">
                <button ref={assetBtnRef} type="button" onClick={() => setAssetMenuOpen((v) => !v)} aria-haspopup="menu" aria-expanded={assetMenuOpen} aria-label="引用文件" title="引用空间文件" disabled={!spaceAssets || spaceAssets.length === 0} className="ui-press inline-flex h-8 items-center gap-1 rounded-full px-2 text-xs font-medium text-[var(--ink-secondary)] hover:bg-black/[0.05] disabled:cursor-not-allowed disabled:opacity-40">
                  <Paperclip className="h-3.5 w-3.5" aria-hidden="true" />引用文件
                </button>
                {assetMenuOpen && spaceAssets && spaceAssets.length > 0 && (
                  <div ref={assetMenuRef} role="menu" aria-label="选择要引用的文件" className="ui-menu ui-enter-scale absolute bottom-full right-0 z-[70] mb-2 max-h-60 w-64 overflow-y-auto">
                    {spaceAssets.map((asset) => (
                      <button key={asset.id} type="button" role="menuitem" onClick={() => void handleSendAsset(asset)} className="ui-menu-item">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" aria-hidden="true" /><span className="truncate">{asset.title}</span>
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <button type="submit" aria-label="发送消息" title="发送（Enter）" disabled={sending || !composerValue.text.trim()} className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--brand)] text-white hover:opacity-90 disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[var(--ink-quaternary)]">
                {sending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <ArrowUp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />}
              </button>
            </div>
          </div>
        </form>
      )}
    </section>
  );
}
