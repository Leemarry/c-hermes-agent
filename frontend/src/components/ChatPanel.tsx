"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowUp, BookOpen, Bot, CalendarClock, Clock, Cpu, FileText, FolderOpen, List, Loader2, MessageSquare, Mic, Plus, Sparkles, Trash2, Users, X } from "lucide-react";
import { Badge, Button, Card, EmptyState, Skeleton, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentHubItem, ChatCitation, ChatMessage, ChatSession, Drawer } from "@/lib/types";
import { rolePreset } from "@/components/agentHubLogic";

interface ChatPanelProps {
  token?: string;
  agents?: AgentHubItem[];
  loading?: boolean;
  accessibleDrawers?: Drawer[];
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

const DOCK_TABS = [
  { key: "overview" as const, label: "概览", icon: List },
  { key: "schedule" as const, label: "定时", icon: CalendarClock },
  { key: "persona" as const, label: "人设", icon: FileText },
];
type SpeechRec = { lang: string; interimResults: boolean; continuous: boolean; start: () => void; stop: () => void; onresult: (e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void; onerror: () => void; onend: () => void };
function speechCtor() {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec };
  return w.SpeechRecognition || w.webkitSpeechRecognition || null;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function ChatPanel({ token, agents: agentsProp, loading: loadingProp = false, accessibleDrawers, onGoAssistants, onOpenDrawer }: ChatPanelProps) {
  const [agents, setAgents] = useState<AgentHubItem[]>(agentsProp || []);
  const [loading, setLoading] = useState(loadingProp);
  const [selectedId, setSelectedId] = useState<string | null>(agentsProp?.[0]?.mount_id || null);
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [pendingUserText, setPendingUserText] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [loadingMsgs, setLoadingMsgs] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lastModelLabel, setLastModelLabel] = useState<string | null>(null);
  const [attachments, setAttachments] = useState<File[]>([]);
  const [uploadDrawerId, setUploadDrawerId] = useState("");
  const [showPromptLib, setShowPromptLib] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);
  const [dockTab, setDockTab] = useState<"overview" | "schedule" | "persona">("overview");
  const [listening, setListening] = useState(false);
  const [composerNotice, setComposerNotice] = useState<string | null>(null);
  const messageListRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const speechRef = useRef<SpeechRec | null>(null);
  useEffect(() => () => speechRef.current?.stop(), []);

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

  const uploadDrawers = useMemo(
    () => (accessibleDrawers || []).filter((d) => d.status === "active"),
    [accessibleDrawers],
  );

  useEffect(() => {
    setUploadDrawerId((cur) =>
      cur && uploadDrawers.some((d) => d.id === cur)
        ? cur
        : uploadDrawers.find((d) => d.drawer_type === "personal")?.id || uploadDrawers[0]?.id || "",
    );
  }, [uploadDrawers]);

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
    const el = messageListRef.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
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

  const handlePickFiles = (event: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(event.target.files || []);
    if (picked.length > 0) {
      setAttachments((prev) => {
        const merged = [...prev];
        for (const file of picked) {
          if (merged.length >= 6) break;
          if (!merged.some((item) => item.name === file.name && item.size === file.size)) merged.push(file);
        }
        return merged;
      });
      setComposerNotice(null);
    }
    event.target.value = "";
  };

  const removeAttachment = (index: number) => {
    setAttachments((prev) => prev.filter((_, idx) => idx !== index));
  };

  const handleSend = async (rawText?: string) => {
    const content = (rawText ?? draft).trim();
    const pendingFiles = attachments;
    if (!token || !selectedId || sending || uploading) return;
    if (!content && pendingFiles.length === 0) return;
    if (pendingFiles.length > 0 && !uploadDrawerId) {
      setError("请先选择附件要上传到的目标抽屉，或确认你在该抽屉有上传权限");
      return;
    }
    setError(null);
    setComposerNotice(null);
    if (listening) { speechRef.current?.stop(); setListening(false); }
    setSending(true);
    setDraft("");
    const visibleText = content || "请阅读我刚上传的文档并总结重点。";
    setPendingUserText(visibleText);
    let uploadedCount = 0;
    try {
      let promptContent = visibleText;
      if (pendingFiles.length > 0) {
        setUploading(true);
        const targetDrawer = uploadDrawers.find((d) => d.id === uploadDrawerId);
        const uploadedNames: string[] = [];
        for (const file of pendingFiles) {
          await api.uploadAsset(token, uploadDrawerId, file, null, "对话附件上传");
          uploadedCount += 1;
          uploadedNames.push(file.name);
        }
        setAttachments([]);
        setUploading(false);
        promptContent = `${visibleText}\n\n【对话附件】已上传至抽屉「${targetDrawer?.name || "知识库"}」：${uploadedNames.join("、")}。请结合你有权限检索到的资料回答并标注来源。`;
      }
      let sid = activeSessionId;
      if (!sid) {
        const created = await api.createChatSession(token, selectedId, visibleText.slice(0, 28));
        setSessions((prev) => [created, ...prev]);
        setActiveSessionId(created.id);
        sid = created.id;
      }
      const res = await api.sendChatMessage(token, sid, promptContent);
      setMessages((prev) => [...prev, res.user_message, res.assistant_message]);
      setSessions((prev) =>
        prev.map((s) => (s.id === sid ? { ...s, title: res.session_title, updated_at: res.assistant_message.created_at } : s)),
      );
      setLastModelLabel(res.model_label);
    } catch (err) {
      if (uploadedCount === 0) {
        setDraft(content);
        setAttachments(pendingFiles);
      }
      setError(
        err instanceof Error
          ? err.message
          : uploadedCount > 0
            ? "附件已上传，但发送消息失败，请重试"
            : "发送消息失败，请稍后重试",
      );
    } finally {
      setUploading(false);
      setPendingUserText(null);
      setSending(false);
    }
  };

  const toggleVoice = () => {
    if (listening) {
      speechRef.current?.stop();
      setListening(false);
      return;
    }
    const Ctor = speechCtor();
    if (!Ctor) {
      setComposerNotice("当前浏览器不支持语音输入，请使用最新版 Chrome / Edge");
      return;
    }
    const rec = new Ctor();
    rec.lang = "zh-CN";
    rec.interimResults = true;
    rec.continuous = true;
    const base = draft;
    rec.onresult = (e) => {
      let text = "";
      for (let i = e.resultIndex; i < e.results.length; i += 1) text += e.results[i][0].transcript;
      setDraft((base ? `${base} ` : "") + text);
    };
    rec.onerror = () => {
      setListening(false);
      setComposerNotice("语音识别暂不可用，请检查麦克风权限后再试");
    };
    rec.onend = () => setListening(false);
    speechRef.current = rec;
    rec.start();
    setListening(true);
    setComposerNotice(null);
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
      <div className="flex min-h-[620px] gap-3 lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]">
        <Card className="hidden w-[250px] shrink-0 flex-col gap-3 p-3 lg:flex">
          <Skeleton className="h-8 w-32" /><Skeleton className="h-14 w-full rounded-xl" /><Skeleton className="h-14 w-full rounded-xl" />
          <Skeleton className="mt-auto h-20 w-full rounded-xl" />
        </Card>
        <Card className="flex min-h-0 flex-1 flex-col p-4 sm:p-5">
          <div className="flex items-center justify-between gap-3"><Skeleton className="h-8 w-48" /><Skeleton className="h-7 w-24 rounded-full" /></div>
          <div className="mt-4 flex-1 space-y-4"><Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" /><Skeleton className="h-24 w-4/5 rounded-2xl" /><Skeleton className="ml-auto h-10 w-1/2 rounded-2xl" /><Skeleton className="h-20 w-3/4 rounded-2xl" /></div>
          <Skeleton className="mt-4 h-24 w-full rounded-[26px]" />
        </Card>
      </div>
    );
  }

  const selectedModelLabel = lastModelLabel || (selectedAgent ? formatModelLabel(selectedAgent) : "跟随租户默认模型");
  const canUpload = Boolean(token && selectedAgent && !sending && !uploading);
  const sendDisabled = !selectedAgent || !token || sending || uploading || (!draft.trim() && attachments.length === 0);

return (
    <div className="relative flex min-h-[620px] gap-3 lg:h-[calc(100vh-2rem)] xl:h-[calc(100vh-2.5rem)]">
      <Card className={cn("flex min-h-0 shrink-0 flex-col overflow-hidden transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]", panelOpen ? "w-[250px] p-3 opacity-100" : "pointer-events-none w-0 border-0 p-0 opacity-0")}>
        <div className="flex min-h-0 w-[250px] flex-1 flex-col gap-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><Bot className="h-4 w-4 text-blue-600" />选择助手</h3>
            {onGoAssistants && <Button variant="ghost" size="sm" onClick={onGoAssistants}>管理</Button>}
          </div>
          {agents.length === 0 ? (
            <EmptyState icon={Bot}>
              <p className="font-semibold text-slate-700">还没有可用助手</p>
              <p className="text-sm text-slate-500">先在「我的助手」通过 3 步向导创建一个助手并确认授权，即可在这里直接对话。</p>
              {onGoAssistants && <Button className="mt-2" size="sm" onClick={onGoAssistants}>去创建助手</Button>}
            </EmptyState>
          ) : (
            <div className="max-h-56 space-y-1.5 overflow-y-auto pr-0.5">
              {agents.map((agent) => {
                const preset = rolePreset(agent.persona?.role_preset || "default");
                const active = agent.mount_id === selectedId;
                return (
                  <button key={agent.mount_id} type="button" onClick={() => setSelectedId(agent.mount_id)} className={cn("w-full rounded-xl border p-2.5 text-left transition", active ? "border-blue-300 bg-blue-50/70" : "border-slate-200 bg-white hover:bg-slate-50")}>
                    <div className="flex items-center justify-between gap-2"><span className="truncate text-sm font-semibold text-slate-900">{agent.name}</span><Badge tone={agent.status === "active" ? "green" : "gray"}>{agent.status === "active" ? "可用" : "停用"}</Badge></div>
                    <p className="mt-0.5 truncate text-[11px] text-slate-500">{preset?.label || "自定义"} · {formatModelLabel(agent)}</p>
                  </button>
                );
              })}
            </div>
          )}
          {selectedAgent && (
            <div className="flex min-h-0 flex-1 flex-col border-t border-slate-100 pt-3">
              <div className="mb-2 flex items-center justify-between"><span className="text-xs font-semibold text-slate-500">历史对话</span><Button variant="ghost" size="sm" onClick={() => void handleNewSession()}><Plus className="h-3.5 w-3.5" /> 新建</Button></div>
              <div className="min-h-0 flex-1 space-y-1 overflow-y-auto pr-0.5">
                {sessions.length === 0 ? <p className="px-2 py-2 text-xs text-slate-400">发送第一条消息即可自动创建对话。</p> : sessions.map((s) => (
                  <div key={s.id} className={cn("group flex items-center justify-between gap-1 rounded-lg px-2 py-1.5 text-xs transition", s.id === activeSessionId ? "bg-slate-100 font-semibold text-slate-900" : "text-slate-600 hover:bg-slate-50")}>
                    <button type="button" className="flex-1 truncate text-left" onClick={() => setActiveSessionId(s.id)}>{s.title}</button>
                    <button type="button" aria-label="删除对话" onClick={() => void handleDeleteSession(s.id)} className="rounded p-0.5 text-slate-400 opacity-0 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100"><Trash2 className="h-3 w-3" /></button>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="mt-auto rounded-xl border border-dashed border-slate-200 bg-slate-50 p-3">
            <div className="flex items-center justify-between gap-2"><span className="flex items-center gap-1.5 text-xs font-semibold text-slate-600"><Users className="h-3.5 w-3.5" /> Agent 群聊</span><Badge tone="gray">二期预留</Badge></div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-500">多角色同房间协作将在二期开放；当前支持一对一受权限管控的站内单聊。</p>
          </div>
        </div>
      </Card>

      <Card className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden p-0">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-3 py-2.5 sm:px-4">
          <div className="flex min-w-0 items-center gap-2">
            <button type="button" onClick={() => setPanelOpen((v) => !v)} aria-expanded={panelOpen} title={panelOpen ? "收起助手与会话" : "展开助手与会话"} className={cn("ui-press inline-flex h-8 shrink-0 items-center gap-1.5 rounded-xl border px-2.5 text-xs font-semibold transition", panelOpen ? "border-blue-200 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50 hover:text-slate-900")}><MessageSquare className="h-3.5 w-3.5" /> 聊天</button>
            <div className="min-w-0"><h2 className="truncate text-sm font-semibold tracking-tight text-slate-900">{selectedAgent ? `已选择【${selectedAgent.name}】` : "站内对话"}</h2></div>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            {(lastModelLabel || selectedAgent) && <Badge tone="blue" className="hidden sm:inline-flex">{lastModelLabel || (selectedAgent ? formatModelLabel(selectedAgent) : "")}</Badge>}
            {selectedAgent && (
              <button type="button" onClick={() => setAssistantOpen((v) => !v)} aria-expanded={assistantOpen} title="助手档案与配置" className={cn("ui-press inline-flex h-8 items-center gap-1.5 rounded-xl border px-2.5 text-xs font-semibold transition-all duration-200", assistantOpen ? "border-blue-200 bg-blue-50 text-blue-700" : "border-slate-200 bg-white text-slate-600 hover:border-blue-200 hover:bg-slate-50")}>
                <span className="flex h-4 w-4 items-center justify-center rounded-full bg-gradient-to-br from-blue-500 to-indigo-500 text-[9px] font-bold text-white">{selectedAgent.name.slice(0, 1)}</span><span className="hidden sm:inline">助手</span>
              </button>
            )}
          </div>
        </div>

        {error && <div role="alert" className="mx-4 mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700 sm:mx-5">{error}</div>}

        <div ref={messageListRef} className="min-h-0 flex-1 overflow-y-auto px-4 py-5 sm:px-6">
          {loadingMsgs ? (
            <div className="space-y-2 py-4"><Skeleton className="h-10 w-2/3" /><Skeleton className="h-14 w-3/4" /></div>
          ) : messages.length === 0 && !pendingUserText ? (
            <div className="mx-auto flex min-h-[300px] w-full max-w-2xl flex-col justify-center py-4">
              <div className="flex items-start gap-3">
                <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-600 to-indigo-600 text-white shadow-lg shadow-blue-500/20"><Bot className="h-6 w-6" /></span>
                <div className="min-w-0"><p className="text-[11px] font-semibold uppercase tracking-widest text-blue-600">Knowledge Copilot</p><h3 className="mt-1 text-xl font-bold tracking-tight text-slate-900 sm:text-2xl">{selectedAgent ? `你好，我是${selectedAgent.name}，今天想一起做些什么？` : "请先选择或创建一个助手"}</h3></div>
              </div>
              <p className="mt-3 text-sm leading-6 text-slate-500">可以直接提问、上传文档，回答会自动附上抽屉文件与 LLM Wiki 引用卡片，点击即可溯源查看。</p>
              {selectedAgent && (
                <div className="mt-7">
                  <p className="flex items-center gap-1.5 text-xs font-semibold text-slate-500"><Sparkles className="h-3.5 w-3.5 text-amber-500" /> 不知道做什么，试试最佳实践案例</p>
                  <div className="mt-2.5 space-y-1.5">
                    {QUICK_PROMPTS.map((q) => (
                      <button key={q} type="button" disabled={sending || !token} onClick={() => void handleSend(q)} className="group flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-sm text-slate-700 transition hover:bg-slate-50 hover:text-blue-700 disabled:opacity-50"><Sparkles className="h-4 w-4 shrink-0 text-rose-400" /><span>{q}</span></button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {messages.map((m) => (
                <div key={m.id} className={cn("ui-msg-in flex items-start", m.role === "user" ? "justify-end" : "justify-start")}>
                  {m.role === "assistant" && <span className="mr-2 mt-0.5 hidden h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-blue-50 text-blue-600 sm:flex"><Bot className="h-4 w-4" /></span>}
                  <div className={cn("max-w-[80%] rounded-[20px] px-4 py-2.5 text-[14px] leading-6", m.role === "user" ? "rounded-br-md bg-[#E7F1E8] text-slate-900" : "rounded-bl-md bg-slate-100/90 text-slate-800")}>
                    <p className="whitespace-pre-wrap break-words">{m.content}</p>
                    {m.role === "assistant" && renderCitations(m.citations)}
                  </div>
                </div>
              ))}
              {pendingUserText && (
                <>
                  <div className="ui-msg-in flex justify-end"><div className="max-w-[85%] rounded-2xl rounded-br-md bg-blue-600 px-3.5 py-2.5 text-sm text-white opacity-90"><p className="whitespace-pre-wrap break-words">{pendingUserText}</p></div></div>
                  <div className="ui-msg-in flex justify-start"><div className="inline-flex items-center gap-2 rounded-2xl rounded-bl-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs text-slate-500"><Loader2 className="h-3.5 w-3.5 animate-spin text-blue-500" />{uploading ? "正在上传文档到抽屉…" : "正在检索授权资料并生成回复…"}</div></div>
                </>
              )}
            </div>
          )}
        </div>

        <form onSubmit={(e) => { e.preventDefault(); void handleSend(); }} className="border-t border-slate-100 bg-white px-4 pb-4 pt-3 sm:px-5">
          {composerNotice && <div className="mb-2 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800"><Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" /><span>{composerNotice}</span></div>}
          <div className={cn("rounded-[24px] border bg-white p-2.5 transition-[border-color,box-shadow] duration-200", listening ? "border-blue-400 shadow-[0_0_0_3px_rgba(37,99,235,0.1)]" : "border-slate-200/80 shadow-[0_6px_24px_-16px_rgba(15,23,42,0.18)] focus-within:border-blue-500 focus-within:shadow-[0_0_0_3px_rgba(37,99,235,0.08)]")}>
            {attachments.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-1.5 px-1 pt-1">
                {attachments.map((file, idx) => (
                  <span key={`${file.name}-${file.size}-${idx}`} className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 py-1 pl-2.5 pr-1.5 text-xs text-slate-700">
                    <FileText className="h-3.5 w-3.5 shrink-0 text-blue-500" /><span className="max-w-[180px] truncate">{file.name}</span><span className="shrink-0 text-[10px] text-slate-400">{formatFileSize(file.size)}</span>
                    <button type="button" aria-label={`移除 ${file.name}`} disabled={sending} onClick={() => removeAttachment(idx)} className="rounded-full p-0.5 text-slate-400 transition hover:bg-slate-200 hover:text-slate-700 disabled:opacity-50"><X className="h-3 w-3" /></button>
                  </span>
                ))}
              </div>
            )}
            {attachments.length > 0 && (
              <div className="mb-2 flex flex-wrap items-center gap-2 rounded-xl bg-slate-50 px-2.5 py-2 text-xs text-slate-500">
                <FolderOpen className="h-3.5 w-3.5 shrink-0 text-blue-500" /><span className="shrink-0">上传到</span>
                {uploadDrawers.length > 0 ? (
                  <select value={uploadDrawerId} disabled={sending} onChange={(e) => setUploadDrawerId(e.target.value)} className="min-w-0 max-w-[220px] flex-1 rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs text-slate-700 outline-none focus:border-blue-400 disabled:opacity-60">{uploadDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
                ) : <span className="text-rose-600">暂无可上传的抽屉，请先申请上传权限</span>}
                <span className="hidden text-[11px] text-slate-400 sm:inline">发送后自动入库并编译索引</span>
              </div>
            )}
            <textarea rows={2} value={draft} disabled={!selectedAgent || !token || sending}
              onChange={(e) => { setDraft(e.target.value); if (composerNotice) setComposerNotice(null); }}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void handleSend(); } }}
              placeholder={selectedAgent ? `向「${selectedAgent.name}」提问，或点击 + 上传文档…` : "请先在左侧选择助手"}
              className="min-h-[56px] w-full resize-none border-0 bg-transparent px-2 py-1 text-sm leading-6 text-slate-900 placeholder:text-slate-400 focus:outline-none disabled:cursor-not-allowed" />
            {showPromptLib && (
              <div className="mb-2 flex flex-wrap gap-1.5 border-t border-slate-100 px-1 pt-2">
                {QUICK_PROMPTS.map((q) => <button key={q} type="button" onClick={() => { setDraft(q); setShowPromptLib(false); }} className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-[11px] text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700">{q}</button>)}
              </div>
            )}
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <input ref={fileInputRef} type="file" multiple accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.md,.csv,.json" className="hidden" onChange={handlePickFiles} />
                <button type="button" aria-label="上传文档" title="上传文档" disabled={!canUpload} onClick={() => fileInputRef.current?.click()} className="ui-press flex h-8 w-8 items-center justify-center rounded-full border border-slate-200 bg-white text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-600 disabled:cursor-not-allowed disabled:opacity-45"><Plus className="h-4 w-4" /></button>
                <button type="button" disabled={!selectedAgent || !token} onClick={() => { setShowPromptLib((v) => !v); setComposerNotice(null); }} className="inline-flex h-8 items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700 disabled:opacity-45"><Sparkles className="h-3.5 w-3.5 text-amber-500" /> 指令库</button>
                <button type="button" onClick={() => { setShowPromptLib(false); setComposerNotice((cur) => (cur ? null : "定时任务入口已预留：后续将按当前助手保存定时规则、执行频率与配置路径。")); }} className="inline-flex h-8 items-center gap-1.5 rounded-full border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700"><Clock className="h-3.5 w-3.5 text-sky-500" /> 定时任务</button>
              </div>
              <div className="ml-auto flex items-center gap-1.5">
                <button type="button" onClick={onGoAssistants} disabled={!onGoAssistants} title="前往我的助手查看或切换模型" className="hidden h-8 max-w-[180px] items-center gap-1.5 rounded-full border border-slate-200/80 bg-white px-2.5 text-xs text-slate-600 transition hover:border-blue-300 hover:text-blue-700 disabled:cursor-default sm:inline-flex"><Cpu className="h-3.5 w-3.5 shrink-0 text-violet-500" /><span className="truncate">{selectedAgent ? selectedModelLabel : "选择模型"}</span></button>
                <button type="button" onClick={toggleVoice} disabled={!selectedAgent || !token || sending} aria-label={listening ? "停止语音输入" : "开始语音输入"} title={listening ? "停止语音输入" : "语音输入（使用浏览器麦克风）"} className={cn("ui-press flex h-8 w-8 shrink-0 items-center justify-center rounded-full border transition-all duration-200 disabled:cursor-not-allowed disabled:opacity-45", listening ? "border-rose-300 bg-rose-50 text-rose-600 shadow-[0_0_0_4px_rgba(244,63,94,0.12)]" : "border-slate-200 bg-white text-slate-500 hover:border-blue-400 hover:bg-blue-50 hover:text-blue-600")}>{listening ? <span className="h-2.5 w-2.5 rounded-[3px] bg-rose-500" /> : <Mic className="h-4 w-4" />}</button>
                <button type="submit" aria-label="发送消息" disabled={sendDisabled} className="ui-press flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-blue-600 text-white shadow-sm shadow-blue-500/25 transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-400 disabled:shadow-none">{sending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowUp className="h-4 w-4" />}</button>
              </div>
            </div>
          </div>
          <p className="mt-2 text-center text-[10px] text-slate-400">Enter 发送 · Shift + Enter 换行 · Agent 回复取决于所选模型，请注意甄别{attachments.length > 0 ? ` · 已添加 ${attachments.length} 个文档` : ""}</p>
        </form>
      </Card>

      {assistantOpen && selectedAgent && (
        <aside className="ui-dock-in absolute inset-y-0 right-0 z-30 flex w-[300px] max-w-[88%] flex-col overflow-y-auto rounded-[20px] border border-slate-200/90 bg-white p-4 shadow-[0_24px_70px_-28px_rgba(15,23,42,0.45)]" aria-label="助手档案">
          <div className="flex items-center justify-between"><span className="text-xs font-semibold text-slate-500">助手档案</span><button type="button" onClick={() => setAssistantOpen(false)} aria-label="关闭助手档案" className="ui-press flex h-7 w-7 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"><X className="h-4 w-4" /></button></div>
          <div className="mt-4 flex flex-col items-center text-center">
            <span className="flex h-16 w-16 items-center justify-center rounded-full border border-slate-200 bg-gradient-to-br from-blue-50 to-indigo-50 text-xl font-bold text-blue-600 shadow-inner">{selectedAgent.name.slice(0, 1)}</span>
            <h3 className="mt-2.5 text-base font-bold text-slate-900">{selectedAgent.name}</h3>
            <p className="mt-1 flex items-center gap-1.5 text-[11px] text-slate-500"><span className={cn("h-2 w-2 rounded-full", selectedAgent.status === "active" ? "bg-emerald-500" : "bg-slate-300")} />{selectedAgent.status === "active" ? "运行中 · 已连接" : "已停用"} · {selectedAgent.runtime_type === "hermes" ? "Hermes" : selectedAgent.runtime_type === "muse" ? "Muse" : "自研运行时"}</p>
          </div>
          <div className="mt-4 flex rounded-2xl bg-slate-100/80 p-1">
            {DOCK_TABS.map(({ key, label, icon: Icon }) => <button key={key} type="button" onClick={() => setDockTab(key)} aria-pressed={dockTab === key} className={cn("flex flex-1 items-center justify-center gap-1 rounded-xl py-1.5 text-[11px] font-semibold transition-all duration-200", dockTab === key ? "bg-white text-slate-900 shadow-sm" : "text-slate-500 hover:text-slate-800")}><Icon className="h-3.5 w-3.5" />{label}</button>)}
          </div>
          {dockTab === "overview" && (
            <div className="mt-4 space-y-3 text-xs">
              <div className="grid grid-cols-2 gap-2">
                <button type="button" onClick={() => setDockTab("persona")} className="ui-press flex h-24 flex-col justify-between rounded-2xl bg-rose-500 p-3 text-left text-white shadow-sm transition hover:brightness-105">
                  <span className="text-sm font-semibold">人设</span>
                  <span className="truncate text-[10px] text-white/80">{rolePreset(selectedAgent.persona?.role_preset || "default")?.label || "自定义"}</span>
                </button>
                <button type="button" onClick={() => setDockTab("schedule")} className="ui-press flex h-24 flex-col justify-between rounded-2xl bg-indigo-700 p-3 text-left text-white shadow-sm transition hover:brightness-105">
                  <span className="text-sm font-semibold">记忆与定时</span>
                  <span className="truncate text-[10px] text-white/80">{(selectedAgent.skills || []).length} 项技能</span>
                </button>
              </div>
              <div className="space-y-2 rounded-2xl bg-slate-50/80 p-3">
                <div className="flex items-center justify-between gap-2"><span className="text-slate-400">模型</span><span className="max-w-[160px] truncate font-medium text-slate-700">{selectedModelLabel}</span></div>
                <div className="flex items-center justify-between"><span className="text-slate-400">授权范围</span><span className="font-medium text-slate-700">{(selectedAgent.allowed_scopes_json || []).length} 项</span></div>
              </div>
              {(selectedAgent.allowed_scopes_json || []).length > 0 && (
                <div className="flex flex-wrap gap-1.5">{selectedAgent.allowed_scopes_json.slice(0, 6).map((scope) => <span key={scope} className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-medium text-slate-600">{scope}</span>)}</div>
              )}
              {onGoAssistants && <button type="button" onClick={onGoAssistants} className="ui-press w-full rounded-full bg-slate-100 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-200/80">编辑助手</button>}
            </div>
          )}
          {dockTab === "schedule" && (
            <div className="mt-4 space-y-2.5 text-xs">
              <div className="rounded-2xl border border-slate-100 bg-slate-50/70 p-3"><p className="flex items-center gap-1.5 font-semibold text-slate-800"><CalendarClock className="h-4 w-4 text-blue-500" />定时任务 · 入口已预留</p><p className="mt-1.5 leading-relaxed text-slate-500">定时任务将在下一阶段通过统一转换器读取助手真实引擎规则，当前群播报节流请在「管理后台 → 通道与日志」设置。</p><code className="mt-2 block rounded-lg bg-white px-2.5 py-1.5 font-mono text-[10px] text-slate-500">agents/{selectedAgent.mount_id}/schedules.json</code></div>
              <div className="rounded-2xl border border-dashed border-slate-200 py-7 text-center text-slate-400">暂无定时任务</div>
            </div>
          )}
          {dockTab === "persona" && (
            <div className="mt-4 space-y-3 text-xs">
              <div className="rounded-2xl border border-slate-100 bg-slate-50/70 p-3"><p className="font-semibold text-slate-800">AGENTS.md · 人设与记忆</p><p className="mt-1.5 leading-relaxed text-slate-500">每个助手独立维护一份 Markdown 规则与记忆，后续可在 Web 或通过助手直接编辑。</p><code className="mt-2 block rounded-lg bg-white px-2.5 py-1.5 font-mono text-[10px] text-slate-500">agents/{selectedAgent.mount_id}/AGENTS.md</code></div>
              <div className="rounded-2xl border border-slate-100 p-3"><p className="text-[11px] font-semibold text-slate-500">当前系统提示词</p><p className="mt-1.5 max-h-28 overflow-y-auto whitespace-pre-wrap leading-relaxed text-slate-600">{selectedAgent.persona?.system_prompt || "尚未设置，可在「我的助手」中编辑角色预设与人设提示词。"}</p></div>
            </div>
          )}
        </aside>
      )}
    </div>
  );
}
