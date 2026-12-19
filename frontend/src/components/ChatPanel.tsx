"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { BookOpen, Bot, FileText, Loader2, MessageSquare, Plus, Send, Sparkles, Trash2, Users } from "lucide-react";
import { Badge, Button, Card, EmptyState, Skeleton, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentHubItem, ChatCitation, ChatMessage, ChatSession } from "@/lib/types";
import { rolePreset } from "@/components/agentHubLogic";

interface ChatPanelProps {
  token?: string;
  agents?: AgentHubItem[];
  loading?: boolean;
  onGoAssistants?: () => void;
  onOpenDrawer?: (drawerId: string) => void;
}

const QUICK_PROMPTS = [
  "帮我总结最近更新的资料",
  "在知识库中查一下报销标准",
  "有哪些待我确认的权限或事项？",
];

function formatModelLabel(agent: AgentHubItem): string {
  return agent.model?.display_name || agent.model?.model_name || agent.model?.model_id || agent.model_id || "跟随租户默认模型";
}

export function ChatPanel({ token, agents: agentsProp, loading: loadingProp = false, onGoAssistants, onOpenDrawer }: ChatPanelProps) {
  const [agents, setAgents] = useState<AgentHubItem[]>(agentsProp || []);
  const [loading, setLoading] = useState(loadingProp);
  const [selectedId, setSelectedId] = useState<string | null>(agentsProp?.[0]?.mount_id || null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastModelLabel, setLastModelLabel] = useState<string | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (agentsProp) {
      setAgents(agentsProp);
      setSelectedId((cur) => (agentsProp.some((a) => a.mount_id === cur) ? cur : agentsProp[0]?.mount_id || null));
      setLoading(loadingProp);
      return;
    }
    if (!token) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .listAgentHub(token)
      .then((rows) => {
        if (cancelled) return;
        const active = rows.filter((r) => r.status === "active");
        const list = active.length > 0 ? active : rows;
        setAgents(list);
        setSelectedId((cur) => (list.some((a) => a.mount_id === cur) ? cur : list[0]?.mount_id || null));
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "读取助手列表失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, agentsProp, loadingProp]);

  const selectedAgent = useMemo(
    () => agents.find((a) => a.mount_id === selectedId) || null,
    [agents, selectedId],
  );

  const loadSessions = useCallback(async () => {
    if (!token || !selectedId) {
      setSessions([]);
      setActiveSessionId(null);
      setMessages([]);
      return;
    }
    try {
      const rows = await api.listChatSessions(token, selectedId);
      setSessions(rows);
      setActiveSessionId((cur) => (cur && rows.some((r) => r.id === cur) ? cur : rows[0]?.id || null));
    } catch (err) {
      setError(err instanceof Error ? err.message : "读取对话历史失败");
    }
  }, [token, selectedId]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    if (!token || !activeSessionId) {
      setMessages([]);
      return;
    }
    let cancelled = false;
    setLoadingMsgs(true);
    api
      .listChatMessages(token, activeSessionId)
      .then((rows) => {
        if (!cancelled) setMessages(rows);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "读取消息记录失败");
      })
      .finally(() => {
        if (!cancelled) setLoadingMsgs(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, activeSessionId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, pendingUserText]);

  const handleNewSession = async () => {
    if (!token || !selectedId) return;
    setError(null);
    try {
      const created = await api.createChatSession(token, selectedId, "新对话");
      setSessions((prev) => [created, ...prev]);
      setActiveSessionId(created.id);
      setMessages([]);
      setLastModelLabel(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建对话失败");
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (!token) return;
    try {
      await api.deleteChatSession(token, sessionId);
      setSessions((prev) => {
        const next = prev.filter((s) => s.id !== sessionId);
        if (activeSessionId === sessionId) setActiveSessionId(next[0]?.id || null);
        return next;
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除对话失败");
    }
  };

  const handleSend = async (rawText?: string) => {
    const content = (rawText ?? draft).trim();
    if (!token || !selectedId || !content || sending) return;
    setError(null);
    setSending(true);
    setDraft("");
    setPendingUserText(content);
    try {
      let sid = activeSessionId;
      if (!sid) {
        const created = await api.createChatSession(token, selectedId, content.slice(0, 28));
        setSessions((prev) => [created, ...prev]);
        setActiveSessionId(created.id);
        sid = created.id;
      }
      const res = await api.sendChatMessage(token, sid, content);
      setMessages((prev) => [...prev, res.user_message, res.assistant_message]);
      setSessions((prev) =>
        prev.map((s) => (s.id === sid ? { ...s, title: res.session_title, updated_at: res.assistant_message.created_at } : s)),
      );
      setLastModelLabel(res.model_label);
    } catch (err) {
      setDraft(content);
      setError(err instanceof Error ? err.message : "发送消息失败，请稍后重试");
    } finally {
      setPendingUserText(null);
      setSending(false);
    }
  };

  const renderCitations = (citations: ChatCitation[]) => {
    if (!citations || citations.length === 0) return null;
    return (
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {citations.map((c, idx) => (
          <button
            key={`${c.hit_type}-${c.wiki_page_id || c.asset_id || idx}`}
            type="button"
            onClick={() => c.drawer_id && onOpenDrawer?.(c.drawer_id)}
            title={c.excerpt || c.title}
            className={cn(
              "inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2 py-1 text-[11px] font-medium text-blue-700 transition",
              onOpenDrawer && c.drawer_id ? "hover:bg-blue-100 cursor-pointer" : "cursor-default",
            )}
          >
            {c.hit_type === "wiki" ? <BookOpen className="h-3 w-3" /> : <FileText className="h-3 w-3" />}
            <span className="max-w-[180px] truncate">{c.title}</span>
            {c.drawer_name && <span className="text-blue-500">· {c.drawer_name}</span>}
          </button>
        ))}
      </div>
    );
  };

  if (loading) {
    return (
      <Card className="p-5">
        <div className="space-y-3">
          <Skeleton className="h-6 w-40" />
          <Skeleton className="h-24 w-full" />
        </div>
      </Card>
    );
  }

  return (
    <div className="grid gap-4 lg:grid-cols-[260px_1fr]">
      <Card className="flex flex-col gap-3 p-4">
        <div className="flex items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
            <Bot className="h-4 w-4 text-blue-600" />
            选择助手
          </h3>
          {onGoAssistants && (
            <Button variant="ghost" size="sm" onClick={onGoAssistants}>
              管理
            </Button>
          )}
        </div>

        {agents.length === 0 ? (
          <EmptyState icon={Bot}>
            <p className="font-semibold text-slate-700">还没有可用助手</p>
            <p className="text-sm text-slate-500">先在「我的助手」通过 3 步向导创建一个助手并确认授权，即可在这里直接对话。</p>
            {onGoAssistants && (
              <Button className="mt-2" size="sm" onClick={onGoAssistants}>去创建助手</Button>
            )}
          </EmptyState>
        ) : (
          <div className="space-y-1.5">
            {agents.map((agent) => {
              const preset = rolePreset(agent.persona?.role_preset || "default");
              const active = agent.mount_id === selectedId;
              return (
                <button
                  key={agent.mount_id}
                  type="button"
                  onClick={() => setSelectedId(agent.mount_id)}
                  className={cn(
                    "w-full rounded-xl border p-2.5 text-left transition",
                    active ? "border-blue-300 bg-blue-50/70" : "border-slate-200 bg-white hover:bg-slate-50",
                  )}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-semibold text-slate-900">{agent.name}</span>
                    <Badge tone={agent.status === "active" ? "green" : "gray"}>{agent.status === "active" ? "可用" : "停用"}</Badge>
                  </div>
                  <p className="mt-0.5 truncate text-[11px] text-slate-500">
                    {preset?.label || "自定义"} · {formatModelLabel(agent)}
                  </p>
                </button>
              );
            })}
          </div>
        )}

        {selectedAgent && (
          <div className="border-t border-slate-100 pt-3">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-xs font-semibold text-slate-500">历史对话</span>
              <Button variant="ghost" size="sm" onClick={() => void handleNewSession()}>
                <Plus className="h-3.5 w-3.5" /> 新建
              </Button>
            </div>
            <div className="max-h-56 space-y-1 overflow-y-auto">
              {sessions.length === 0 ? (
                <p className="px-2 py-2 text-xs text-slate-400">发送第一条消息即可自动创建对话。</p>
              ) : (
                sessions.map((s) => (
                  <div
                    key={s.id}
                    className={cn(
                      "group flex items-center justify-between gap-1 rounded-lg px-2 py-1.5 text-xs transition",
                      s.id === activeSessionId ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-600 hover:bg-slate-50",
                    )}
                  >
                    <button type="button" className="flex-1 truncate text-left" onClick={() => setActiveSessionId(s.id)}>
                      {s.title}
                    </button>
                    <button
                      type="button"
                      aria-label="删除对话"
                      onClick={() => void handleDeleteSession(s.id)}
                      className="rounded p-0.5 text-slate-400 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        <div className="mt-auto rounded-xl border border-dashed border-slate-200 bg-slate-50 p-3">
          <div className="flex items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 text-xs font-semibold text-slate-600">
              <Users className="h-3.5 w-3.5" /> Agent 群聊
            </span>
            <Badge tone="gray">二期预留</Badge>
          </div>
          <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
            多角色同房间协作将在二期开放；当前支持一对一受权限管控的站内单聊。
          </p>
        </div>
      </Card>

      <Card className="flex min-h-[540px] flex-col p-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-bold text-slate-900">
              <MessageSquare className="h-4 w-4 text-blue-600" />
              {selectedAgent ? `已选择【${selectedAgent.name}】` : "站内对话"}
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              仅使用你本人权能与 Web 显式勾选授权的交集；所有问答与引用均写入不可篡改审计账本。
            </p>
          </div>
          {(lastModelLabel || selectedAgent) && (
            <Badge tone="blue">{lastModelLabel || (selectedAgent ? formatModelLabel(selectedAgent) : "")}</Badge>
          )}
        </div>

        {error && (
          <div role="alert" className="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
            {error}
          </div>
        )}

        <div className="my-3 flex-1 space-y-3 overflow-y-auto pr-1">
          {loadingMsgs ? (
            <div className="space-y-2 py-4">
              <Skeleton className="h-10 w-2/3" />
              <Skeleton className="h-14 w-3/4" />
            </div>
          ) : messages.length === 0 && !pendingUserText ? (
            <div className="flex h-full flex-col items-center justify-center py-8 text-center">
              <Sparkles className="h-8 w-8 text-blue-400" />
              <p className="mt-2 text-sm font-semibold text-slate-800">
                {selectedAgent ? `向「${selectedAgent.name}」提问` : "请先选择或创建一个助手"}
              </p>
              <p className="mt-1 max-w-md text-xs text-slate-500">
                回答自动附上抽屉文件与 LLM Wiki 引用卡片，点击即可溯源查看。
              </p>
              {selectedAgent && (
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  {QUICK_PROMPTS.map((q) => (
                    <button
                      key={q}
                      type="button"
                      disabled={sending || !token}
                      onClick={() => void handleSend(q)}
                      className="rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 transition hover:border-blue-300 hover:text-blue-700 disabled:opacity-50"
                    >
                      {q}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ) : (
            <>
              {messages.map((m) => (
                <div key={m.id} className={cn("flex", m.role === "user" ? "justify-end" : "justify-start")}>
                  <div
                    className={cn(
                      "max-w-[82%] rounded-2xl px-3.5 py-2.5 text-sm leading-relaxed",
                      m.role === "user" ? "bg-blue-600 text-white" : "border border-slate-200 bg-slate-50 text-slate-800",
                    )}
                  >
                    <p className="whitespace-pre-wrap break-words">{m.content}</p>
                    {m.role === "assistant" && renderCitations(m.citations)}
                  </div>
                </div>
              ))}
              {pendingUserText && (
                <>
                  <div className="flex justify-end">
                    <div className="max-w-[82%] rounded-2xl bg-blue-600 px-3.5 py-2.5 text-sm text-white opacity-90">
                      <p className="whitespace-pre-wrap break-words">{pendingUserText}</p>
                    </div>
                  </div>
                  <div className="flex justify-start">
                    <div className="inline-flex items-center gap-2 rounded-2xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-500">
                      <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />
                      正在检索授权资料并生成回复…
                    </div>
                  </div>
                </>
              )}
              <div ref={bottomRef} />
            </>
          )}
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void handleSend();
          }}
          className="flex items-end gap-2 border-t border-slate-100 pt-3"
        >
          <textarea
            rows={2}
            value={draft}
            disabled={!selectedAgent || !token || sending}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void handleSend();
              }
            }}
            placeholder={selectedAgent ? `向「${selectedAgent.name}」提问（Enter 发送，Shift+Enter 换行）` : "请先在左侧选择助手"}
            className="flex-1 resize-none rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-blue-400 focus:outline-none disabled:bg-slate-50"
          />
          <Button type="submit" disabled={!selectedAgent || !token || sending || !draft.trim()}>
            {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            发送
          </Button>
        </form>
      </Card>
    </div>
  );
}
