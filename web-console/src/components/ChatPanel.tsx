"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUp, BookOpen, ChevronDown, FileText, FolderOpen, Link2, Loader2, MessagesSquare, Mic, Plus, Save, Sparkles, Square, SquarePen, Users } from "lucide-react";
import { AiMark, Button, Card, EmptyState, MenuSelect, SessionItem, Skeleton, cn, useToast } from "@/components/ui";
import { ChatAssistantModelModal } from "@/components/ChatAssistantModelModal";
import { ChatHistoryPanel } from "@/components/chat/ChatHistoryPanel";
import { ChatSkillWorkshopModal } from "@/components/chat/ChatSkillWorkshopModal";
import { SaveChatArtifactModal } from "@/components/chat/SaveChatArtifactModal";
import { api } from "@/lib/api";
import type { ChatAssistant, ChatCitation, ChatContextUsage, ChatMessage, ChatSession, Drawer } from "@/lib/types";
interface ChatPanelProps {
  token?: string; loading?: boolean; accessibleDrawers?: Drawer[]; discoverableDrawers?: Drawer[];
  onOpenDrawer?: (drawerId: string) => void; onApplyDrawer?: (drawer: Drawer) => void;
  onOpenAssistants?: () => void; onOpenModelsAdmin?: () => void; onCreateDrawer?: () => void;
  /** embedded：嵌入双排左排会话栏（无页级标题块，只保留助手/范围/会话控制行） */ variant?: "page" | "embedded";
  /** 条目引用的新会话上下文：首次发送时带入引用摘要 */ context?: { id: string; title: string; summary?: string } | null; onClearContext?: () => void;
  /** 左栏「搜索」/ Ctrl+K：切到对话页并打开输入框旁的聊天记录悬浮面板（nonce 只处理一次）。 */
  openHistoryNonce?: number | null;
  /** 从全站统一搜索直达指定历史会话。 */
  openSessionRequest?: { sessionId: string; nonce: number } | null;
}
const QUICK_QUESTIONS = ["报销标准是什么？", "总结最近更新的制度", "查找关于项目立项的资料"];
const ALL_SCOPE = "__all__";
const BUILTIN_ASSISTANT: ChatAssistant = {
  id: "builtin", kind: "builtin", name: "快问", description: "内置默认助手：只读查询有权限的资料，零记忆、不借用个人密钥",
  mount_id: null, module_agent_id: null, model_label: null, model_source: "none", manageable: false,
};
type SpeechRec = {
  lang: string; interimResults: boolean; continuous: boolean; start: () => void; stop: () => void;
  onresult: (event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
  onerror: () => void; onend: () => void;
};
const speechCtor = () => {
  if (typeof window === "undefined") return null;
  const b = window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec };
  return b.SpeechRecognition || b.webkitSpeechRecognition || null;
};
const STATUS_HINTS: Record<string, { label: string; tone: "amber" | "slate" | "red" }> = {
  no_hits: { label: "未在当前授权资料中找到匹配内容，可切换范围或换个关键词", tone: "slate" },
  denied_consent: { label: "缺少当前知识库读取授权，请先在「我的助手」确认权限", tone: "amber" },
  fallback_search: { label: "未调用云端模型（未配置默认模型或命中隐私保护），仅展示权限内原文摘录", tone: "amber" },
  timeout: { label: "模型响应超时，可稍后重试", tone: "red" },
  model_error: { label: "模型服务暂时不可用，请联系管理员或检查助手模型配置", tone: "red" },
  empty: { label: "模型未生成有效内容，请补充上下文后重试", tone: "slate" },
};
const STATUS_TONE_CLS = { red: "bg-rose-50 text-rose-700", amber: "bg-amber-50/80 text-amber-800", slate: "bg-black/[0.05] text-[var(--ink-secondary)]" };
type StreamState = { message: ChatMessage; full: string; shown: number } | null;

function formatCompactTokens(n: number): string {
  if (n >= 1000) return `${(n / 1000).toFixed(n >= 10000 ? 0 : 1)}k`;
  return String(n);
}

function ContextRingGauge({
  usage,
  compacting,
  disabled,
  onCompact,
}: {
  usage: ChatContextUsage;
  compacting: boolean;
  disabled: boolean;
  onCompact: () => void;
}) {
  const pct = Math.max(0, Math.min(100, Math.round(usage.percent || 0)));
  const r = 7;
  const c = 2 * Math.PI * r;
  const dashOffset = c * (1 - pct / 100);
  const strokeColor = pct >= 85 ? "#e11d48" : pct >= 70 ? "#d97706" : "#0071e3";
  const tip = `上下文占用 ${pct}%（约 ${formatCompactTokens(usage.used_tokens)} / ${formatCompactTokens(usage.max_tokens)} tokens）${usage.compacted_turns > 0 ? ` · 已压缩 ${usage.compacted_turns} 轮` : ""} · 点击立即压缩，或输入 /compact`;
  return (
    <button
      type="button"
      onClick={onCompact}
      disabled={disabled || compacting}
      aria-label="上下文占用"
      title={tip}
      className="inline-flex h-7 items-center gap-1.5 rounded-full border border-black/[0.08] bg-black/[0.02] px-2 text-[11.5px] font-medium tabular-nums text-[#3a3a3c] transition hover:border-[var(--brand)]/40 hover:bg-[var(--brand)]/5 hover:text-[#111112] disabled:cursor-not-allowed disabled:opacity-50"
    >
      <svg width="16" height="16" viewBox="0 0 20 20" className="shrink-0 -rotate-90" aria-hidden="true">
        <circle cx="10" cy="10" r={r} fill="none" stroke="rgba(17,17,18,0.12)" strokeWidth="2.4" />
        <circle
          cx="10"
          cy="10"
          r={r}
          fill="none"
          stroke={strokeColor}
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeDasharray={c}
          strokeDashoffset={dashOffset}
        />
      </svg>
      <span>{compacting ? "压缩中…" : `${pct}%`}</span>
      {usage.compacted_turns > 0 && !compacting && (
        <span className="hidden text-[10.5px] text-[var(--ink-tertiary)] sm:inline">已压{usage.compacted_turns}轮</span>
      )}
    </button>
  );
}
export function ChatPanel({
  token, loading: loadingProp = false, accessibleDrawers = [], discoverableDrawers = [], onOpenDrawer, onApplyDrawer,
  onOpenAssistants, onOpenModelsAdmin, onCreateDrawer, variant = "page", context = null, onClearContext, openHistoryNonce = null, openSessionRequest = null,
}: ChatPanelProps) {
  const toast = useToast();
  const [selectedScopeId, setSelectedScopeId] = useState(accessibleDrawers.length > 0 ? ALL_SCOPE : "");
  const [assistants, setAssistants] = useState<ChatAssistant[]>([BUILTIN_ASSISTANT]);
  const [selectedAssistantId, setSelectedAssistantId] = useState("builtin");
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
  const [contextUsage, setContextUsage] = useState<ChatContextUsage | null>(null);
  const [compacting, setCompacting] = useState(false);
  const [listening, setListening] = useState(false);
  const [sessionMenuOpen, setSessionMenuOpen] = useState(false);
  const [sessionMenuPos, setSessionMenuPos] = useState<{ left: number; top: number } | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [saveTarget, setSaveTarget] = useState<{ content: string; title: string; messageId?: string } | null>(null);
  const [workshopTarget, setWorkshopTarget] = useState<{ content: string; title: string } | null>(null);
  const handledOpenSessionRef = useRef<number | null>(null);
  const sessionBtnRef = useRef<HTMLButtonElement | null>(null), sessionPopRef = useRef<HTMLDivElement | null>(null);
  const historyBtnRef = useRef<HTMLButtonElement | null>(null);
  const messageListRef = useRef<HTMLDivElement | null>(null), composerRef = useRef<HTMLTextAreaElement | null>(null);
  const speechRef = useRef<SpeechRec | null>(null), streamRef = useRef<{ raf: number; message: ChatMessage } | null>(null);
  const scopeVersionRef = useRef(0), sessionLoadVersionRef = useRef(0), messageLoadVersionRef = useRef(0);
  const skipNextLoadSessionRef = useRef<string | null>(null);
  const handledOpenHistoryRef = useRef(0);
  const hasScope = Boolean(selectedScopeId), embedded = variant === "embedded", page = !embedded;
  const contextSessionTitle = context ? `关于「${context.title}」`.slice(0, 48) : null;
  const selectedAssistant = assistants.find((item) => item.id === selectedAssistantId) || assistants[0] || BUILTIN_ASSISTANT;
  const matchesAssistant = useCallback((s: ChatSession) =>
    (s.mount_id || null) === (selectedAssistant.mount_id || null) && (s.module_agent_id || null) === (selectedAssistant.module_agent_id || null),
  [selectedAssistant.mount_id, selectedAssistant.module_agent_id]);
  const matchesScope = useCallback((s: ChatSession, scopeId = selectedScopeId) => {
    const ids = Array.isArray(s.drawer_ids) ? s.drawer_ids : [];
    if (scopeId && scopeId !== ALL_SCOPE) return ids.length === 1 && ids[0] === scopeId;
    return accessibleDrawers.length <= 1 || ids.length !== 1;
  }, [selectedScopeId, accessibleDrawers.length]);
  const visibleSessions = sessions.filter((session) => matchesAssistant(session) && !session.archived_at);
  const archivedSessions = sessions.filter((s) => matchesAssistant(s) && Boolean(s.archived_at));
  const activeSession = sessions.find((s) => s.id === activeSessionId) || null;
  useEffect(() => setMounted(true), []);
  useEffect(() => () => speechRef.current?.stop(), []);
  useEffect(() => () => { if (streamRef.current) cancelAnimationFrame(streamRef.current.raf); }, []);
  const cancelStream = useCallback((commit: boolean) => {
    const cur = streamRef.current;
    if (!cur) return;
    cancelAnimationFrame(cur.raf); streamRef.current = null; setStreaming(null);
    if (commit) setMessages((prev) => [...prev, cur.message]);
  }, []);
  const loadAssistants = useCallback(async () => {
    if (!token) return;
    try {
      const result = await api.listChatAssistants(token);
      if (Array.isArray(result?.assistants) && result.assistants.length > 0) setAssistants(result.assistants);
    } catch { /* 保持内置默认助手可用，不阻断对话 */ }
  }, [token]);
  useEffect(() => { void loadAssistants(); }, [loadAssistants]);
  useEffect(() => { if (!assistants.some((item) => item.id === selectedAssistantId)) setSelectedAssistantId(assistants[0]?.id || "builtin"); }, [assistants, selectedAssistantId]);
  useEffect(() => {
    if (!sessionMenuOpen) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node | null;
      if (t && !sessionBtnRef.current?.contains(t) && !sessionPopRef.current?.contains(t)) setSessionMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setSessionMenuOpen(false); };
    document.addEventListener("pointerdown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [sessionMenuOpen]);
  const resetConversationState = () => {
    cancelStream(false);
    scopeVersionRef.current += 1; sessionLoadVersionRef.current += 1; messageLoadVersionRef.current += 1;
    setActiveSessionId(null); setMessages([]); setPendingUserText(null); setSending(false); setLoadingMsgs(false); setError(null); setComposerNotice(null); setContextUsage(null);
  };
  const changeScope = (nextScope: string) => {
    if (nextScope === selectedScopeId) return;
    resetConversationState(); setSelectedScopeId(nextScope); setSessions([]);
  };
  const changeAssistant = (nextId: string) => { if (nextId !== selectedAssistantId) { setSelectedAssistantId(nextId); resetConversationState(); } };
  useEffect(() => {
    if (selectedScopeId === ALL_SCOPE) { if (accessibleDrawers.length === 0) changeScope(""); return; }
    if (selectedScopeId && accessibleDrawers.some((d) => d.id === selectedScopeId)) return;
    changeScope(accessibleDrawers.length > 0 ? ALL_SCOPE : "");
  }, [accessibleDrawers, selectedScopeId]);
  const loadSessions = useCallback(async () => {
    const reqVer = ++sessionLoadVersionRef.current;
    if (!token || !selectedScopeId) { setSessions([]); setActiveSessionId(null); setMessages([]); return; }
    try {
      const rows = await api.listChatSessions(token, selectedScopeId === ALL_SCOPE ? undefined : selectedScopeId, true);
      if (reqVer !== sessionLoadVersionRef.current) return;
      const scopedRows = selectedScopeId === ALL_SCOPE ? rows : rows.filter((r) => matchesScope(r, selectedScopeId));
      setSessions(scopedRows);
      const filtered = scopedRows.filter((r) => matchesAssistant(r) && matchesScope(r, selectedScopeId) && !r.archived_at);
      setActiveSessionId((cur) => (cur && filtered.some((r) => r.id === cur) ? cur : filtered[0]?.id || null));
    } catch (err) {
      if (reqVer === sessionLoadVersionRef.current) setError(err instanceof Error ? err.message : "读取问答历史失败");
    }
  }, [token, selectedScopeId, matchesAssistant, matchesScope]);
  useEffect(() => { void loadSessions(); }, [loadSessions]);
  useEffect(() => {
    if (!context || !contextSessionTitle) return;
    const matched = sessions.find((session) => matchesAssistant(session) && !session.archived_at && session.title === contextSessionTitle);
    setActiveSessionId((cur) => {
      if (matched) return matched.id;
      const curSession = sessions.find((s) => s.id === cur);
      return curSession && curSession.title !== contextSessionTitle ? null : cur;
    });
  }, [context, contextSessionTitle, sessions, matchesAssistant]);
  useEffect(() => {
    const reqVer = ++messageLoadVersionRef.current;
    if (skipNextLoadSessionRef.current === activeSessionId) { skipNextLoadSessionRef.current = null; return; }
    cancelStream(false);
    if (!token || !activeSessionId) { setMessages([]); setLoadingMsgs(false); return; }
    setLoadingMsgs(true);
    api.listChatMessages(token, activeSessionId)
      .then((rows) => { if (reqVer === messageLoadVersionRef.current) setMessages(rows); })
      .catch((err) => { if (reqVer === messageLoadVersionRef.current) setError(err instanceof Error ? err.message : "读取问答记录失败"); })
      .finally(() => { if (reqVer === messageLoadVersionRef.current) setLoadingMsgs(false); });
  }, [token, activeSessionId, cancelStream]);
  useEffect(() => {
    const el = messageListRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: streaming ? "auto" : "smooth" });
  }, [messages.length, pendingUserText, streaming?.shown, streaming]);
  useEffect(() => {
    const el = composerRef.current;
    if (!el) return;
    el.style.height = "auto"; el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [draft]);
  const updateSession = async (sessionId: string, payload: { title?: string; archived?: boolean }) => {
    if (!token) return;
    const scopeVersion = scopeVersionRef.current;
    try {
      const updated = await api.updateChatSession(token, sessionId, payload);
      if (scopeVersion !== scopeVersionRef.current) return;
      setSessions((cur) => cur.map((s) => (s.id === sessionId ? updated : s)));
      if (payload.archived && sessionId === activeSessionId) {
        const next = sessions.find((s) => s.id !== sessionId && matchesAssistant(s) && !s.archived_at);
        setActiveSessionId(next?.id || null); if (!next) setMessages([]); toast.info("已归档");
      }
      if (payload.archived === false) toast.success("已恢复");
      if (payload.title) toast.success("已重命名");
    } catch (err) { setError(err instanceof Error ? err.message : "更新会话失败"); }
  };
  const handleDeleteSession = async (sessionId: string) => {
    if (!token) return;
    const scopeVersion = scopeVersionRef.current;
    try {
      await api.deleteChatSession(token, sessionId);
      if (scopeVersion !== scopeVersionRef.current) return;
      const next = sessions.filter((s) => s.id !== sessionId);
      setSessions(next);
      if (activeSessionId === sessionId) {
        const nextVisible = next.filter((s) => matchesAssistant(s) && !s.archived_at);
        setActiveSessionId(nextVisible[0]?.id || null); if (!nextVisible.length) setMessages([]);
      }
      toast.success("已删除");
    } catch (err) { if (scopeVersion === scopeVersionRef.current) setError(err instanceof Error ? err.message : "删除问答记录失败"); }
  };
  const handleSelectSession = (sessionId: string) => {
    cancelStream(false); setActiveSessionId(sessionId || null); setSessionMenuOpen(false);
    if (!sessionId) { setMessages([]); return; }
    const target = sessions.find((s) => s.id === sessionId);
    const matched = target && assistants.find((a) => (a.mount_id || null) === (target.mount_id || null) && (a.module_agent_id || null) === (target.module_agent_id || null));
    if (matched && matched.id !== selectedAssistantId) setSelectedAssistantId(matched.id);
  };
  // 从聊天记录悬浮面板 / 左栏搜索定位会话：切到该会话所属助手与知识范围，载入原会话继续聊。
  const openSessionById = useCallback(async (sessionId: string) => {
    if (!token) return;
    try {
      const all = await api.listChatSessions(token, undefined, true);
      const found = all.find((s) => s.id === sessionId);
      if (!found) return;
      const matched = assistants.find((a) => (a.mount_id || null) === (found.mount_id || null) && (a.module_agent_id || null) === (found.module_agent_id || null));
      if (matched && matched.id !== selectedAssistantId) setSelectedAssistantId(matched.id);
      const singleScope = found.drawer_ids?.length === 1 && accessibleDrawers.some((d) => d.id === found.drawer_ids[0]) ? found.drawer_ids[0] : ALL_SCOPE;
      if (singleScope !== selectedScopeId) {
        cancelStream(false);
        scopeVersionRef.current += 1; sessionLoadVersionRef.current += 1; messageLoadVersionRef.current += 1;
        setSelectedScopeId(singleScope);
      }
      setSessions((cur) => (cur.some((s) => s.id === found.id) ? cur.map((s) => (s.id === found.id ? { ...s, archived_at: null } : s)) : [found, ...cur]));
      setSessionMenuOpen(false);
      setHistoryOpen(false);
      setActiveSessionId(found.id);
    } catch { /* 打不开时保持当前对话 */ }
  }, [token, assistants, accessibleDrawers, selectedAssistantId, selectedScopeId, cancelStream]);
  useEffect(() => {
    if (embedded || !openHistoryNonce || handledOpenHistoryRef.current === openHistoryNonce) return;
    if (!token || !selectedScopeId) return;
    handledOpenHistoryRef.current = openHistoryNonce;
    setHistoryOpen(true);
  }, [openHistoryNonce, embedded, token, selectedScopeId]);
  useEffect(() => {
    if (embedded || !openSessionRequest?.sessionId || handledOpenSessionRef.current === openSessionRequest.nonce) return;
    if (!token) return;
    handledOpenSessionRef.current = openSessionRequest.nonce;
    void openSessionById(openSessionRequest.sessionId);
  }, [openSessionRequest, embedded, token, openSessionById]);
  const startNewChat = () => {
    resetConversationState();
    setHistoryOpen(false);
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const startReveal = (userMsg: ChatMessage, assistant: ChatMessage) => {
    cancelStream(false); setMessages((cur) => [...cur, userMsg]); setPendingUserText(null);
    const full = assistant.content || "";
    if (!full) { setMessages((cur) => [...cur, assistant]); return; }
    setStreaming({ message: assistant, full, shown: 0 });
    const started = performance.now(), totalMs = Math.max(480, Math.min(2600, full.length * 8));
    const tick = (now: number) => {
      const ratio = Math.min(1, (now - started) / totalMs);
      setStreaming((prev) => (prev ? { ...prev, shown: Math.round(full.length * (1 - Math.pow(1 - ratio, 1.12))) } : prev));
      if (ratio < 1) streamRef.current!.raf = requestAnimationFrame(tick);
      else { streamRef.current = null; setStreaming(null); setMessages((cur) => [...cur, assistant]); }
    };
    streamRef.current = { raf: requestAnimationFrame(tick), message: assistant };
  };
  useEffect(() => {
    setContextUsage(activeSession?.context_usage ?? null);
  }, [activeSession?.id, activeSession?.context_usage]);
  const handleCompact = async (focus = "") => {
    if (!token || !activeSessionId || compacting || sending || streaming) {
      if (!activeSessionId) setComposerNotice("当前还没有可压缩的对话记录，先聊几轮再试");
      return;
    }
    setCompacting(true);
    setError(null);
    try {
      const res = await api.compactChatSession(token, activeSessionId, focus);
      setContextUsage(res.context_usage);
      setSessions((cur) => cur.map((s) => (s.id === activeSessionId ? { ...s, context_usage: res.context_usage } : s)));
      if (res.compacted) {
        setComposerNotice(`上下文已压缩：前 ${res.compacted_messages} 条消息已浓缩为摘要，当前占用 ${res.context_usage.percent}%（保留最近对话原文）`);
        toast.success(`已压缩上下文，当前占用 ${res.context_usage.percent}%`);
      } else {
        setComposerNotice("当前对话轮数较少，暂无需压缩（对话超过 3 条或达到阈值后即可压缩）");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "压缩上下文失败，请稍后重试");
    } finally {
      setCompacting(false);
    }
  };
  const handleStop = () => { if (streamRef.current) cancelStream(true); };
  const handleSend = async (rawText?: string) => {
    const content = (rawText ?? draft).trim();
    if (!token || !selectedScopeId || sending || streaming || compacting || !content) return;
    if (content === "/compact" || content.startsWith("/compact ")) {
      setDraft("");
      await handleCompact(content.slice(8).trim());
      return;
    }
    const scopeId = selectedScopeId, assistant = selectedAssistant, scopeVersion = scopeVersionRef.current;
    setError(null); setComposerNotice(null); setHistoryOpen(false);
    if (listening) { speechRef.current?.stop(); setListening(false); }
    setSending(true); setDraft(""); setPendingUserText(content);
    let createdSessionId: string | null = null;
    try {
      const currentSession = activeSessionId ? sessions.find((s) => s.id === activeSessionId) || null : null;
      let sessionId = currentSession && matchesScope(currentSession, scopeId) ? currentSession.id : null;
      if (!sessionId) {
        const title = contextSessionTitle || "新对话";
        const created = scopeId === ALL_SCOPE
          ? await api.createChatSession(token, [], title, { allAccessible: true, mountId: assistant.mount_id, moduleAgentId: assistant.module_agent_id })
          : await api.createChatSession(token, [scopeId], title, { mountId: assistant.mount_id, moduleAgentId: assistant.module_agent_id });
        if (scopeVersion !== scopeVersionRef.current) return;
        setSessions((cur) => [created, ...cur]); sessionId = created.id; createdSessionId = created.id;
      }
      const outbound = context && createdSessionId ? `【引用：${context.title}】${context.summary ? `${context.summary.slice(0, 240)}\n\n` : "\n"}${content}` : content;
      const result = await api.sendChatMessage(token, sessionId, outbound);
      if (scopeVersion !== scopeVersionRef.current) return;
      if (createdSessionId) { skipNextLoadSessionRef.current = createdSessionId; setActiveSessionId(createdSessionId); }
      setSending(false);
      if (result.context_usage) setContextUsage(result.context_usage);
      if (result.auto_compacted) {
        setComposerNotice(`长对话已自动压缩较早轮次，当前上下文占用 ${result.context_usage?.percent ?? 0}%`);
      }
      setSessions((cur) => cur.map((s) => (s.id === sessionId ? { ...s, title: result.session_title, updated_at: result.assistant_message.created_at, archived_at: null, context_usage: result.context_usage ?? s.context_usage } : s)));
      startReveal(result.user_message, result.assistant_message);
      if (createdSessionId && !contextSessionTitle) {
        const autoNameSessionId = createdSessionId, authToken = token;
        void api.autoNameChatSession(authToken, autoNameSessionId).then((res) => {
          if (scopeVersion !== scopeVersionRef.current || !res?.title) return;
          setSessions((cur) => cur.map((s) => (s.id === autoNameSessionId ? { ...s, title: res.title } : s)));
        }).catch(() => { /* 自动命名失败保留首问截断兜底标题 */ });
      }
    } catch (err) {
      if (scopeVersion === scopeVersionRef.current) { setDraft(content); setError(err instanceof Error ? err.message : "查询失败，请稍后重试"); }
    } finally {
      if (scopeVersion === scopeVersionRef.current) { setPendingUserText(null); setSending(false); }
    }
  };
  const toggleVoice = () => {
    if (listening) { speechRef.current?.stop(); setListening(false); return; }
    const Constructor = speechCtor();
    if (!Constructor) { setComposerNotice("当前浏览器不支持语音输入，请使用最新版 Chrome 或 Edge"); return; }
    const recognition = new Constructor(), base = draft;
    recognition.lang = "zh-CN"; recognition.interimResults = true; recognition.continuous = true;
    recognition.onresult = (e) => {
      let transcript = "";
      for (let i = e.resultIndex; i < e.results.length; i += 1) transcript += e.results[i][0].transcript;
      setDraft((cur) => (cur === base ? (base ? `${base} ` : "") + transcript : cur + transcript));
    };
    recognition.onerror = () => { setListening(false); setComposerNotice("语音识别暂不可用，请检查麦克风权限后再试"); };
    recognition.onend = () => setListening(false);
    speechRef.current = recognition; recognition.start(); setListening(true); setComposerNotice(null);
  };
  const renderAnswerContent = (content: string, citations?: ChatCitation[]) => {
    const list = citations || [];
    if (!content || list.length === 0 || !/\[\d{1,2}\]/.test(content)) return content;
    const parts = content.split(/(\[\d{1,2}\])/g);
    return parts.map((part, idx) => {
      const m = /^\[(\d{1,2})\]$/.exec(part);
      if (!m) return <React.Fragment key={idx}>{part}</React.Fragment>;
      const num = Number(m[1]);
      const ref = num >= 1 && num <= list.length ? list[num - 1] : null;
      if (!ref) return <React.Fragment key={idx}>{part}</React.Fragment>;
      const clickable = Boolean(onOpenDrawer && ref.drawer_id);
      return (
        <button
          key={idx}
          type="button"
          onClick={() => ref.drawer_id && onOpenDrawer?.(ref.drawer_id)}
          title={`来源 ${num}：${ref.title}${ref.drawer_name ? ` · ${ref.drawer_name}` : ""}`}
          aria-label={`出处 ${num}：${ref.title}`}
          className={cn(
            "mx-0.5 inline-flex h-4 min-w-4 items-center justify-center rounded-full bg-blue-100 px-1 align-super text-[10px] font-semibold leading-none tabular-nums text-blue-700 transition",
            clickable ? "cursor-pointer hover:bg-blue-200" : "cursor-default",
          )}
        >
          {num}
        </button>
      );
    });
  };
  const renderCitations = (citations: ChatCitation[]) => !citations?.length ? null : (
    <div className="mt-3.5 flex flex-wrap gap-2">
      {citations.map((c, i) => (
        <button key={`${c.hit_type}-${c.wiki_page_id || c.asset_id || i}`} type="button" onClick={() => c.drawer_id && onOpenDrawer?.(c.drawer_id)} title={c.excerpt || c.title}
          className={cn("inline-flex h-7 items-center gap-1.5 rounded-[9px] border border-[#e1ebf8] bg-[#f5f8fd] px-2.5 text-xs font-medium text-[#0062c4] transition", onOpenDrawer && c.drawer_id ? "cursor-pointer hover:bg-[#e9f1fc]" : "cursor-default")}>
          <span className="inline-flex h-4 min-w-4 items-center justify-center rounded bg-blue-600/15 px-1 text-[10px] font-semibold tabular-nums text-blue-700">{i + 1}</span>
          {c.hit_type === "wiki" ? <BookOpen className="h-3 w-3" /> : <FileText className="h-3 w-3" />}
          <span className="max-w-[180px] truncate">{c.title}</span>{c.drawer_name && <span className="font-normal text-[#6b8fc4]">· {c.drawer_name}</span>}
        </button>
      ))}
    </div>
  );
  const toggleSessionMenu = () => {
    if (!sessionMenuOpen && sessionBtnRef.current) {
      const rect = sessionBtnRef.current.getBoundingClientRect(), width = Math.min(300, window.innerWidth - 16);
      const est = Math.min(360, (visibleSessions.length + archivedSessions.length + 2) * 40 + 32);
      setSessionMenuPos({
        left: Math.max(8, Math.min(window.innerWidth - width - 8, rect.left)),
        top: window.innerHeight - rect.bottom < est + 12 ? Math.max(8, rect.top - est - 6) : rect.bottom + 6,
      });
    }
    setSessionMenuOpen((v) => !v);
  };
  const renderSessionRows = (items: ChatSession[], archived = false) => (
    <div className="space-y-0.5">
      {items.map((s) => (
        <SessionItem key={s.id} title={s.title} active={!archived && s.id === activeSessionId} archived={archived}
          onSelect={() => (archived ? void updateSession(s.id, { archived: false }) : handleSelectSession(s.id))}
          onRename={(title) => void updateSession(s.id, { title })}
          onArchive={() => void updateSession(s.id, archived ? { archived: false } : { archived: true })}
          onDelete={() => void handleDeleteSession(s.id)} />
      ))}
    </div>
  );
  const assistantOptions = assistants.map((a) => ({ value: a.id, label: a.name, hint: a.kind === "builtin" ? "内置 · 只读" : a.kind === "biz" ? "业务助手" : "我的助手" }));
  const scopePickOptions = [{ value: ALL_SCOPE, label: "全部文件", hint: "全部有权限的文件柜，自动纳入前 20 个" }, ...accessibleDrawers.map((d) => ({ value: d.id, label: d.name }))];
  const modelTitle = selectedAssistant.model_label ? `由 ${selectedAssistant.model_label} 驱动` : "未配置默认模型";
  const compactCtrlCls = "h-8 px-3 text-xs";
  const composerCtrlCls = "h-8 gap-1.5 border-0 bg-transparent px-2.5 text-[12.5px] font-medium text-[#3a3a3c] shadow-none hover:bg-black/[0.055] hover:text-[#111112]";
  const ctrlCls = embedded ? compactCtrlCls : composerCtrlCls;
  const assistantControl = (
    <div aria-label="选择对话助手" role="group" className="min-w-0 max-w-[176px]">
      <MenuSelect value={selectedAssistantId} onChange={changeAssistant} options={assistantOptions} label="选择对话助手" icon={AiMark} menuWidth={240} className={ctrlCls} />
    </div>
  );
  const scopeControl = accessibleDrawers.length > 0 && (
    <div className="min-w-0 max-w-[168px]">
      <MenuSelect value={selectedScopeId} onChange={(next) => changeScope(next || "")} options={scopePickOptions} label="选择知识库" icon={FolderOpen} menuWidth={290} className={ctrlCls} />
    </div>
  );
  const modelControl = selectedAssistant.manageable && token && (
    <button type="button" aria-label="调整当前助手模型" title={`调整模型 · ${modelTitle}`} onClick={() => setModelModalOpen(true)} className="inline-flex h-8 max-w-[230px] min-w-0 items-center gap-1 whitespace-nowrap rounded-full px-2.5 text-[12.5px] font-medium text-[#3a3a3c] transition hover:bg-black/[0.055] hover:text-[#111112]">
      <span className="min-w-0 truncate">{selectedAssistant.model_label || "选择模型"}</span>
      <ChevronDown className="h-3.5 w-3.5 shrink-0 opacity-45" strokeWidth={1.75} aria-hidden="true" />
    </button>
  );
  const srSummary = <span className="sr-only">{selectedAssistant.name} · {modelTitle}</span>;
  const sessionControl = selectedScopeId && (
    <>
      <button ref={sessionBtnRef} type="button" onClick={toggleSessionMenu} aria-haspopup="listbox" aria-expanded={sessionMenuOpen} aria-label="选择最近问答" className={cn("ui-pill h-8 min-w-0 max-w-[196px] px-3 text-xs", sessionMenuOpen && "ui-pill-active")}>
        <MessagesSquare className="h-4 w-4 shrink-0 opacity-60" aria-hidden="true" />
        <span className="min-w-0 truncate">{activeSession?.title || "新对话"}</span>
        <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-45 transition-transform duration-150", sessionMenuOpen && "rotate-180")} aria-hidden="true" />
      </button>
      {mounted && sessionMenuOpen && sessionMenuPos && createPortal(
        <div ref={sessionPopRef} role="listbox" aria-label="会话列表" className="ui-menu ui-enter-scale fixed z-[70] max-h-[min(60vh,380px)] overflow-y-auto" style={{ left: sessionMenuPos.left, top: sessionMenuPos.top, width: Math.min(300, window.innerWidth - 16) }}>
          <button type="button" onClick={() => handleSelectSession("")} className="ui-menu-item mb-1 font-medium text-[var(--brand)]"><MessagesSquare className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" /> 新对话</button>
          {visibleSessions.length === 0 && <p className="px-2.5 py-2 text-xs text-[var(--ink-tertiary)]">还没有历史会话</p>}
          {renderSessionRows(visibleSessions)}
          {archivedSessions.length > 0 && <div className="mt-2 border-t border-[var(--line-soft)] pt-2"><p className="px-2.5 pb-1 text-[11px] font-medium text-[var(--ink-tertiary)]">已归档</p>{renderSessionRows(archivedSessions, true)}</div>}
        </div>,
        document.body,
      )}
    </>
  );
  const controls = (
    <>
      {assistantControl}
      {scopeControl}
      {sessionControl}
      {modelControl}
      {srSummary}
    </>
  );
  const pageControls = (
    <>
      {assistantControl}
      {scopeControl}
      {selectedScopeId && (
        <button ref={historyBtnRef} type="button" onClick={() => setHistoryOpen((v) => !v)} aria-haspopup="dialog" aria-expanded={historyOpen} aria-label="聊天记录"
          className={cn("inline-flex h-8 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 text-[12.5px] font-medium text-[#3a3a3c] transition hover:bg-black/[0.055] hover:text-[#111112]", historyOpen && "bg-black/[0.055] text-[#111112]")}>
          <MessagesSquare className="h-3.5 w-3.5 opacity-60" strokeWidth={1.75} aria-hidden="true" />
          <span>聊天记录</span>
          <ChevronDown className={cn("h-3 w-3 opacity-45 transition-transform duration-150", historyOpen && "rotate-180")} strokeWidth={1.75} aria-hidden="true" />
        </button>
      )}
      {srSummary}
    </>
  );
  const archivedSlot = archivedSessions.length > 0 ? renderSessionRows(archivedSessions, true) : undefined;

  if (loadingProp) {
    return (
      <Card className="flex min-h-[620px] flex-col p-4 sm:p-5">
        <Skeleton className="h-9 w-48" />
        <div className="mt-5 flex-1 space-y-4"><Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" /><Skeleton className="h-24 w-4/5 rounded-2xl" /></div>
        <Skeleton className="mt-4 h-20 w-full rounded-[28px]" />
      </Card>
    );
  }
  const effectiveUsage: ChatContextUsage = contextUsage ?? {
    used_tokens: 0,
    max_tokens: 64000,
    ratio: 0,
    percent: 0,
    compacted_turns: 0,
  };
  const showSlashCompactHint = /^\/\S*$/.test(draft.trim()) && "/compact".startsWith(draft.trim().toLowerCase());
  const busy = sending || Boolean(streaming) || compacting;
  const hasThread = messages.length > 0 || Boolean(pendingUserText) || Boolean(streaming);
  const showSendButton = Boolean(draft.trim()) || sending || Boolean(streaming);
  const voiceBtn = (
    <button type="button" onClick={toggleVoice} disabled={!hasScope || !token || busy} aria-label={listening ? "停止语音输入" : "开始语音输入"} title={listening ? "停止语音输入" : "语音输入"} className={cn(page ? "inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[#2b2b2d] text-white shadow-[0_2px_6px_rgba(17,17,18,0.16)] transition hover:bg-black disabled:cursor-not-allowed disabled:bg-black/[0.07] disabled:text-[var(--ink-tertiary)] disabled:shadow-none" : "ui-icon-btn h-8 w-8 disabled:cursor-not-allowed disabled:opacity-40", listening && "bg-rose-500 text-white hover:bg-rose-600")}>
      {listening ? <span className="h-2.5 w-2.5 rounded-[3px] bg-white" /> : <Mic className="h-4 w-4" strokeWidth={1.9} />}
    </button>
  );
  const sendOrStopBtn = streaming ? (
    <button type="button" onClick={handleStop} aria-label="停止生成" title="停止生成" className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--ink-primary)] text-white transition hover:opacity-85"><Square className="h-3 w-3 fill-current" /></button>
  ) : (
    <button type="submit" aria-label="发送问题" disabled={!hasScope || !token || busy || !draft.trim()} className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--brand)] text-white transition hover:opacity-90 disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[var(--ink-quaternary)]">
      {sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" strokeWidth={1.75} />}
    </button>
  );
  const statusAndActions = (m: ChatMessage) => (
    <>
      {m.status && STATUS_HINTS[m.status] && <p className={cn("mt-2 rounded-xl px-2.5 py-1.5 text-[11px]", STATUS_TONE_CLS[STATUS_HINTS[m.status].tone])}>{STATUS_HINTS[m.status].label}</p>}
      {m.status === "denied_consent" || m.content.includes("「我的助手」") ? onOpenAssistants && <Button size="xs" variant="primary-soft" className="mt-2" onClick={onOpenAssistants}>去我的助手确认权限</Button> : null}
      {m.status === "fallback_search" && !selectedAssistant.model_label && onOpenModelsAdmin && <Button size="xs" variant="outline" className="mt-2" onClick={onOpenModelsAdmin}>去配置公司模型池</Button>}
    </>
  );
  return (
    <div className={cn(embedded ? "flex h-full min-h-0 flex-col overflow-hidden bg-white" : "flex min-h-[620px] flex-col overflow-hidden bg-white lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]")}>
      {embedded && <header className="flex min-w-0 flex-wrap items-center gap-1 border-b border-black/[0.05] px-3 py-2">{controls}</header>}
      {page && hasThread && selectedScopeId && (
        <div className="mx-auto flex w-full max-w-[820px] shrink-0 items-center justify-between gap-3 px-4 pt-4 sm:px-[30px] sm:pt-[18px]">
          <div className="flex min-w-0 items-center gap-2">
            <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12.5px] font-semibold text-[#515154]"><AiMark className="h-3.5 w-3.5" />{selectedAssistant.name}</span>
            <span className="text-[#c7c7cc]">/</span>
            <span className="truncate text-[13px] font-semibold text-[var(--ink-primary)]">{activeSession?.title || "新对话"}</span>
          </div>
          <button type="button" onClick={startNewChat} aria-label="新对话" title="新对话" className="ui-icon-btn h-8 w-8 shrink-0"><SquarePen className="h-4 w-4" strokeWidth={1.75} /></button>
        </div>
      )}
      {error && <div role="alert" className="mx-4 mt-3 rounded-2xl border border-rose-100 bg-rose-50/80 px-3.5 py-2.5 text-xs text-rose-700 sm:mx-6">{error}</div>}
      <div ref={messageListRef} className={cn("min-h-0 flex-1 overflow-y-auto", embedded ? "px-3 py-4" : "px-4 py-4 sm:px-6")}>
        {!selectedScopeId ? (
          <EmptyState icon={BookOpen}>
            <p className="font-semibold text-[var(--ink-primary)]">还没有可用的知识范围</p>
            <p className="text-sm">当前账号没有可访问的知识库。获得空间访问权限后，就可以在这里提问。</p>
            {(discoverableDrawers.length > 0 || onCreateDrawer) && (
              <div className="mt-3 flex flex-wrap justify-center gap-2">
                {discoverableDrawers.slice(0, 4).map((drawer) => onApplyDrawer ? <Button key={drawer.id} size="sm" variant="primary-soft" onClick={() => onApplyDrawer(drawer)}>申请加入「{drawer.name}」</Button> : null)}
                {onCreateDrawer && <Button size="sm" variant="outline" onClick={onCreateDrawer}>新建协同空间</Button>}
              </div>
            )}
          </EmptyState>
        ) : loadingMsgs ? (
          <div className={cn("mx-auto space-y-2 py-4", page ? "max-w-[760px]" : "max-w-2xl")}><Skeleton className="h-10 w-2/3" /><Skeleton className="h-14 w-3/4" /></div>
        ) : !hasThread ? (
          page ? (
            <div className={cn("mx-auto flex w-full max-w-[820px] flex-col items-center justify-start px-2 pt-6 text-center transition-opacity duration-200 sm:pt-10", historyOpen && "pointer-events-none opacity-0")}>
              <span className="mb-3.5 flex h-[38px] w-[38px] items-center justify-center rounded-full bg-[var(--brand-soft)] text-[var(--brand)]"><AiMark className="h-[19px] w-[19px]" /></span>
              <h1 className="text-[26px] font-semibold tracking-[-0.03em] text-[var(--ink-primary)] sm:text-[30px] sm:leading-[1.3]">你想从知识库了解什么？</h1>
              <p className="mt-2 max-w-md text-sm text-[var(--ink-secondary)]">只基于你有权限的文件回答，并附上出处。</p>
              <div className="mt-6 flex flex-wrap items-center justify-center gap-2.5">
                {QUICK_QUESTIONS.map((q) => <button key={q} type="button" disabled={busy || !token} onClick={() => void handleSend(q)} className="inline-flex h-[34px] items-center rounded-full border border-black/[0.09] bg-white px-3.5 text-[13px] text-[#3a3a3c] shadow-[0_1px_2px_rgba(17,17,18,0.03)] transition hover:bg-black/[0.03] disabled:opacity-50">{q}</button>)}
              </div>
              <div className="mt-7 grid w-full max-w-[740px] grid-cols-1 gap-3 text-left sm:grid-cols-3" aria-label="零门槛起步卡">
                <button type="button" disabled={busy || !token} onClick={() => { setDraft("请帮我从公司知识库汇总："); composerRef.current?.focus(); }}
                  className="group rounded-2xl border border-black/[0.07] bg-[#fafafa] p-4 transition hover:border-[#0071e3]/30 hover:bg-white hover:shadow-[var(--shadow-card)] disabled:opacity-50">
                  <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-[#0071e3]/10 text-[#0071e3]"><BookOpen className="h-4 w-4" strokeWidth={1.75} /></span>
                  <p className="mt-3 text-[13.5px] font-semibold text-[#111112]">问公司知识库</p>
                  <p className="mt-1 text-xs leading-5 text-[#6e6e73]">直接查制度、案例与项目记录，每条结论都带权限内出处。</p>
                </button>
                <button type="button" disabled={busy || !token} onClick={() => { setDraft("请帮我把以下材料整理成结构化汇报提纲（含核心结论、数据要点与风险建议）：\n"); composerRef.current?.focus(); }}
                  className="group rounded-2xl border border-black/[0.07] bg-[#fafafa] p-4 transition hover:border-[#0071e3]/30 hover:bg-white hover:shadow-[var(--shadow-card)] disabled:opacity-50">
                  <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-emerald-500/10 text-emerald-700"><Sparkles className="h-4 w-4" strokeWidth={1.75} /></span>
                  <p className="mt-3 text-[13.5px] font-semibold text-[#111112]">丢份材料出报告</p>
                  <p className="mt-1 text-xs leading-5 text-[#6e6e73]">粘贴草稿或要点快速出稿，满意后一键保存到个人盘或项目。</p>
                </button>
                <button type="button" disabled={!onCreateDrawer} onClick={() => onCreateDrawer?.()}
                  className="group rounded-2xl border border-black/[0.07] bg-[#fafafa] p-4 transition hover:border-[#0071e3]/30 hover:bg-white hover:shadow-[var(--shadow-card)] disabled:opacity-50">
                  <span className="flex h-8 w-8 items-center justify-center rounded-xl bg-amber-500/10 text-amber-700"><Users className="h-4 w-4" strokeWidth={1.75} /></span>
                  <p className="mt-3 text-[13.5px] font-semibold text-[#111112]">发起协作项目</p>
                  <p className="mt-1 text-xs leading-5 text-[#6e6e73]">0 预占建项目、拉跨部门同事立目标，让 AI 与团队接力交付。</p>
                </button>
              </div>
            </div>
          ) : (
            <div className="mx-auto flex min-h-[300px] w-full max-w-2xl flex-col items-center justify-center py-4 text-center">
              <AiMark className="mb-4 h-6 w-6 text-[var(--ink-quaternary)]" />
              <h3 className="text-[21px] font-semibold tracking-tight text-[var(--ink-primary)]">你想从知识库了解什么？</h3>
              <p className="mt-2 max-w-md text-[13px] leading-6 text-[var(--ink-secondary)]">只基于你有权限的文件回答，并附上出处。</p>
              <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
                {QUICK_QUESTIONS.map((q) => <button key={q} type="button" disabled={busy || !token} onClick={() => void handleSend(q)} className="ui-pill h-8 px-3.5 text-xs disabled:opacity-50">{q}</button>)}
              </div>
            </div>
          )
        ) : page ? (
          <div className="mx-auto max-w-[760px] space-y-6">
            {messages.map((m) => m.role === "user" ? (
              <div key={m.id} className="ui-msg-in flex justify-end">
                <div className="max-w-[76%] whitespace-pre-wrap break-words rounded-[20px] rounded-br-[6px] bg-[#f3f4f5] px-4 py-2.5 text-[15px] leading-[1.6] text-[var(--ink-primary)]">{m.content}</div>
              </div>
            ) : (
              <div key={m.id} className="ui-msg-in flex items-start gap-3">
                <span className="mt-0.5 flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-[9px] bg-[var(--brand-soft)] text-[var(--brand)]"><AiMark className="h-[13px] w-[13px]" /></span>
                <div className="min-w-0 flex-1 pt-px text-[15px] leading-[1.78] text-[#1d1d1f]">
                  <p className="whitespace-pre-wrap break-words">{renderAnswerContent(m.content, m.citations)}</p>
                  {statusAndActions(m)}
                  {renderCitations(m.citations)}
                  {token && m.content.trim().length >= 40 && m.status !== "no_hits" && m.status !== "denied_consent" && (
                    <div className="mt-2.5 flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setSaveTarget({ content: m.content, title: activeSession?.title || "对话产物", messageId: m.id })}
                        className="inline-flex items-center gap-1 rounded-full border border-black/[0.08] bg-white px-2.5 py-1 text-[11.5px] font-medium text-[#3a3a3c] transition hover:border-[#0071e3]/35 hover:bg-[#0071e3]/5 hover:text-[#0062c4]"
                      >
                        <Save className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
                        保存到…
                      </button>
                      <button
                        type="button"
                        onClick={() => setWorkshopTarget({ content: m.content, title: activeSession?.title || "自建岗位技能" })}
                        className="inline-flex items-center gap-1 rounded-full border border-black/[0.08] bg-white px-2.5 py-1 text-[11.5px] font-medium text-[#3a3a3c] transition hover:border-[#0071e3]/35 hover:bg-[#0071e3]/5 hover:text-[#0062c4]"
                      >
                        <Sparkles className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
                        打包为技能
                      </button>
                    </div>
                  )}
                </div>
              </div>
            ))}
            {pendingUserText && (
              <>
                <div className="ui-msg-in flex justify-end"><div className="max-w-[76%] whitespace-pre-wrap break-words rounded-[20px] rounded-br-[6px] bg-[#f3f4f5] px-4 py-2.5 text-[15px] leading-[1.6] text-[var(--ink-primary)] opacity-85">{pendingUserText}</div></div>
                <div className="flex items-start gap-3"><span className="mt-0.5 flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-[9px] bg-[var(--brand-soft)] text-[var(--brand)]"><AiMark className="h-[13px] w-[13px]" /></span><div className="inline-flex items-center gap-2 pt-1 text-xs text-[var(--ink-secondary)]"><Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--brand)]" /> 正在检索授权资料并生成回复…</div></div>
              </>
            )}
            {streaming && (
              <div className="ui-msg-in flex items-start gap-3">
                <span className="mt-0.5 flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-[9px] bg-[var(--brand-soft)] text-[var(--brand)]"><AiMark className="h-[13px] w-[13px]" /></span>
                <div className="min-w-0 flex-1 pt-px text-[15px] leading-[1.78] text-[#1d1d1f]"><p className="whitespace-pre-wrap break-words">{streaming.full.slice(0, streaming.shown)}<span className="ui-typing-caret" aria-hidden="true" /></p></div>
              </div>
            )}
          </div>
        ) : (
          <div className="mx-auto max-w-2xl space-y-2.5">
            {messages.map((m) => (
              <div key={m.id} className={cn("ui-msg-in flex items-end gap-2", m.role === "user" ? "justify-end" : "justify-start")}>
                <div className={cn("max-w-[85%] text-sm", m.role === "user" ? "ui-bubble-user" : "ui-bubble-ai")}>
                  <p className="whitespace-pre-wrap break-words">{m.role === "assistant" ? renderAnswerContent(m.content, m.citations) : m.content}</p>
                  {m.role === "assistant" && statusAndActions(m)}
                  {m.role === "assistant" && renderCitations(m.citations)}
                </div>
              </div>
            ))}
            {pendingUserText && (
              <>
                <div className="ui-msg-in flex justify-end"><div className="ui-bubble-user max-w-[85%] text-sm opacity-85"><p className="whitespace-pre-wrap break-words">{pendingUserText}</p></div></div>
                <div className="flex justify-start"><div className="ui-bubble-ai inline-flex items-center gap-2 text-xs text-[var(--ink-secondary)]"><Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--brand)]" /> 正在检索授权资料并生成回复…</div></div>
              </>
            )}
            {streaming && (
              <div className="ui-msg-in flex justify-start">
                <div className="ui-bubble-ai max-w-[85%] text-sm"><p className="whitespace-pre-wrap break-words">{streaming.full.slice(0, streaming.shown)}<span className="ui-typing-caret" aria-hidden="true" /></p></div>
              </div>
            )}
          </div>
        )}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); void handleSend(); }} className={cn("bg-white", embedded ? "px-3 pb-3 pt-1" : "px-4 pb-5 pt-2 sm:px-6")}>
        {context && (
          <div className="mx-auto mb-2 flex w-full max-w-2xl items-center gap-2 rounded-full border border-black/[0.06] bg-[#fafafa] px-3 py-1.5 text-xs text-[var(--ink-secondary)]">
            <Link2 className="h-3.5 w-3.5 shrink-0 text-[var(--brand)]" aria-hidden="true" />
            <span className="min-w-0 flex-1 truncate">正在聊：<span className="font-medium text-[var(--ink-primary)]">{context.title}</span></span>
            {onClearContext && <button type="button" onClick={onClearContext} aria-label="清除引用条目" title="清除引用条目" className="ui-press rounded-full p-1 transition hover:bg-black/[0.06]"><span aria-hidden="true">×</span></button>}
          </div>
        )}
        {composerNotice && <p className="mx-auto mb-2 w-full max-w-2xl rounded-xl bg-amber-50 px-3 py-2 text-xs text-amber-800">{composerNotice}</p>}
        {page ? (
          <div className="relative mx-auto w-full max-w-2xl sm:max-w-[1320px]">
            {token && selectedScopeId && (
              <ChatHistoryPanel
                token={token}
                open={historyOpen}
                triggerRef={historyBtnRef}
                onClose={() => setHistoryOpen(false)}
                onSelectSession={(sessionId) => { setHistoryOpen(false); void openSessionById(sessionId); }}
                onNewChat={startNewChat}
                archivedSlot={archivedSlot}
                activeSessionTitle={activeSession?.title || null}
                onRenameActive={activeSession ? (title) => void updateSession(activeSession.id, { title }) : undefined}
                onArchiveActive={activeSession ? () => void updateSession(activeSession.id, { archived: true }) : undefined}
                onDeleteActive={activeSession ? () => void handleDeleteSession(activeSession.id) : undefined}
              />
            )}
            <div className={cn("ui-composer flex flex-col rounded-[28px] border border-black/[0.12] bg-white px-3 pb-2.5 pt-2 shadow-[0_1px_2px_rgba(17,17,18,0.04),0_20px_48px_-28px_rgba(17,17,18,0.28)] transition-[border-color,box-shadow] duration-200 focus-within:border-black/20 focus-within:[box-shadow:0_2px_10px_rgba(17,17,18,0.07),0_18px_44px_-30px_rgba(17,17,18,0.22)]", historyOpen && "border-[var(--brand)] [box-shadow:0_0_0_3px_rgba(0,113,227,0.12),0_18px_44px_-30px_rgba(17,17,18,0.25)]")}>
              {showSlashCompactHint && (
                <div className="mx-1.5 mt-1.5 flex items-center justify-between gap-2 rounded-xl border border-blue-100 bg-blue-50/70 px-3 py-1.5 text-xs text-blue-800">
                  <button type="button" onClick={() => { setDraft(""); void handleCompact(); }} className="flex min-w-0 flex-1 items-center gap-2 text-left hover:underline">
                    <code className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] font-semibold text-blue-700">/compact</code>
                    <span className="truncate">压缩较早对话上下文，保留最近轮次（也可输入 /compact 保留重点）</span>
                  </button>
                </div>
              )}
              <textarea ref={composerRef} rows={1} value={draft} disabled={!hasScope || !token || sending || compacting}
                onChange={(e) => { setDraft(e.target.value); if (composerNotice) setComposerNotice(null); }}
                onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void handleSend(); } }}
                placeholder={hasScope ? `给「${selectedAssistant.name}」发消息…` : "暂无可访问的知识库"} aria-label="输入问题" title={hasScope ? "Enter 发送，Shift + Enter 换行，输入 /compact 压缩上下文" : undefined}
                className="ui-composer-input max-h-40 min-h-[62px] w-full flex-1 resize-none px-2 pb-1.5 pt-2 text-[15px] leading-6 text-[var(--ink-primary)] placeholder:text-[var(--ink-quaternary)] disabled:cursor-not-allowed" />
              <div className="flex flex-wrap items-center gap-0.5 px-0.5 pt-1">
                <button type="button" onClick={startNewChat} aria-label="新对话" title="新对话" className="ui-icon-btn h-8 w-8 shrink-0 text-[#515154] disabled:opacity-40">
                  <Plus className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
                </button>
                <span className="mx-0.5 h-4 w-px shrink-0 bg-black/[0.08]" aria-hidden="true" />
                {pageControls}
                <ContextRingGauge usage={effectiveUsage} compacting={compacting} disabled={!activeSessionId || !token || sending || Boolean(streaming)} onCompact={() => void handleCompact()} />
                <div className="ml-auto flex shrink-0 items-center gap-1">{modelControl}{voiceBtn}{showSendButton ? sendOrStopBtn : null}</div>
              </div>
            </div>
          </div>
        ) : (
          <div className={cn("ui-composer mx-auto flex w-full max-w-2xl items-end gap-1.5 py-1.5 pl-4 pr-2 transition-[border-color,box-shadow] duration-200 focus-within:border-[var(--brand)] focus-within:[box-shadow:var(--focus-ring)]", listening && "border-[var(--brand)] [box-shadow:var(--focus-ring)]")}>
            <textarea ref={composerRef} rows={1} value={draft} disabled={!hasScope || !token || sending || compacting}
              onChange={(e) => { setDraft(e.target.value); if (composerNotice) setComposerNotice(null); }}
              onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); void handleSend(); } }}
              placeholder={hasScope ? "消息…（/compact 压缩上下文）" : "暂无可访问的知识库"} aria-label="输入问题" title={hasScope ? "Enter 发送，Shift + Enter 换行" : undefined}
              className="ui-composer-input min-h-[24px] max-h-40 flex-1 resize-none py-1.5 text-base leading-6 text-[var(--ink-primary)] placeholder:text-[var(--ink-tertiary)] disabled:cursor-not-allowed sm:text-sm" />
            <div className="flex shrink-0 items-center gap-1">
              <ContextRingGauge usage={effectiveUsage} compacting={compacting} disabled={!activeSessionId || !token || sending || Boolean(streaming)} onCompact={() => void handleCompact()} />
              {voiceBtn}{sendOrStopBtn}
            </div>
          </div>
        )}
      </form>
      {modelModalOpen && selectedAssistant.manageable && token && (
        <ChatAssistantModelModal token={token} assistant={selectedAssistant} onClose={() => setModelModalOpen(false)} onSaved={() => void loadAssistants()} onOpenModelsAdmin={onOpenModelsAdmin} />
      )}
      {saveTarget && token && (
        <SaveChatArtifactModal
          token={token}
          content={saveTarget.content}
          defaultTitle={saveTarget.title}
          sessionId={activeSessionId}
          messageId={saveTarget.messageId}
          accessibleDrawers={accessibleDrawers}
          onClose={() => setSaveTarget(null)}
          onSaved={(drawerId) => onOpenDrawer?.(drawerId)}
        />
      )}
      {workshopTarget && token && (
        <ChatSkillWorkshopModal
          token={token}
          initialName={workshopTarget.title}
          initialSopText={workshopTarget.content}
          onClose={() => setWorkshopTarget(null)}
        />
      )}
    </div>
  );
}
