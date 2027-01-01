"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowLeft, ListTodo, MessageSquare } from "lucide-react";
import { PageHeader, Skeleton, btnClass } from "@/components/ui";
import { RunProgressCard } from "@/components/run-progress/RunProgressCard";
import { useRunEventStream } from "@/components/run-progress/useRunEventStream";
import { SpaceChatPanel } from "@/components/space-chat/SpaceChatPanel";
import { api } from "@/lib/api";
import { createCollabTasksApi } from "@/lib/collab-tasks-api";
import {
  sendChatMessage,
  startHarnessRun,
  type ChatMessageCreateBody,
  type SpaceChatMessage,
} from "@/lib/space-chat-api";

export interface SpaceChatWorkspaceProps {
  drawerId: string;
  initialRunId?: string | null;
  initialGoalId?: string | null;
  embedded?: boolean;
  tokenProp?: string | null;
  drawerNameProp?: string;
  drawerTypeProp?: string;
  currentUserIdProp?: string;
  onOpenTaskGraph?: () => void;
}

/**
 * 协作空间轻群聊工作区（既可作为 /spaces/[drawerId]/chat 独立深链，也可内嵌在主工作台「协作办公」内）：
 * - 完整保留 SpaceChatPanel 内置输入条（回复、引用空间文件、快捷 @助手）；
 * - 发消息带 @助手 / @AI 时自动调用 Harness 启动 LangGraph 协作轮次并挂接 SSE 进度卡；
 * - 消息发送与轮次状态变化通过 refreshNonce 增量刷新，不卸载组件、不丢滚动位置与报告缓存。
 */
export function SpaceChatWorkspace({
  drawerId,
  initialRunId = null,
  initialGoalId = null,
  embedded = false,
  tokenProp = null,
  drawerNameProp,
  drawerTypeProp,
  currentUserIdProp,
  onOpenTaskGraph,
}: SpaceChatWorkspaceProps) {
  const [ready, setReady] = useState(Boolean(embedded && tokenProp));
  const [token, setToken] = useState<string | null>(tokenProp);
  const [drawerName, setDrawerName] = useState(drawerNameProp || "协作空间");
  const [drawerType, setDrawerType] = useState<string>(drawerTypeProp || "collab");
  const [drawerMetaLoaded, setDrawerMetaLoaded] = useState(Boolean(drawerTypeProp));
  const [currentUserId, setCurrentUserId] = useState<string | undefined>(currentUserIdProp);
  const [displayNameById, setDisplayNameById] = useState<Record<string, string>>({});
  const [spaceAssets, setSpaceAssets] = useState<Array<{ id: string; title: string }>>([]);
  const [activeGoalId, setActiveGoalId] = useState<string | null>(initialGoalId);
  const [activeRunId, setActiveRunId] = useState<string | null>(initialRunId);
  const [assistantNotice, setAssistantNotice] = useState<string | null>(null);
  const [refreshNonce, setRefreshNonce] = useState(0);
  const lastRunStatusRef = useRef<string>("");

  useEffect(() => {
    if (tokenProp) {
      setToken(tokenProp);
      setReady(true);
      return;
    }
    let saved: string | null = null;
    try {
      saved = window.localStorage.getItem("dh_jwt");
    } catch {
      /* storage blocked */
    }
    setToken(saved);
    setReady(true);
  }, [tokenProp]);

  useEffect(() => {
    if (drawerNameProp) setDrawerName(drawerNameProp);
    if (drawerTypeProp) {
      setDrawerType(drawerTypeProp);
      setDrawerMetaLoaded(true);
    }
    if (currentUserIdProp) setCurrentUserId(currentUserIdProp);
    if (initialGoalId) setActiveGoalId(initialGoalId);
  }, [drawerNameProp, drawerTypeProp, currentUserIdProp, initialGoalId]);

  useEffect(() => {
    if (!ready || !token) return;
    let cancelled = false;
    void (async () => {
      if (!drawerTypeProp || !drawerNameProp) {
        try {
          const res = await api.listDrawers(token);
          const found = [...res.accessible, ...res.discoverable].find((d) => d.id === drawerId);
          if (!cancelled && found) {
            setDrawerName(found.name);
            setDrawerType(found.drawer_type);
          }
        } catch {
          /* 权限错误交由 SpaceChatPanel 实时展示 403 态 */
        } finally {
          if (!cancelled) setDrawerMetaLoaded(true);
        }
      }
      if (!currentUserIdProp) {
        try {
          const meResp = await fetch("/api/v1/auth/me", { headers: { Authorization: `Bearer ${token}` } });
          if (meResp.ok) {
            const me = (await meResp.json()) as { id?: string };
            if (!cancelled && me?.id) setCurrentUserId(me.id);
          }
        } catch {
          /* 拿不到当前用户 id 时仅影响本人气泡高亮 */
        }
      }
      try {
        const users = await api.listUsers(token);
        if (!cancelled) {
          const map: Record<string, string> = {};
          for (const u of users) map[u.id] = u.display_name || u.username;
          setDisplayNameById(map);
        }
      } catch {
        /* 姓名映射可选 */
      }
      try {
        const assets = await api.listAssets(token, drawerId);
        if (!cancelled) {
          setSpaceAssets(assets.map((a) => ({ id: a.id, title: a.title })));
        }
      } catch {
        /* 可引用文件列表可选 */
      }
      if (!initialGoalId && (!drawerTypeProp || drawerTypeProp === "collab")) {
        try {
          const goals = await createCollabTasksApi({ token, drawerId, mock: false }).listGoals();
          if (!cancelled) {
            const active = goals.find((g) => g.status === "active") ?? goals[0];
            setActiveGoalId(active?.id ?? null);
          }
        } catch {
          /* 空间无目标或无权限时保持 null，@助手 会给出明确提示 */
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [ready, token, drawerId, drawerTypeProp, drawerNameProp, currentUserIdProp, initialGoalId]);

  const stream = useRunEventStream({
    runId: activeRunId,
    token: token || undefined,
    enabled: Boolean(activeRunId && token),
  });

  useEffect(() => {
    const sig = `${stream.state.status}:${stream.state.pendingApproval ? "wait" : ""}`;
    if (sig === lastRunStatusRef.current) return;
    lastRunStatusRef.current = sig;
    if (stream.state.status === "done" || stream.state.status === "failed" || stream.state.pendingApproval) {
      setRefreshNonce((value) => value + 1);
    }
  }, [stream.state.status, stream.state.pendingApproval]);

  const handlePanelSend = useCallback(
    async (body: ChatMessageCreateBody): Promise<SpaceChatMessage | null> => {
      if (!token) throw new Error("尚未登录，消息没有发出");
      setAssistantNotice(null);
      const mentionsAssistant = Boolean(body.mentions_assistant) || /@助手|@AI/i.test(body.content_text);
      const created = await sendChatMessage(token, drawerId, {
        ...body,
        msg_type: mentionsAssistant && body.msg_type === "text" ? "ai_command" : body.msg_type,
        mentions_assistant: mentionsAssistant,
      });

      if (mentionsAssistant) {
        let goalId = activeGoalId;
        if (!goalId) {
          try {
            const goals = await createCollabTasksApi({ token, drawerId, mock: false }).listGoals();
            const picked = goals.find((g) => g.status === "active") ?? goals[0];
            goalId = picked?.id ?? null;
            if (goalId) setActiveGoalId(goalId);
          } catch {
            goalId = null;
          }
        }
        if (!goalId) {
          setAssistantNotice("消息已发到群聊。当前空间还没有协作目标，先在「协作任务」里立一个目标，@助手 就能帮你拆解任务并弹出确认卡。");
        } else {
          try {
            const run = await startHarnessRun(token, {
              drawer_id: drawerId,
              goal_id: goalId,
              room_id: created?.room_id ?? null,
              prompt: body.content_text,
            });
            lastRunStatusRef.current = "";
            setActiveRunId(run.id);
          } catch (err) {
            setAssistantNotice(`消息已发到群聊，但唤起 AI 助手失败：${(err as Error).message || "请稍后重试"}`);
          }
        }
      }
      return created;
    },
    [token, drawerId, activeGoalId],
  );

  const handleOpenTaskGraph = useCallback(() => {
    if (onOpenTaskGraph) {
      onOpenTaskGraph();
      return;
    }
    window.location.href = `/spaces/${encodeURIComponent(drawerId)}/tasks`;
  }, [onOpenTaskGraph, drawerId]);

  const showSkeleton = !ready || (Boolean(token) && !drawerMetaLoaded);
  const needsLogin = ready && !token;

  const body = showSkeleton ? (
    <div className="space-y-4" aria-busy="true" aria-label="正在加载轻群聊">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-96 rounded-[18px]" />
    </div>
  ) : needsLogin ? (
    <div className="ui-card mx-auto mt-16 max-w-md space-y-4 p-6 text-center">
      <MessageSquare className="mx-auto h-6 w-6 text-[var(--ink-quaternary)]" strokeWidth={1.75} aria-hidden="true" />
      <p className="text-sm text-[var(--ink-primary)]">请先登录工作台，再进入协作空间轻群聊。</p>
      <a href="/" className={btnClass("primary", "sm")}>
        返回工作台登录
      </a>
    </div>
  ) : (
    <div className="space-y-3">
      {!embedded && (
        <PageHeader
          icon={MessageSquare}
          title="空间轻群聊"
          description="绑定当前协作空间，支持文字、文件引用、回复、快捷 @助手、确认卡与报告卡。"
        >
          <div className="flex flex-wrap items-center gap-2">
            <a href="/" className="ui-pill h-9 text-xs" aria-label="返回工作台">
              <ArrowLeft className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />
              工作台
            </a>
            <a
              href={`/spaces/${encodeURIComponent(drawerId)}/tasks`}
              className="ui-pill h-9 text-xs"
              aria-label="打开协作任务"
            >
              <ListTodo className="h-4 w-4 opacity-60" strokeWidth={1.75} aria-hidden="true" />
              协作任务
            </a>
          </div>
        </PageHeader>
      )}

      {assistantNotice && (
        <p role="status" className="rounded-xl border border-[var(--line)] bg-[var(--fill-subtle)] px-3.5 py-2 text-xs text-[var(--ink-secondary)]">
          {assistantNotice}
        </p>
      )}

      {activeRunId && (
        <div className="space-y-2">
          {stream.error && (
            <p className="rounded-lg border border-[var(--line)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--danger)]" role="alert">
              {stream.error}
            </p>
          )}
          <RunProgressCard state={stream.state} title="AI 执行进度" />
        </div>
      )}

      <SpaceChatPanel
        token={token || undefined}
        drawerId={drawerId}
        drawerName={drawerName}
        drawerType={drawerType}
        currentUserId={currentUserId}
        displayNameById={displayNameById}
        spaceAssets={spaceAssets}
        pollIntervalMs={8000}
        refreshNonce={refreshNonce}
        onSend={handlePanelSend}
        onOpenTaskGraph={handleOpenTaskGraph}
        className={embedded ? "min-h-[560px] lg:h-[calc(100vh-148px)]" : "min-h-[520px]"}
      />
    </div>
  );

  if (embedded) return body;

  return (
    <main className="min-h-screen bg-[var(--bg-canvas)]">
      <div className="mx-auto w-full max-w-[1200px] px-4 py-5 lg:px-8 lg:py-6">{body}</div>
    </main>
  );
}
