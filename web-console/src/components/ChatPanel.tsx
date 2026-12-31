"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { ArrowUp, BookOpen, Bot, FileText, Loader2, Mic, Plus, Settings2, Sparkles, Trash2 } from "lucide-react";
import { Badge, Button, Card, EmptyState, Skeleton, cn } from "@/components/ui";
import { ChatAssistantModelModal } from "@/components/ChatAssistantModelModal";
import { api } from "@/lib/api";
import type { ChatAssistant, ChatCitation, ChatMessage, ChatSession, Drawer } from "@/lib/types";

interface ChatPanelProps {
  token?: string;
  loading?: boolean;
  accessibleDrawers?: Drawer[];
  discoverableDrawers?: Drawer[];
  onOpenDrawer?: (drawerId: string) => void;
  onApplyDrawer?: (drawer: Drawer) => void;
  onOpenAssistants?: () => void;
  onOpenModelsAdmin?: () => void;
  onCreateDrawer?: () => void;
}

const QUICK_QUESTIONS = ["报销标准是什么？", "总结最近更新的制度", "查找关于项目立项的资料"];
const ALL_SCOPE = "__all__";

const BUILTIN_ASSISTANT: ChatAssistant = {
  id: "builtin",
  kind: "builtin",
  name: "快问",
  description: "内置默认助手：只读查询有权限的资料，零记忆、不借用个人密钥",
  mount_id: null,
  module_agent_id: null,
  model_label: null,
  model_source: "none",
  manageable: false,
};

type SpeechRec = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  start: () => void;
  stop: () => void;
  onresult: (event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: () => void;
  onend: () => void;
};

function speechCtor() {
  if (typeof window === "undefined") return null;
  const browser = window as unknown as {
    SpeechRecognition?: new () => SpeechRec;
    webkitSpeechRecognition?: new () => SpeechRec;
  };
  return browser.SpeechRecognition || browser.webkitSpeechRecognition || null;
}

const STATUS_HINTS: Record<string, { label: string; tone: "amber" | "slate" | "red" }> = {
  no_hits: { label: "未在当前授权资料中找到匹配内容，可切换为「全部有权限的文件柜」或换个关键词", tone: "slate" },
  denied_consent: { label: "缺少当前知识库读取授权，请先在「我的助手」确认权限", tone: "amber" },
  fallback_search: { label: "未调用云端模型（可能未配置默认模型或命中隐私保护），当前仅展示权限内原文摘录", tone: "amber" },
  timeout: { label: "模型响应超时，可稍后重试", tone: "red" },
  model_error: { label: "模型服务暂时不可用，请联系管理员或检查助手模型配置", tone: "red" },
  empty: { label: "模型未生成有效内容，请补充上下文后重试", tone: "slate" },
};

export function ChatPanel({
  token,
  loading: loadingProp = false,
  accessibleDrawers = [],
  discoverableDrawers = [],
  onOpenDrawer,
  onApplyDrawer,
  onOpenAssistants,
  onOpenModelsAdmin,
  onCreateDrawer,
}: ChatPanelProps) {
  const [selectedScopeId, setSelectedScopeId] = useState<string>(accessibleDrawers.length > 0 ? ALL_SCOPE : "");
  const [assistants, setAssistants] = useState<ChatAssistant[]>([BUILTIN_ASSISTANT]);
  const [selectedAssistantId, setSelectedAssistantId] = useState<string>("builtin");
  const [modelModalOpen, setModelModalOpen] = useState(false);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [composerNotice, setComposerNotice] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const messageListRef = useRef<HTMLDivElement | null>(null);
  const speechRef = useRef<SpeechRec | null>(null);
  const scopeVersionRef = useRef(0);
  const sessionLoadVersionRef = useRef(0);
  const messageLoadVersionRef = useRef(0);
  const skipNextLoadSessionRef = useRef<string | null>(null);

  const hasScope = Boolean(selectedScopeId);
  const selectedAssistant = assistants.find((item) => item.id === selectedAssistantId) || assistants[0] || BUILTIN_ASSISTANT;
  const matchesAssistant = useCallback(
    (session: ChatSession) =>
      (session.mount_id || null) === (selectedAssistant.mount_id || null) &&
      (session.module_agent_id || null) === (selectedAssistant.module_agent_id || null),
    [selectedAssistant.mount_id, selectedAssistant.module_agent_id],
  );
  const visibleSessions = sessions.filter(matchesAssistant);

  useEffect(() => () => speechRef.current?.stop(), []);

  const loadAssistants = useCallback(async () => {
    if (!token) return;
    try {
      const result = await api.listChatAssistants(token);
      const rows = Array.isArray(result?.assistants) ? result.assistants : [];
      if (rows.length > 0) setAssistants(rows);
    } catch {
      // 保持内置默认助手可用，不阻断对话
    }
  }, [token]);

  useEffect(() => {
    void loadAssistants();
  }, [loadAssistants]);

  useEffect(() => {
    if (!assistants.some((item) => item.id === selectedAssistantId)) {
      setSelectedAssistantId(assistants[0]?.id || "builtin");
    }
  }, [assistants, selectedAssistantId]);

  const resetConversationState = () => {
    scopeVersionRef.current += 1;
    sessionLoadVersionRef.current += 1;
    messageLoadVersionRef.current += 1;
    setActiveSessionId(null);
    setMessages([]);
    setPendingUserText(null);
    setSending(false);
    setLoadingMsgs(false);
    setError(null);
    setComposerNotice(null);
  };

  const changeScope = (nextScope: string) => {
    if (nextScope === selectedScopeId) return;
    scopeVersionRef.current += 1;
    sessionLoadVersionRef.current += 1;
    messageLoadVersionRef.current += 1;
    setSelectedScopeId(nextScope);
    setSessions([]);
    setActiveSessionId(null);
    setMessages([]);
    setPendingUserText(null);
    setSending(false);
    setLoadingMsgs(false);
    setError(null);
    setComposerNotice(null);
  };

  const changeAssistant = (nextId: string) => {
    if (nextId === selectedAssistantId) return;
    setSelectedAssistantId(nextId);
    resetConversationState();
  };

  useEffect(() => {
    if (selectedScopeId === ALL_SCOPE) {
      if (accessibleDrawers.length === 0) changeScope("");
      return;
    }
    if (selectedScopeId && accessibleDrawers.some((drawer) => drawer.id === selectedScopeId)) return;
    const nextId = accessibleDrawers.length > 0 ? ALL_SCOPE : "";
    if (nextId === selectedScopeId) return;
    changeScope(nextId);
  }, [accessibleDrawers, selectedScopeId]);

  const loadSessions = useCallback(async () => {
    const requestVersion = ++sessionLoadVersionRef.current;
    if (!token || !selectedScopeId) {
      setSessions([]);
      setActiveSessionId(null);
      setMessages([]);
      return;
    }
    try {
      const rows =
        selectedScopeId === ALL_SCOPE
          ? await api.listChatSessions(token)
          : await api.listChatSessions(token, selectedScopeId);
      if (requestVersion !== sessionLoadVersionRef.current) return;
      setSessions(rows);
      const filtered = rows.filter(matchesAssistant);
      setActiveSessionId((current) => (current && filtered.some((row) => row.id === current) ? current : filtered[0]?.id || null));
    } catch (err) {
      if (requestVersion === sessionLoadVersionRef.current) {
        setError(err instanceof Error ? err.message : "读取问答历史失败");
      }
    }
  }, [token, selectedScopeId, matchesAssistant]);

  useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  useEffect(() => {
    const requestVersion = ++messageLoadVersionRef.current;
    if (!token || !activeSessionId) {
      setMessages([]);
      setLoadingMsgs(false);
      return;
    }
    if (skipNextLoadSessionRef.current === activeSessionId) {
      skipNextLoadSessionRef.current = null;
      return;
    }
    setLoadingMsgs(true);
    api
      .listChatMessages(token, activeSessionId)
      .then((rows) => {
        if (requestVersion === messageLoadVersionRef.current) setMessages(rows);
      })
      .catch((err) => {
        if (requestVersion === messageLoadVersionRef.current) {
          setError(err instanceof Error ? err.message : "读取问答记录失败");
        }
      })
      .finally(() => {
        if (requestVersion === messageLoadVersionRef.current) setLoadingMsgs(false);
      });
  }, [token, activeSessionId]);

  useEffect(() => {
    const element = messageListRef.current;
    if (element) element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
  }, [messages.length, pendingUserText]);

  const sessionOptions = (scopeAllFlag: boolean, scopeId: string) => ({
    allAccessible: scopeAllFlag,
    mountId: selectedAssistant.mount_id,
    moduleAgentId: selectedAssistant.module_agent_id,
  });

  const handleNewSession = async () => {
    if (!token || !selectedScopeId) return;
    const scopeVersion = scopeVersionRef.current;
    const scopeId = selectedScopeId;
    const isAll = scopeId === ALL_SCOPE;
    setError(null);
    try {
      const created = isAll
        ? await api.createChatSession(token, [], "新问题", sessionOptions(true, scopeId))
        : await api.createChatSession(token, [scopeId], "新问题", sessionOptions(false, scopeId));
      if (scopeVersion !== scopeVersionRef.current) return;
      setSessions((current) => [created, ...current]);
      setActiveSessionId(created.id);
      setMessages([]);
    } catch (err) {
      if (scopeVersion === scopeVersionRef.current) {
        setError(err instanceof Error ? err.message : "创建新问题失败");
      }
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (!token) return;
    const scopeVersion = scopeVersionRef.current;
    try {
      await api.deleteChatSession(token, sessionId);
      if (scopeVersion !== scopeVersionRef.current) return;
      const next = sessions.filter((session) => session.id !== sessionId);
      setSessions(next);
      if (activeSessionId === sessionId) {
        const nextVisible = next.filter(matchesAssistant);
        setActiveSessionId(nextVisible[0]?.id || null);
        if (nextVisible.length === 0) setMessages([]);
      }
    } catch (err) {
      if (scopeVersion === scopeVersionRef.current) {
        setError(err instanceof Error ? err.message : "删除问答记录失败");
      }
    }
  };

  const handleSelectSession = (sessionId: string) => {
    setActiveSessionId(sessionId || null);
    if (!sessionId) {
      setMessages([]);
      return;
    }
    const target = sessions.find((session) => session.id === sessionId);
    if (!target) return;
    const matched = assistants.find(
      (item) =>
        (item.mount_id || null) === (target.mount_id || null) &&
        (item.module_agent_id || null) === (target.module_agent_id || null),
    );
    if (matched && matched.id !== selectedAssistantId) setSelectedAssistantId(matched.id);
  };

  const handleSend = async (rawText?: string) => {
    const content = (rawText ?? draft).trim();
    if (!token || !selectedScopeId || sending || !content) return;
    const scopeId = selectedScopeId;
    const isAll = scopeId === ALL_SCOPE;
    const assistant = selectedAssistant;
    const scopeVersion = scopeVersionRef.current;
    setError(null);
    setComposerNotice(null);
    if (listening) {
      speechRef.current?.stop();
      setListening(false);
    }
    setSending(true);
    setDraft("");
    setPendingUserText(content);

    let createdSessionId: string | null = null;
    try {
      let sessionId = activeSessionId;
      if (!sessionId) {
        const created = isAll
          ? await api.createChatSession(token, [], content.slice(0, 28), {
              allAccessible: true,
              mountId: assistant.mount_id,
              moduleAgentId: assistant.module_agent_id,
            })
          : await api.createChatSession(token, [scopeId], content.slice(0, 28), {
              mountId: assistant.mount_id,
              moduleAgentId: assistant.module_agent_id,
            });
        if (scopeVersion !== scopeVersionRef.current) return;
        setSessions((current) => [created, ...current]);
        sessionId = created.id;
        createdSessionId = created.id;
      }
      const result = await api.sendChatMessage(token, sessionId, content);
      if (scopeVersion !== scopeVersionRef.current) return;
      if (createdSessionId) {
        skipNextLoadSessionRef.current = createdSessionId;
        setActiveSessionId(createdSessionId);
      }
      setMessages((current) => [...current, result.user_message, result.assistant_message]);
      setSessions((current) =>
        current.map((session) =>
          session.id === sessionId
            ? { ...session, title: result.session_title, updated_at: result.assistant_message.created_at }
            : session,
        ),
      );
    } catch (err) {
      if (scopeVersion === scopeVersionRef.current) {
        setDraft(content);
        setError(err instanceof Error ? err.message : "查询失败，请稍后重试");
      }
    } finally {
      if (scopeVersion === scopeVersionRef.current) {
        setPendingUserText(null);
        setSending(false);
      }
    }
  };

  const toggleVoice = () => {
    if (listening) {
      speechRef.current?.stop();
      setListening(false);
      return;
    }
    const Constructor = speechCtor();
    if (!Constructor) {
      setComposerNotice("当前浏览器不支持语音输入，请使用最新版 Chrome 或 Edge");
      return;
    }
    const recognition = new Constructor();
    const base = draft;
    recognition.lang = "zh-CN";
    recognition.interimResults = true;
    recognition.continuous = true;
    recognition.onresult = (event) => {
      let transcript = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        transcript += event.results[index][0].transcript;
      }
      setDraft((current) => (current === base ? (base ? base + " " : "") + transcript : current + transcript));
    };
    recognition.onerror = () => {
      setListening(false);
      setComposerNotice("语音识别暂不可用，请检查麦克风权限后再试");
    };
    recognition.onend = () => setListening(false);
    speechRef.current = recognition;
    recognition.start();
    setListening(true);
    setComposerNotice(null);
  };

  const renderCitations = (citations: ChatCitation[]) => {
    if (!citations?.length) return null;
    return (
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {citations.map((citation, index) => (
          <button
            key={citation.hit_type + "-" + (citation.wiki_page_id || citation.asset_id || index)}
            type="button"
            onClick={() => citation.drawer_id && onOpenDrawer?.(citation.drawer_id)}
            title={citation.excerpt || citation.title}
            className={cn(
              "inline-flex items-center gap-1 rounded-lg border border-blue-200 bg-blue-50 px-2 py-1 text-[11px] font-medium text-blue-700 transition",
              onOpenDrawer && citation.drawer_id ? "cursor-pointer hover:bg-blue-100" : "cursor-default",
            )}
          >
            {citation.hit_type === "wiki" ? <BookOpen className="h-3 w-3" /> : <FileText className="h-3 w-3" />}
            <span className="max-w-[180px] truncate">{citation.title}</span>
            {citation.drawer_name && <span className="text-blue-500">· {citation.drawer_name}</span>}
          </button>
        ))}
      </div>
    );
  };

  if (loadingProp) {
    return (
      <Card className="flex min-h-[620px] flex-col p-4 sm:p-5">
        <Skeleton className="h-9 w-48" />
        <div className="mt-5 flex-1 space-y-4">
          <Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" />
          <Skeleton className="h-24 w-4/5 rounded-2xl" />
        </div>
        <Skeleton className="mt-4 h-20 w-full rounded-[26px]" />
      </Card>
    );
  }

  return (
    <Card className="flex min-h-[620px] flex-col overflow-hidden p-0 lg:h-[calc(100vh-2rem)]">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-4 py-3 sm:px-5">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-blue-50 text-blue-600">
            <BookOpen className="h-4 w-4" />
          </span>
          <div className="min-w-0">
            <div className="flex items-center gap-1.5">
              <h2 className="truncate text-sm font-semibold text-slate-900">{selectedAssistant.name}</h2>
              {selectedAssistant.kind === "builtin" ? (
                <Badge tone="blue">默认</Badge>
              ) : selectedAssistant.kind === "mount" ? (
                <Badge tone="indigo">我的助手</Badge>
              ) : (
                <Badge tone="green">业务 Agent</Badge>
              )}
            </div>
            <p className="truncate text-[11px] text-slate-500" title={selectedAssistant.description}>
              {selectedAssistant.kind === "builtin"
                ? "系统内置只读 · 仅查询你可访问的知识库并附出处，不记私人记忆、不代操作"
                : selectedAssistant.kind === "biz"
                  ? "业务模块专用助手 · 仅限当前模块已授权业务数据与资料，只读排查不越权改数"
                  : "已挂载助手（配置见「我的助手」）· 仅在已确认授权与所选范围内回答并附出处"}
            </p>
          </div>
        </div>
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <select
            id="chat-assistant-select"
            aria-label="选择对话助手"
            value={selectedAssistantId}
            onChange={(event) => changeAssistant(event.target.value)}
            className="max-w-[190px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none focus:border-blue-400"
          >
            {assistants.map((assistant) => (
              <option key={assistant.id} value={assistant.id}>
                {assistant.kind === "builtin"
                  ? `${assistant.name}（内置默认）`
                  : assistant.kind === "biz"
                    ? `${assistant.name} · 业务 Agent`
                    : `${assistant.name} · 我的助手`}
              </option>
            ))}
          </select>
          <span className="hidden text-[11px] text-slate-400 sm:inline" title={selectedAssistant.model_label || "未配置默认模型"}>
            · {selectedAssistant.model_label ? `由 ${selectedAssistant.model_label} 驱动` : "未配置默认模型"}
          </span>
          {selectedAssistant.manageable && token && (
            <button
              type="button"
              aria-label="调整当前助手模型"
              title={`调整「${selectedAssistant.name}」的模型`}
              onClick={() => setModelModalOpen(true)}
              className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-500 transition hover:bg-blue-50 hover:text-blue-600"
            >
              <Settings2 className="h-3.5 w-3.5" />
            </button>
          )}
          {accessibleDrawers.length > 0 && (
            <select
              id="ask-knowledge-scope"
              aria-label="选择知识库"
              value={selectedScopeId}
              onChange={(event) => changeScope(event.target.value || "")}
              className="max-w-[190px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none focus:border-blue-400"
            >
              <option value={ALL_SCOPE}>全部有权限的文件柜（自动纳入前 20 个）</option>
              {accessibleDrawers.map((drawer) => (
                <option key={drawer.id} value={drawer.id}>
                  {drawer.name}
                </option>
              ))}
            </select>
          )}
          {selectedScopeId && (
            <>
              <select
                aria-label="选择最近问答"
                value={activeSessionId || ""}
                onChange={(event) => handleSelectSession(event.target.value || "")}
                className="max-w-[180px] rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 outline-none focus:border-blue-400"
              >
                <option value="">新问题</option>
                {visibleSessions.map((session) => (
                  <option key={session.id} value={session.id}>
                    {session.title}
                  </option>
                ))}
              </select>
              <Button variant="soft" size="sm" onClick={() => void handleNewSession()} disabled={sending}>
                <Plus className="h-3.5 w-3.5" />
                新问题
              </Button>
              {activeSessionId && (
                <button
                  type="button"
                  aria-label="删除当前问答"
                  title="删除当前问答"
                  onClick={() => void handleDeleteSession(activeSessionId)}
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-rose-50 hover:text-rose-600"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              )}
            </>
          )}
        </div>
      </header>

      {error && (
        <div role="alert" className="mx-4 mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 sm:mx-5">
          {error}
        </div>
      )}

      <div ref={messageListRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
        {!selectedScopeId ? (
          <EmptyState icon={BookOpen}>
            <p className="font-semibold text-slate-700">还没有可用的知识范围</p>
            <p className="text-sm text-slate-500">当前账号没有可访问的知识库。获得抽屉访问权限后，就可以在这里提问。</p>
            {(discoverableDrawers.length > 0 || onCreateDrawer) && (
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                {discoverableDrawers.slice(0, 4).map((drawer) =>
                  onApplyDrawer ? (
                    <Button key={drawer.id} size="sm" variant="primary-soft" onClick={() => onApplyDrawer(drawer)}>
                      申请加入「{drawer.name}」
                    </Button>
                  ) : null,
                )}
                {onCreateDrawer && (
                  <Button size="sm" variant="outline" onClick={onCreateDrawer}>
                    新建协同抽屉
                  </Button>
                )}
              </div>
            )}
          </EmptyState>
        ) : loadingMsgs ? (
          <div className="mx-auto max-w-2xl space-y-2 py-4">
            <Skeleton className="h-10 w-2/3" />
            <Skeleton className="h-14 w-3/4" />
          </div>
        ) : messages.length === 0 && !pendingUserText ? (
          <div className="mx-auto flex min-h-[300px] w-full max-w-2xl flex-col justify-center py-4">
            <div className="flex items-start gap-3">
              <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-500/20">
                <Sparkles className="h-5 w-5" />
              </span>
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-widest text-blue-600">Ask AI</p>
                <h3 className="mt-1 text-xl font-bold tracking-tight text-slate-900">你想从知识库了解什么？</h3>
              </div>
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2 text-sm leading-6 text-slate-500">
              <span>快问只做权限范围内的检索和总结。需要定时提醒、安装技能、修改文档或连接飞书时：</span>
              {onOpenAssistants ? (
                <Button size="xs" variant="outline" onClick={onOpenAssistants}>
                  打开我的助手
                </Button>
              ) : (
                <span>请前往我的助手。</span>
              )}
            </div>
            <div className="mt-5 flex flex-wrap gap-2">
              {QUICK_QUESTIONS.map((question) => (
                <button
                  key={question}
                  type="button"
                  disabled={sending || !token}
                  onClick={() => void handleSend(question)}
                  className="rounded-full border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 disabled:opacity-50"
                >
                  {question}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-3xl space-y-4">
            {messages.map((message) => (
              <div
                key={message.id}
                className={cn("flex items-start", message.role === "user" ? "justify-end" : "justify-start")}
              >
                {message.role === "assistant" && (
                  <span className="mr-2 mt-0.5 hidden h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600 sm:flex">
                    <Bot className="h-4 w-4" />
                  </span>
                )}
                <div
                  className={cn(
                    "max-w-[85%] rounded-[20px] px-4 py-2.5 text-sm leading-6",
                    message.role === "user"
                      ? "rounded-br-md bg-[#E7F1E8] text-slate-900"
                      : "rounded-bl-md bg-slate-100/90 text-slate-800",
                  )}
                >
                  <p className="whitespace-pre-wrap break-words">{message.content}</p>
                  {message.role === "assistant" && message.status && STATUS_HINTS[message.status] && (
                    <p
                      className={cn(
                        "mt-2 rounded-lg px-2.5 py-1.5 text-[11px]",
                        STATUS_HINTS[message.status].tone === "red"
                          ? "bg-rose-50 text-rose-700"
                          : STATUS_HINTS[message.status].tone === "amber"
                            ? "bg-amber-50 text-amber-800"
                            : "bg-slate-200/70 text-slate-600",
                      )}
                    >
                      {STATUS_HINTS[message.status].label}
                    </p>
                  )}
                  {message.role === "assistant" &&
                    (message.status === "denied_consent" || message.content.includes("「我的助手」")) &&
                    onOpenAssistants && (
                      <Button size="xs" variant="primary-soft" className="mt-2" onClick={onOpenAssistants}>
                        去我的助手确认权限
                      </Button>
                    )}
                  {message.role === "assistant" &&
                    message.status === "fallback_search" &&
                    !selectedAssistant.model_label &&
                    onOpenModelsAdmin && (
                      <Button size="xs" variant="outline" className="mt-2" onClick={onOpenModelsAdmin}>
                        去配置公司模型池
                      </Button>
                    )}
                  {message.role === "assistant" && renderCitations(message.citations)}
                </div>
              </div>
            ))}
            {pendingUserText && (
              <>
                <div className="flex justify-end">
                  <div className="max-w-[85%] rounded-2xl rounded-br-md bg-blue-600 px-3.5 py-2.5 text-sm text-white opacity-90">
                    <p className="whitespace-pre-wrap break-words">{pendingUserText}</p>
                  </div>
                </div>
                <div className="flex justify-start">
                  <div className="inline-flex items-center gap-2 rounded-2xl rounded-bl-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />
                    正在检索授权资料并生成回复…
                  </div>
                </div>
              </>
            )}
          </div>
        )}
      </div>

      <form
        onSubmit={(event) => {
          event.preventDefault();
          void handleSend();
        }}
        className="border-t border-slate-100 bg-white px-4 pb-4 pt-3 sm:px-5"
      >
        {composerNotice && (
          <p className="mb-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
            {composerNotice}
          </p>
        )}
        <div
          className={cn(
            "rounded-[24px] border bg-white p-2.5 transition-[border-color,box-shadow] duration-200",
            listening
              ? "border-blue-400 shadow-[0_0_0_3px_rgba(37,99,235,0.1)]"
              : "border-slate-200/80 shadow-[0_6px_24px_-16px_rgba(15,23,42,0.18)] focus-within:border-blue-500 focus-within:shadow-[0_0_0_3px_rgba(37,99,235,0.08)]",
          )}
        >
          <textarea
            rows={2}
            value={draft}
            disabled={!hasScope || !token || sending}
            onChange={(event) => {
              setDraft(event.target.value);
              if (composerNotice) setComposerNotice(null);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                void handleSend();
              }
            }}
            placeholder={hasScope ? "输入问题，Enter 发送，Shift + Enter 换行" : "暂无可访问的知识库"}
            className="min-h-[56px] w-full resize-none border-0 bg-transparent px-2 py-1 text-sm leading-6 text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:cursor-not-allowed"
          />
          <div className="mt-2 flex items-center justify-between gap-2">
            <p className="text-[10px] text-slate-400">仅查询已授权知识库，回答会显示可访问的资料出处</p>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={toggleVoice}
                disabled={!hasScope || !token || sending}
                aria-label={listening ? "停止语音输入" : "开始语音输入"}
                title={listening ? "停止语音输入" : "语音输入"}
                className={cn(
                  "inline-flex h-8 w-8 items-center justify-center rounded-full border transition disabled:cursor-not-allowed disabled:opacity-45",
                  listening
                    ? "border-rose-300 bg-rose-50 text-rose-600"
                    : "border-slate-200 bg-white text-slate-500 hover:border-blue-400 hover:bg-blue-50 hover:text-blue-600",
                )}
              >
                {listening ? <span className="h-2.5 w-2.5 rounded-[3px] bg-rose-500" /> : <Mic className="h-4 w-4" />}
              </button>
              <button
                type="submit"
                aria-label="发送问题"
                disabled={!hasScope || !token || sending || !draft.trim()}
                className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-blue-600 text-white shadow-sm transition hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400"
              >
                {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}
              </button>
            </div>
          </div>
        </div>
      </form>

      {modelModalOpen && selectedAssistant.manageable && token && (
        <ChatAssistantModelModal
          token={token}
          assistant={selectedAssistant}
          onClose={() => setModelModalOpen(false)}
          onSaved={() => void loadAssistants()}
          onOpenModelsAdmin={onOpenModelsAdmin}
        />
      )}
    </Card>
  );
}
