"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowLeft, ListTodo, MessageSquare } from "lucide-react";
import { PageHeader, Skeleton, btnClass } from "@/components/ui";
import { UnifiedComposer } from "@/components/composer/UnifiedComposer";
import type { ComposerSendPayload } from "@/components/composer/composerLogic";
import { RunProgressCard } from "@/components/run-progress/RunProgressCard";
import { useRunEventStream } from "@/components/run-progress/useRunEventStream";
import { SpaceChatPanel } from "@/components/space-chat/SpaceChatPanel";
import { api } from "@/lib/api";
import { sendChatMessage } from "@/lib/space-chat-api";

const DEFAULT_MODEL_OPTIONS = [{ id: "kernel_default", label: "系统默认模型", hint: "按模型管理台配置" }];

/**
 * 协作空间轻群聊页（路由 /spaces/[drawerId]/chat）：
 * 组合 SpaceChatPanel + UnifiedComposer + RunProgressCard，全部走 /api/v1/* 与 /api/harness/* 代理。
 */
export function SpaceChatWorkspace({
  drawerId,
  initialRunId = null,
}: {
  drawerId: string;
  initialRunId?: string | null;
}) {
  const [ready, setReady] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [drawerName, setDrawerName] = useState("协作空间");
  const [drawerType, setDrawerType] = useState<string>("collab");
  const [displayNameById, setDisplayNameById] = useState<Record<string, string>>({});
  const [spaceAssets, setSpaceAssets] = useState<Array<{ id: string; title: string }>>([]);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [activeRunId, setActiveRunId] = useState<string | null>(initialRunId);
  const [chatRefreshKey, setChatRefreshKey] = useState(0);

  useEffect(() => {
    let saved: string | null = null;
    try {
      saved = window.localStorage.getItem("dh_jwt");
    } catch {
      /* storage blocked */
    }
    setToken(saved);
    setReady(true);
  }, []);

  useEffect(() => {
    if (!ready || !token) return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await api.listDrawers(token);
        const found = [...res.accessible, ...res.discoverable].find((d) => d.id === drawerId);
        if (!cancelled && found) {
          setDrawerName(found.name);
          setDrawerType(found.drawer_type);
        }
      } catch {
        /* 权限错误交由 SpaceChatPanel 实时展示 403 态 */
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
    })();
    return () => {
      cancelled = true;
    };
  }, [ready, token, drawerId]);

  const stream = useRunEventStream({
    runId: activeRunId,
    token: token || undefined,
    enabled: Boolean(activeRunId && token),
  });

  const handleComposerSend = useCallback(
    async (payload: ComposerSendPayload) => {
      if (!token) return;
      const text = payload.content_text.trim();
      if (!text) return;
      setSending(true);
      try {
        const mentionsAssistant = /@助手|@AI/i.test(text);
        await sendChatMessage(token, drawerId, {
          msg_type: mentionsAssistant ? "ai_command" : "text",
          content_text: text,
          mentions_assistant: mentionsAssistant,
        });
        setDraft("");
        setChatRefreshKey((value) => value + 1);
      } finally {
        setSending(false);
      }
    },
    [token, drawerId],
  );

  const spaces = useMemo(() => [{ id: drawerId, name: drawerName }], [drawerId, drawerName]);
  const runActive = stream.state.status === "running" || stream.state.status === "waiting";
  const showSkeleton = !ready;
  const needsLogin = ready && !token;

  return (
    <main className="min-h-screen bg-[var(--bg-canvas)]">
      <div className="mx-auto w-full max-w-[1200px] space-y-4 px-4 py-5 lg:px-8 lg:py-6">
        {showSkeleton ? (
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
          <>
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

            {activeRunId && (
              <div className="space-y-2">
                {stream.error && (
                  <p className="rounded-lg border border-[var(--line)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--danger)]" role="alert">
                    {stream.error}
                  </p>
                )}
                <RunProgressCard state={stream.state} title="AI 执行进度" />
              </div>
            )}

            <SpaceChatPanel
              key={chatRefreshKey}
              token={token || undefined}
              drawerId={drawerId}
              drawerName={drawerName}
              drawerType={drawerType}
              displayNameById={displayNameById}
              spaceAssets={spaceAssets}
              onOpenTaskGraph={() => {
                window.location.href = `/spaces/${encodeURIComponent(drawerId)}/tasks`;
              }}
              composerSlot={
                <UnifiedComposer
                  spaces={spaces}
                  spaceId={drawerId}
                  models={DEFAULT_MODEL_OPTIONS}
                  modelId="kernel_default"
                  value={draft}
                  onChange={setDraft}
                  running={runActive}
                  sending={sending}
                  runId={activeRunId}
                  token={token || undefined}
                  onSend={handleComposerSend}
                />
              }
            />
          </>
        )}
      </div>
    </main>
  );
}
