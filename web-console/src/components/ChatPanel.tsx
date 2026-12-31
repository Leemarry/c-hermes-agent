"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUp, BookOpen, ChevronDown, FileText, FolderOpen, Link2, Loader2, MessagesSquare, Mic, Settings2, Square } from "lucide-react";
import { AiMark, Button, Card, EmptyState, MenuSelect, SessionItem, Skeleton, cn, useToast } from "@/components/ui";
import { ChatAssistantModelModal } from "@/components/ChatAssistantModelModal";
import { api } from "@/lib/api";
import type { ChatAssistant, ChatCitation, ChatMessage, ChatSession, Drawer } from "@/lib/types";
interface ChatPanelProps {
  token?: string; loading?: boolean; accessibleDrawers?: Drawer[]; discoverableDrawers?: Drawer[]; onOpenDrawer?: (drawerId: string) => void;
  onApplyDrawer?: (drawer: Drawer) => void; onOpenAssistants?: () => void; onOpenModelsAdmin?: () => void; onCreateDrawer?: () => void;
  /** embedded：嵌入双排左排会话栏（无页级标题块，只保留助手/范围/会话控制行） */ variant?: "page" | "embedded";
  /** 条目引用的新会话上下文：首次发送时带入引用摘要 */ context?: { id: string; title: string; summary?: string } | null; onClearContext?: () => void;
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
  lang: string; interimResults: boolean; continuous: boolean;
  start: () => void; stop: () => void;
  onresult: (event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: () => void; onend: () => void;
};
function speechCtor() {
  if (typeof window === "undefined") return null;
  const browser = window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec };
  return browser.SpeechRecognition || browser.webkitSpeechRecognition || null;
}
const STATUS_HINTS: Record<string, { label: string; tone: "amber" | "slate" | "red" }> = {
  no_hits: { label: "未在当前授权资料中找到匹配内容，可切换范围或换个关键词", tone: "slate" },
  denied_consent: { label: "缺少当前知识库读取授权，请先在「我的助手」确认权限", tone: "amber" },
  fallback_search: { label: "未调用云端模型（未配置默认模型或命中隐私保护），仅展示权限内原文摘录", tone: "amber" },
  timeout: { label: "模型响应超时，可稍后重试", tone: "red" },
  model_error: { label: "模型服务暂时不可用，请联系管理员或检查助手模型配置", tone: "red" },
  empty: { label: "模型未生成有效内容，请补充上下文后重试", tone: "slate" },
};
type StreamState = { message: ChatMessage; full: string; shown: number } | null;
export function ChatPanel({
  token, loading: loadingProp = false, accessibleDrawers = [], discoverableDrawers = [],
  onOpenDrawer, onApplyDrawer, onOpenAssistants, onOpenModelsAdmin, onCreateDrawer,
  variant = "page", context = null, onClearContext,
}: ChatPanelProps) {
  const toast = useToast();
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
  const [streaming, setStreaming] = useState<StreamState>(null);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [composerNotice, setComposerNotice] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [sessionMenuOpen, setSessionMenuOpen] = useState(false);
  const [sessionMenuPos, setSessionMenuPos] = useState<{ left: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const sessionBtnRef = useRef<HTMLButtonElement | null>(null);
  const sessionPopRef = useRef<HTMLDivElement | null>(null);
  const messageListRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  const speechRef = useRef<SpeechRec | null>(null);
  const streamRef = useRef<{ raf: number; message: ChatMessage } | null>(null);
  const scopeVersionRef = useRef(0);
  const sessionLoadVersionRef = useRef(0);
  const messageLoadVersionRef = useRef(0);
  const skipNextLoadSessionRef = useRef<string | null>(null);
  const hasScope = Boolean(selectedScopeId);
  const embedded = variant === "embedded";
  const contextSessionTitle = context ? `关于「${context.title}」`.slice(0, 48) : null;
  const selectedAssistant = assistants.find((item) => item.id === selectedAssistantId) || assistants[0] || BUILTIN_ASSISTANT;
  const matchesAssistant = useCallback(
    (session: ChatSession) =>
      (session.mount_id || null) === (selectedAssistant.mount_id || null) &&
      (session.module_agent_id || null) === (selectedAssistant.module_agent_id || null),
    [selectedAssistant.mount_id, selectedAssistant.module_agent_id],
  );
  const visibleSessions = sessions.filter((session) => matchesAssistant(session) && !session.archived_at);
  const archivedSessions = sessions.filter((session) => matchesAssistant(session) && Boolean(session.archived_at));
  const activeSession = sessions.find((session) => session.id === activeSessionId) || null;
  useEffect(() => setMounted(true), []);
  useEffect(() => () => speechRef.current?.stop(), []);
  useEffect(() => () => { if (streamRef.current) cancelAnimationFrame(streamRef.current.raf); }, []);
  const cancelStream = useCallback((commit: boolean) => {
    const current = streamRef.current;
    if (!current) return;
    cancelAnimationFrame(current.raf);
    streamRef.current = null;
    setStreaming(null);
    if (commit) setMessages((prev) => [...prev, current.message]);
  }, []);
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
  useEffect(() => { void loadAssistants(); }, [loadAssistants]);
  useEffect(() => {
    if (!assistants.some((item) => item.id === selectedAssistantId)) setSelectedAssistantId(assistants[0]?.id || "builtin");
  }, [assistants, selectedAssistantId]);
  useEffect(() => {
    if (!sessionMenuOpen) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target || sessionBtnRef.current?.contains(target) || sessionPopRef.current?.contains(target)) return;
      setSessionMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setSessionMenuOpen(false); };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [sessionMenuOpen]);
  const resetConversationState = () => {
    cancelStream(false);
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
    cancelStream(false);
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
    changeScope(accessibleDrawers.length > 0 ? ALL_SCOPE : "");
  }, [accessibleDrawers, selectedScopeId]);
  const loadSessions = useCallback(async () => {
    const requestVersion = ++sessionLoadVersionRef.current;
    if (!token || !selectedScopeId) {
      setSessions([]); setActiveSessionId(null); setMessages([]);
      return;
    }
    try {
      const rows = selectedScopeId === ALL_SCOPE
        ? await api.listChatSessions(token, undefined, true)
        : await api.listChatSessions(token, selectedScopeId, true);
      if (requestVersion !== sessionLoadVersionRef.current) return;
      setSessions(rows);
      const filtered = rows.filter((row) => matchesAssistant(row) && !row.archived_at);
      setActiveSessionId((current) => (current && filtered.some((row) => row.id === current) ? current : filtered[0]?.id || null));
    } catch (err) {
      if (requestVersion === sessionLoadVersionRef.current) setError(err instanceof Error ? err.message : "读取问答历史失败");
    }
  }, [token, selectedScopeId, matchesAssistant]);
  useEffect(() => { void loadSessions(); }, [loadSessions]);
  // 条目引用的新会话：按标题复用同一条会话；切换引用条目时切到对应会话或回到空白新会话
  useEffect(() => {
    if (!context || !contextSessionTitle) return;
    const matched = sessions.find((session) => matchesAssistant(session) && !session.archived_at && session.title === contextSessionTitle);
    setActiveSessionId((current) => {
      if (matched) return matched.id;
      const currentSession = sessions.find((session) => session.id === current);
      if (currentSession && currentSession.title !== contextSessionTitle) return null;
      return current;
    });
  }, [context, contextSessionTitle, sessions, matchesAssistant]);
  useEffect(() => {
    const requestVersion = ++messageLoadVersionRef.current;
    if (skipNextLoadSessionRef.current === activeSessionId) {
      skipNextLoadSessionRef.current = null;
      return;
    }
    cancelStream(false);
    if (!token || !activeSessionId) {
      setMessages([]); setLoadingMsgs(false);
      return;
    }
    setLoadingMsgs(true);
    api.listChatMessages(token, activeSessionId) .then((rows) => { if (requestVersion === messageLoadVersionRef.current) setMessages(rows); })
      .catch((err) => { if (requestVersion === messageLoadVersionRef.current) setError(err instanceof Error ? err.message : "读取问答记录失败"); })
      .finally(() => { if (requestVersion === messageLoadVersionRef.current) setLoadingMsgs(false); });
  }, [token, activeSessionId, cancelStream]);
  useEffect(() => {
    const element = messageListRef.current;
    if (element) element.scrollTo({ top: element.scrollHeight, behavior: streaming ? "auto" : "smooth" });
  }, [messages.length, pendingUserText, streaming?.shown, streaming]);
  useEffect(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [draft]);
  const updateSession = async (sessionId: string, payload: { title?: string; archived?: boolean }) => {
    if (!token) return;
    const scopeVersion = scopeVersionRef.current;
    try {
      const updated = await api.updateChatSession(token, sessionId, payload);
      if (scopeVersion !== scopeVersionRef.current) return;
      setSessions((current) => current.map((session) => (session.id === sessionId ? updated : session)));
      if (payload.archived && sessionId === activeSessionId) {
        const next = sessions.find((session) => session.id !== sessionId && matchesAssistant(session) && !session.archived_at);
        setActiveSessionId(next?.id || null);
        if (!next) setMessages([]);
        toast.info("已归档");
      }
      if (payload.archived === false) toast.success("已恢复");
      if (payload.title) toast.success("已重命名");
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新会话失败");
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
        const nextVisible = next.filter((session) => matchesAssistant(session) && !session.archived_at);
        setActiveSessionId(nextVisible[0]?.id || null);
        if (nextVisible.length === 0) setMessages([]);
      }
      toast.success("已删除");
    } catch (err) {
      if (scopeVersion === scopeVersionRef.current) setError(err instanceof Error ? err.message : "删除问答记录失败");
    }
  };
  const handleSelectSession = (sessionId: string) => {
    cancelStream(false);
    setActiveSessionId(sessionId || null);
    setSessionMenuOpen(false);
    if (!sessionId) { setMessages([]); return; }
    const target = sessions.find((session) => session.id === sessionId);
    if (!target) return;
    const matched = assistants.find(
      (item) => (item.mount_id || null) === (target.mount_id || null) && (item.module_agent_id || null) === (target.module_agent_id || null),
    );
    if (matched && matched.id !== selectedAssistantId) setSelectedAssistantId(matched.id);
  };
  const startReveal = (userMsg: ChatMessage, assistant: ChatMessage) => {
    cancelStream(false);
    setMessages((current) => [...current, userMsg]);
    setPendingUserText(null);
    const full = assistant.content || "";
    if (!full) { setMessages((current) => [...current, assistant]); return; }
    setStreaming({ message: assistant, full, shown: 0 });
    const started = performance.now();
    const totalMs = Math.max(480, Math.min(2600, full.length * 8));
    const tick = (now: number) => {
      const ratio = Math.min(1, (now - started) / totalMs);
      const shown = Math.round(full.length * (1 - Math.pow(1 - ratio, 1.12)));
      setStreaming((prev) => (prev ? { ...prev, shown } : prev));
      if (ratio < 1) {
        streamRef.current!.raf = requestAnimationFrame(tick);
      } else {
        streamRef.current = null;
        setStreaming(null);
        setMessages((current) => [...current, assistant]);
      }
    };
    streamRef.current = { raf: requestAnimationFrame(tick), message: assistant };
  };
  const handleStop = () => {
    if (streamRef.current) cancelStream(true);
  };
  const handleSend = async (rawText?: string) => {
    const content = (rawText ?? draft).trim();
    if (!token || !selectedScopeId || sending || streaming || !content) return;
    const scopeId = selectedScopeId;
    const isAll = scopeId === ALL_SCOPE;
    const assistant = selectedAssistant;
    const scopeVersion = scopeVersionRef.current;
    setError(null);
    setComposerNotice(null);
    if (listening) { speechRef.current?.stop(); setListening(false); }
    setSending(true);
    setDraft("");
    setPendingUserText(content);
    let createdSessionId: string | null = null;
    try {
      let sessionId = activeSessionId;
      const newSessionTitle = contextSessionTitle || content.slice(0, 28);
      if (!sessionId) {
        const created = isAll
          ? await api.createChatSession(token, [], newSessionTitle, { allAccessible: true, mountId: assistant.mount_id, moduleAgentId: assistant.module_agent_id })
          : await api.createChatSession(token, [scopeId], newSessionTitle, { mountId: assistant.mount_id, moduleAgentId: assistant.module_agent_id });
        if (scopeVersion !== scopeVersionRef.current) return;
        setSessions((current) => [created, ...current]);
        sessionId = created.id;
        createdSessionId = created.id;
      }
      const outbound = context && createdSessionId
        ? `【引用：${context.title}】${context.summary ? `${context.summary.slice(0, 240)}\n\n` : "\n"}${content}`
        : content;
      const result = await api.sendChatMessage(token, sessionId, outbound);
      if (scopeVersion !== scopeVersionRef.current) return;
      if (createdSessionId) {
        skipNextLoadSessionRef.current = createdSessionId;
        setActiveSessionId(createdSessionId);
      }
      setSending(false);
      setSessions((current) =>
        current.map((session) => session.id === sessionId
          ? { ...session, title: result.session_title, updated_at: result.assistant_message.created_at, archived_at: null }
          : session),
      );
      startReveal(result.user_message, result.assistant_message);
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
    if (listening) { speechRef.current?.stop(); setListening(false); return; }
    const Constructor = speechCtor();
    if (!Constructor) { setComposerNotice("当前浏览器不支持语音输入，请使用最新版 Chrome 或 Edge"); return; }
    const recognition = new Constructor();
    const base = draft;
    recognition.lang = "zh-CN"; recognition.interimResults = true; recognition.continuous = true;
    recognition.onresult = (event) => {
      let transcript = "";
      for (let index = event.resultIndex; index < event.results.length; index += 1) transcript += event.results[index][0].transcript;
      setDraft((current) => (current === base ? (base ? base + " " : "") + transcript : current + transcript));
    };
    recognition.onerror = () => { setListening(false); setComposerNotice("语音识别暂不可用，请检查麦克风权限后再试"); };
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
  const toggleSessionMenu = () => {
    if (!sessionMenuOpen && sessionBtnRef.current) {
      const rect = sessionBtnRef.current.getBoundingClientRect();
      const width = Math.min(300, window.innerWidth - 16);
      const left = Math.max(8, Math.min(window.innerWidth - width - 8, rect.left));
      const estHeight = Math.min(360, (visibleSessions.length + archivedSessions.length + 2) * 40 + 32);
      const top = window.innerHeight - rect.bottom < estHeight + 12 ? Math.max(8, rect.top - estHeight - 6) : rect.bottom + 6;
      setSessionMenuPos({ left, top });
    }
    setSessionMenuOpen((v) => !v);
  };
  const assistantOptions = assistants.map((assistant) => ({ value: assistant.id, label: assistant.name, hint: assistant.kind === "builtin" ? "内置 · 只读" : assistant.kind === "biz" ? "业务助手" : "我的助手", }));
  const scopePickOptions = [
    { value: ALL_SCOPE, label: "全部文件", hint: "全部有权限的文件柜，自动纳入前 20 个" },
    ...accessibleDrawers.map((drawer) => ({ value: drawer.id, label: drawer.name })),
  ];
  const modelTitle = selectedAssistant.model_label ? `由 ${selectedAssistant.model_label} 驱动` : "未配置默认模型";
  const controls = (
    <>
      <div aria-label="选择对话助手" role="group" className="min-w-0 max-w-[176px]">
        <MenuSelect value={selectedAssistantId} onChange={changeAssistant} options={assistantOptions} label="选择对话助手" icon={AiMark} menuWidth={240} className="h-8 px-3 text-xs" />
      </div>
      {accessibleDrawers.length > 0 && (
        <div className="min-w-0 max-w-[168px]">
          <MenuSelect value={selectedScopeId} onChange={(next) => changeScope(next || "")} options={scopePickOptions} label="选择知识库" icon={FolderOpen} menuWidth={290} className="h-8 px-3 text-xs" />
        </div>
      )}
      {selectedScopeId && (
        <>
          <button ref={sessionBtnRef} type="button" onClick={toggleSessionMenu} aria-haspopup="listbox" aria-expanded={sessionMenuOpen} aria-label="选择最近问答" className={cn("ui-pill h-8 min-w-0 max-w-[196px] px-3 text-xs", sessionMenuOpen && "ui-pill-active")} >
            <MessagesSquare className="h-4 w-4 shrink-0 opacity-60" aria-hidden="true" />
            <span className="min-w-0 truncate">{activeSession?.title || "新对话"}</span>
            <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-45 transition-transform duration-150", sessionMenuOpen && "rotate-180")} aria-hidden="true" />
          </button>
          {mounted && sessionMenuOpen && sessionMenuPos && createPortal(
            <div ref={sessionPopRef} role="listbox" aria-label="会话列表" className="ui-menu ui-enter-scale fixed z-[70] max-h-[min(60vh,380px)] overflow-y-auto" style={{ left: sessionMenuPos.left, top: sessionMenuPos.top, width: Math.min(300, window.innerWidth - 16) }}>
              <button type="button" onClick={() => handleSelectSession("")} className="ui-menu-item mb-1 font-medium text-[var(--brand)]">
                <MessagesSquare className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /> 新对话
              </button>
              {visibleSessions.length === 0 && <p className="px-2.5 py-2 text-xs text-[var(--ink-tertiary)]">还没有历史会话</p>}
              <div className="space-y-0.5">
                {visibleSessions.map((session) => (
                  <SessionItem
                    key={session.id}
                    title={session.title}
                    active={session.id === activeSessionId}
                    onSelect={() => handleSelectSession(session.id)}
                    onRename={(title) => void updateSession(session.id, { title })}
                    onArchive={() => void updateSession(session.id, { archived: true })}
                    onDelete={() => void handleDeleteSession(session.id)}
                  />
                ))}
              </div>
              {archivedSessions.length > 0 && (
                <div className="mt-2 border-t border-[var(--line-soft)] pt-2">
                  <p className="px-2.5 pb-1 text-[11px] font-medium text-[var(--ink-tertiary)]">已归档</p>
                  <div className="space-y-0.5">
                    {archivedSessions.map((session) => (
                      <SessionItem key={session.id} title={session.title} archived onSelect={() => void updateSession(session.id, { archived: false })} onRename={(title) => void updateSession(session.id, { title })} onArchive={() => void updateSession(session.id, { archived: false })} onDelete={() => void handleDeleteSession(session.id)} />
                    ))}
                  </div>
                </div>
              )}
            </div>,
            document.body,
          )}
        </>
      )}
      {selectedAssistant.manageable && token && (
        <button type="button" aria-label="调整当前助手模型" title={`调整模型 · ${modelTitle}`} onClick={() => setModelModalOpen(true)} className="ui-icon-btn h-8 w-8">
          <Settings2 className="h-4 w-4" strokeWidth={1.75} />
        </button>
      )}
      <span className="sr-only">{selectedAssistant.name} · {modelTitle}</span>
    </>
  );
  if (loadingProp) {
    return (
      <Card className="flex min-h-[620px] flex-col p-4 sm:p-5">
        <Skeleton className="h-9 w-48" />
        <div className="mt-5 flex-1 space-y-4">
          <Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" />
          <Skeleton className="h-24 w-4/5 rounded-2xl" />
        </div>
        <Skeleton className="mt-4 h-20 w-full rounded-[28px]" />
      </Card>
    );
  }
  const busy = sending || Boolean(streaming);
  return (
    <div className={cn(embedded ? "flex h-full min-h-0 flex-col overflow-hidden bg-white" : "flex min-h-[620px] flex-col overflow-hidden lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]")}>
      {embedded ? (
        <header className="flex min-w-0 flex-wrap items-center gap-1 border-b border-black/[0.05] px-3 py-2">{controls}</header>
      ) : (
        <header className="border-b border-black/[0.05] px-4 py-2.5 sm:px-6">
          <div className="mx-auto flex min-w-0 max-w-2xl flex-wrap items-center gap-1.5">{controls}</div>
        </header>
      )}
      {error && (
        <div role="alert" className="mx-4 mt-3 rounded-2xl border border-rose-100 bg-rose-50/80 px-3.5 py-2.5 text-xs text-rose-700 sm:mx-6">{error}</div>
      )}
      <div ref={messageListRef} className={cn("min-h-0 flex-1 overflow-y-auto", embedded ? "px-3 py-4" : "px-4 py-6 sm:px-6")}>
        {!selectedScopeId ? (
          <EmptyState icon={BookOpen}>
            <p className="font-semibold text-[var(--ink-primary)]">还没有可用的知识范围</p>
            <p className="text-sm">当前账号没有可访问的知识库。获得抽屉访问权限后，就可以在这里提问。</p>
            {(discoverableDrawers.length > 0 || onCreateDrawer) && (
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                {discoverableDrawers.slice(0, 4).map((drawer) =>
                  onApplyDrawer ? <Button key={drawer.id} size="sm" variant="primary-soft" onClick={() => onApplyDrawer(drawer)}>申请加入「{drawer.name}」</Button> : null,
                )}
                {onCreateDrawer && <Button size="sm" variant="outline" onClick={onCreateDrawer}>新建协同抽屉</Button>}
              </div>
            )}
          </EmptyState>
        ) : loadingMsgs ? (
          <div className="mx-auto max-w-2xl space-y-2 py-4">
            <Skeleton className="h-10 w-2/3" /><Skeleton className="h-14 w-3/4" />
          </div>
        ) : messages.length === 0 && !pendingUserText && !streaming ? (
          <div className="mx-auto flex min-h-[300px] w-full max-w-2xl flex-col items-center justify-center py-4 text-center">
            <AiMark className="mb-4 h-6 w-6 text-[var(--ink-quaternary)]" />
            <h3 className={cn("font-semibold tracking-tight text-[var(--ink-primary)]", embedded ? "text-[21px]" : "text-[26px] sm:text-[30px]")}>你想从知识库了解什么？</h3>
            <p className="mt-2 max-w-md text-[13px] leading-6 text-[var(--ink-secondary)]">只基于你有权限的文件回答，并附上出处。</p>
            <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
              {QUICK_QUESTIONS.map((question) => (
                <button key={question} type="button" disabled={busy || !token} onClick={() => void handleSend(question)} className="ui-pill h-8 px-3.5 text-xs disabled:opacity-50">{question}</button>
              ))}
            </div>
          </div>
        ) : (
          <div className="mx-auto max-w-2xl space-y-2.5">
            {messages.map((message) => (
              <div key={message.id} className={cn("ui-msg-in flex items-end gap-2", message.role === "user" ? "justify-end" : "justify-start")}>
                <div className={cn("max-w-[85%] text-sm", message.role === "user" ? "ui-bubble-user" : "ui-bubble-ai")}>
                  <p className="whitespace-pre-wrap break-words">{message.content}</p>
                  {message.role === "assistant" && message.status && STATUS_HINTS[message.status] && (
                    <p className={cn("mt-2 rounded-xl px-2.5 py-1.5 text-[11px]", STATUS_HINTS[message.status].tone === "red" ? "bg-rose-50 text-rose-700" : STATUS_HINTS[message.status].tone === "amber" ? "bg-amber-50/80 text-amber-800" : "bg-black/[0.05] text-[var(--ink-secondary)]")}>
                      {STATUS_HINTS[message.status].label}
                    </p>
                  )}
                  {message.role === "assistant" && (message.status === "denied_consent" || message.content.includes("「我的助手」")) && onOpenAssistants && (
                    <Button size="xs" variant="primary-soft" className="mt-2" onClick={onOpenAssistants}>去我的助手确认权限</Button>
                  )}
                  {message.role === "assistant" && message.status === "fallback_search" && !selectedAssistant.model_label && onOpenModelsAdmin && (
                    <Button size="xs" variant="outline" className="mt-2" onClick={onOpenModelsAdmin}>去配置公司模型池</Button>
                  )}
                  {message.role === "assistant" && renderCitations(message.citations)}
                </div>
              </div>
            ))}
            {pendingUserText && (
              <>
                <div className="ui-msg-in flex justify-end">
                  <div className="ui-bubble-user max-w-[85%] text-sm opacity-85"><p className="whitespace-pre-wrap break-words">{pendingUserText}</p></div>
                </div>
                <div className="flex justify-start">
                  <div className="ui-bubble-ai inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--brand)]" /> 正在检索授权资料并生成回复…
                  </div>
                </div>
              </>
            )}
            {streaming && (
              <div className="ui-msg-in flex justify-start">
                <div className="ui-bubble-ai max-w-[85%] text-sm">
                  <p className="whitespace-pre-wrap break-words">
                    {streaming.full.slice(0, streaming.shown)}
                    <span className="ui-typing-caret" aria-hidden="true" />
                  </p>
                </div>
              </div>
            )}
          </div>
        )}
      </div>
      <form onSubmit={(event) => { event.preventDefault(); void handleSend(); }} className={cn("bg-white", embedded ? "px-3 pb-3 pt-1" : "px-4 pb-5 pt-2 sm:px-6")} >
        {context && (
          <div className="mx-auto mb-2 flex w-full max-w-2xl items-center gap-2 rounded-full border border-black/[0.06] bg-[#fafafa] px-3 py-1.5 text-xs text-[var(--ink-secondary)]">
            <Link2 className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">正在聊：<span className="font-medium text-[var(--ink-primary)]">{context.title}</span></span>
            {onClearContext && (
              <button type="button" onClick={onClearContext} aria-label="清除引用条目" title="清除引用条目" className="ui-press rounded-full p-1 transition hover:bg-black/[0.06]">
                <span aria-hidden="true">×</span>
              </button>
            )}
          </div>
        )}
        {composerNotice && <p className="mx-auto mb-2 w-full max-w-2xl rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">{composerNotice}</p>}
        <div className={cn("ui-composer mx-auto flex w-full max-w-2xl items-end gap-1.5 py-1.5 pl-4 pr-2 transition-[border-color,box-shadow] duration-200 focus-within:border-[var(--brand)] focus-within:[box-shadow:var(--focus-ring)]", listening && "border-[var(--brand)] [box-shadow:var(--focus-ring)]")}>
          <textarea
            ref={composerRef} rows={1} value={draft} disabled={!hasScope || !token || sending}
            onChange={(event) => { setDraft(event.target.value); if (composerNotice) setComposerNotice(null); }}
            onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void handleSend(); } }}
            placeholder={hasScope ? "消息…" : "暂无可访问的知识库"}
            aria-label="输入问题" title={hasScope ? "Enter 发送，Shift + Enter 换行" : undefined}
            className="ui-composer-input min-h-[24px] max-h-40 flex-1 resize-none py-1.5 text-base leading-6 text-[var(--ink-primary)] placeholder:text-[var(--ink-tertiary)] disabled:cursor-not-allowed sm:text-sm"
          />
          <div className="flex shrink-0 items-center gap-0.5">
            <button type="button" onClick={toggleVoice} disabled={!hasScope || !token || busy} aria-label={listening ? "停止语音输入" : "开始语音输入"} title={listening ? "停止语音输入" : "语音输入"} className={cn("ui-icon-btn h-8 w-8 disabled:cursor-not-allowed disabled:opacity-40", listening && "bg-rose-50 text-rose-600")}>
              {listening ? <span className="h-2.5 w-2.5 rounded-[3px] bg-rose-500" /> : <Mic className="h-4 w-4" strokeWidth={1.75} />}
            </button>
            {streaming ? (
              <button type="button" onClick={handleStop} aria-label="停止生成" title="停止生成" className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--ink-primary)] text-white transition hover:opacity-85">
                <Square className="h-3 w-3 fill-current" />
              </button>
            ) : (
              <button type="submit" aria-label="发送问题" disabled={!hasScope || !token || busy || !draft.trim()}
                className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--brand)] text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[var(--ink-quaternary)]">
                {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" strokeWidth={1.75} />}
              </button>
            )}
          </div>
        </div>
      </form>
      {modelModalOpen && selectedAssistant.manageable && token && (
        <ChatAssistantModelModal token={token} assistant={selectedAssistant} onClose={() => setModelModalOpen(false)} onSaved={() => void loadAssistants()} onOpenModelsAdmin={onOpenModelsAdmin} />
      )}
    </div>
  );
}
