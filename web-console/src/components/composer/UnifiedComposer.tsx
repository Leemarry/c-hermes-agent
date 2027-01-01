"use client";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowUp, Check, ChevronDown, Cloud, Cpu, FolderOpen, Laptop, Loader2, Mic, Paperclip, Scissors, ShieldCheck, Wrench, X } from "lucide-react";
import { InfoTip, MenuSelect, cn } from "@/components/ui";
import { cancelInboxItem, enqueueInboxItem, listInbox, promoteInboxItem, updateInboxMode, type InboxItem } from "@/lib/space-chat-api";
import { FloatingVoiceCapsule } from "./FloatingVoiceCapsule";
import { ScreenshotCropModal } from "./ScreenshotCropModal";
import {
  StructuredComposerInput,
  type StructuredComposerInputHandle,
} from "./StructuredComposerInput";
import {
  DEFAULT_SLASH_COMMANDS,
  EMPTY_COMPOSER_VALUE,
  assistantCandidate,
  valueFromPlainText,
  type ComposerCandidate,
  type ComposerInputValue,
} from "./structuredComposerLogic";
import {
  DEFAULT_PERMISSION_TIER,
  DEFAULT_RUNTIME_ENV,
  PERMISSION_TIERS,
  buildComposerSendPayload,
  formatConsumptionLine,
  getRuntimeEnvs,
  isDesktopLocalAvailable,
  makeLocalQueueItem,
  nextQueueMode,
  permissionTierOption,
  promoteQueuedItem,
  queueCountLabel,
  removeQueuedItem,
  resolveOptionId,
  runtimeEnvOption,
  setQueuedItemMode,
  toggleSkill,
  visibleQueue,
  type ComposerConsumption,
  type ComposerSendPayload,
  type PermissionTierId,
  type RuntimeEnvId,
} from "./composerLogic";

export interface ComposerSpaceOption {
  id: string;
  name: string;
  hint?: string;
}
export interface ComposerModelOption {
  id: string;
  label: string;
  hint?: string;
}
export interface ComposerSkillOption {
  id: string;
  name: string;
  hint?: string;
}

export interface UnifiedComposerProps {
  /** 空间选择（协作空间 / 自己的空间）。 */
  spaces: ComposerSpaceOption[];
  spaceId?: string;
  onSpaceChange?: (id: string) => void;
  runtimeEnv?: RuntimeEnvId;
  permissionTier?: PermissionTierId;
  onPermissionChange?: (id: PermissionTierId) => void;
  skills?: ComposerSkillOption[];
  selectedSkillIds?: string[];
  onSkillsChange?: (ids: string[]) => void;
  /** 额外 @ 提及候选（成员 / 文件等）；组件始终内置 @助手。 */
  mentionCandidates?: ComposerCandidate[];
  /** 额外 / 命令候选；组件内置协作命令，并把 skills 作为 / 技能候选。 */
  commandCandidates?: ComposerCandidate[];
  models: ComposerModelOption[];
  modelId?: string;
  onModelChange?: (id: string) => void;
  /** 顶部消耗显示：tokens 与预估费用。 */
  consumption?: ComposerConsumption | null;
  listening?: boolean;
  onToggleVoice?: () => void;
  speechSupported?: boolean;
  value?: string;
  onChange?: (value: string) => void;
  /** 结构化输入变更：text + mentions + commands + invokesAssistant，发送时也会随负载带出。 */
  onStructuredChange?: (value: ComposerInputValue) => void;
  /** 当前是否有运行中的任务：为 true 时发送默认进入待发送队列（排队）。 */
  running?: boolean;
  sending?: boolean;
  placeholder?: string;
  /** 受控待发送队列（来自 harness run_inbox）；不传时组件内部维护。 */
  queue?: InboxItem[];
  runId?: string | null;
  token?: string;
  harnessBase?: string;
  onEnqueue?: (content: string, mode?: "queue" | "steer") => Promise<InboxItem | null | void> | InboxItem | null | void;
  onCancelQueued?: (id: string) => Promise<void> | void;
  onPromoteQueued?: (id: string) => Promise<void> | void;
  onToggleQueuedMode?: (id: string, mode: "queue" | "steer") => Promise<void> | void;
  onRuntimeEnvChange?: (env: RuntimeEnvId) => void;
  onPickLocalFolder?: () => Promise<string | null> | string | null;
  localFolderPath?: string | null;
  onAttachScreenshot?: (file: File) => Promise<void> | void;
  onSend?: (payload: ComposerSendPayload) => Promise<void> | void;
  onAttachFile?: () => void;
  className?: string;
}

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
  const browser = window as unknown as { SpeechRecognition?: new () => SpeechRec; webkitSpeechRecognition?: new () => SpeechRec };
  return browser.SpeechRecognition || browser.webkitSpeechRecognition || null;
}

/**
 * Web 版统一超级输入框：空间选择 · 运行环境（默认云电脑，本地电脑为桌面端只读禁用说明位）·
 * 权限档位 · 技能多选 · 模型选择 · 语音按钮 · 顶部消耗显示 · 待发送队列（默认排队，可 × 撤回 / 追加到本次）。
 */
export function UnifiedComposer({
  spaces,
  spaceId,
  onSpaceChange,
  runtimeEnv,
  permissionTier,
  onPermissionChange,
  skills,
  selectedSkillIds,
  onSkillsChange,
  mentionCandidates,
  commandCandidates,
  models,
  modelId,
  onModelChange,
  consumption,
  listening,
  onToggleVoice,
  speechSupported,
  value,
  onChange,
  onStructuredChange,
  running = false,
  sending = false,
  placeholder = "说说你想让 AI 做什么…",
  queue,
  runId,
  token,
  harnessBase = "",
  onEnqueue,
  onCancelQueued,
  onPromoteQueued,
  onToggleQueuedMode,
  onRuntimeEnvChange,
  onPickLocalFolder,
  localFolderPath = null,
  onAttachScreenshot,
  onSend,
  onAttachFile,
  className,
}: UnifiedComposerProps) {
  const [innerSpaceId, setInnerSpaceId] = useState(spaceId ?? spaces[0]?.id ?? "");
  const [innerModelId, setInnerModelId] = useState(modelId ?? models[0]?.id ?? "");
  const [innerEnv, setInnerEnv] = useState<RuntimeEnvId>(runtimeEnv ?? DEFAULT_RUNTIME_ENV);
  const [desktopLocalReady, setDesktopLocalReady] = useState(false);
  const [innerLocalFolder, setInnerLocalFolder] = useState<string | null>(null);
  const [innerTier, setInnerTier] = useState<PermissionTierId>(permissionTier ?? DEFAULT_PERMISSION_TIER);
  const [innerSkills, setInnerSkills] = useState<string[]>(selectedSkillIds ?? []);
  const [innerDraft, setInnerDraft] = useState("");
  const [innerQueue, setInnerQueue] = useState<InboxItem[]>(() => queue || []);
  const [innerListening, setInnerListening] = useState(false);
  const [voiceMuted, setVoiceMuted] = useState(false);
  const [voiceElapsed, setVoiceElapsed] = useState(0);
  const [voiceTranscript, setVoiceTranscript] = useState("");
  const [cropOpen, setCropOpen] = useState(false);
  const [attachedShot, setAttachedShot] = useState<{ name: string; previewUrl: string } | null>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [skillMenuOpen, setSkillMenuOpen] = useState(false);
  const [skillMenuPos, setSkillMenuPos] = useState<{ left: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const skillBtnRef = useRef<HTMLButtonElement | null>(null);
  const skillPopRef = useRef<HTMLDivElement | null>(null);
  const speechRef = useRef<SpeechRec | null>(null);
  const voiceMutedRef = useRef(false);
  const queueSeqRef = useRef(0);

  const activeSpaceId = resolveOptionId(spaceId, innerSpaceId, spaces);
  const activeModelId = resolveOptionId(modelId, innerModelId, models);
  const activeEnv = runtimeEnv ?? innerEnv;
  const activeLocalFolder = localFolderPath ?? innerLocalFolder;
  const activeTier = permissionTier ?? innerTier;
  const activeSkills = selectedSkillIds ?? innerSkills;
  const draft = value ?? innerDraft;
  // 语音听写异步回调里要读最新草稿，避免闭包拿到旧值把用户刚打的字覆盖掉。
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const nextLocalQueueItem = (content: string) => {
    queueSeqRef.current += 1;
    return makeLocalQueueItem(content, queueSeqRef.current, Date.now()) as InboxItem;
  };
  const items = queue ?? innerQueue;
  const isListening = listening ?? innerListening;
  const queuedItems = visibleQueue(items);
  const envOption = runtimeEnvOption(activeEnv);
  const consumptionLine = formatConsumptionLine(consumption);
  const working = Boolean(sending) || busyKey !== null;
  const structuredRef = useRef<StructuredComposerInputHandle | null>(null);
  const structuredValueRef = useRef<ComposerInputValue>(valueFromPlainText(value ?? ""));
  const structuredCandidates = useMemo<ComposerCandidate[]>(() => {
    const list: ComposerCandidate[] = [];
    const seen = new Set<string>();
    const add = (candidate: ComposerCandidate | null | undefined) => {
      if (!candidate?.id || !candidate.trigger) return;
      const key = `${candidate.trigger}:${candidate.kind}:${candidate.id}`;
      if (seen.has(key)) return;
      seen.add(key);
      list.push(candidate);
    };
    const customAssistant = (mentionCandidates || []).find(
      (candidate) => candidate.trigger === "@" && candidate.kind === "assistant",
    );
    add(customAssistant || assistantCandidate());
    for (const candidate of mentionCandidates || []) add(candidate);
    for (const command of DEFAULT_SLASH_COMMANDS) add(command);
    for (const candidate of commandCandidates || []) add(candidate);
    for (const skill of skills || []) {
      if (!skill?.id || !skill?.name) continue;
      add({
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
  }, [mentionCandidates, commandCandidates, skills]);

  const setDraft = useCallback(
    (next: string) => {
      if (value === undefined) setInnerDraft(next);
      onChange?.(next);
    },
    [value, onChange],
  );

  const handleStructuredChange = (next: ComposerInputValue) => {
    structuredValueRef.current = next;
    setDraft(next.text);
    if (notice) setNotice(null);
    onStructuredChange?.(next);
  };

  const changeSkills = (next: string[]) => {
    if (selectedSkillIds === undefined) setInnerSkills(next);
    onSkillsChange?.(next);
  };

  useEffect(() => {
    setMounted(true);
    setDesktopLocalReady(isDesktopLocalAvailable());
  }, []);
  useEffect(() => () => { speechRef.current?.stop(); speechRef.current = null; }, []);
  useEffect(() => () => { if (attachedShot?.previewUrl) URL.revokeObjectURL(attachedShot.previewUrl); }, [attachedShot]);
  useEffect(() => {
    if (!isListening || voiceMuted) return;
    const timer = window.setInterval(() => setVoiceElapsed((s) => s + 1), 1000);
    return () => window.clearInterval(timer);
  }, [isListening, voiceMuted]);

  // 未受控且带 token / runId 时：挂载或切换 run 后从 Harness 拉回已有待发送队列（页面刷新不丢队列）。
  useEffect(() => {
    if (queue !== undefined || !token || !runId) return;
    let cancelled = false;
    listInbox(token, runId, harnessBase)
      .then((items) => {
        if (cancelled) return;
        setInnerQueue((prev) => {
          const serverIds = new Set(items.map((item) => item.id));
          return [...items, ...prev.filter((item) => !serverIds.has(item.id))];
        });
      })
      .catch(() => {
        /* 拉取队列失败不打断输入，继续用本地已有队列；后续操作仍会走接口报错提示 */
      });
    return () => {
      cancelled = true;
    };
  }, [queue, token, runId, harnessBase]);

  useEffect(() => {
    if (!skillMenuOpen) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target) return;
      if (skillBtnRef.current?.contains(target) || skillPopRef.current?.contains(target)) return;
      setSkillMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setSkillMenuOpen(false);
    };
    // 技能浮层是 fixed 定位的 portal：页面滚动或窗口缩放后坐标会错位，直接收起更稳。
    const onViewportChange = () => setSkillMenuOpen(false);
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
  }, [skillMenuOpen]);

  const updateLocalQueue = (updater: (prev: InboxItem[]) => InboxItem[]) => {
    if (queue === undefined) setInnerQueue(updater);
  };

  const handleEnqueue = async (content: string): Promise<boolean> => {
    setBusyKey("queue");
    setNotice(null);
    if (!onEnqueue && !(token && runId)) {
      setBusyKey(null);
      setNotice("尚未连接服务，无法加入待发送队列");
      return false;
    }
    try {
      let created: InboxItem | null | void = null;
      if (onEnqueue) created = await onEnqueue(content);
      else created = await enqueueInboxItem(token as string, runId as string, content, harnessBase);
      const item = created && typeof created === "object" && typeof created.id === "string" ? created : nextLocalQueueItem(content);
      updateLocalQueue((prev) => [...prev, item]);
      return true;
    } catch (err) {
      setNotice((err as Error)?.message || "加入待发送失败，请稍后重试");
      return false;
    } finally {
      setBusyKey(null);
    }
  };

  const handleCancelQueued = async (id: string) => {
    setBusyKey(`cancel:${id}`);
    setNotice(null);
    if (!onCancelQueued && !(token && runId)) {
      setBusyKey(null);
      setNotice("尚未连接服务，撤回未提交");
      return;
    }
    try {
      if (onCancelQueued) await onCancelQueued(id);
      else await cancelInboxItem(token as string, runId as string, id, harnessBase);
      updateLocalQueue((prev) => removeQueuedItem(prev, id));
    } catch (err) {
      setNotice((err as Error)?.message || "撤回失败，请稍后重试");
    } finally {
      setBusyKey(null);
    }
  };

  const handlePromoteQueued = async (id: string) => {
    setBusyKey(`promote:${id}`);
    setNotice(null);
    if (!onPromoteQueued && !(token && runId)) {
      setBusyKey(null);
      setNotice("尚未连接服务，追加未提交");
      return;
    }
    try {
      if (onPromoteQueued) await onPromoteQueued(id);
      else await promoteInboxItem(token as string, runId as string, id, harnessBase);
      updateLocalQueue((prev) => promoteQueuedItem(prev, id));
    } catch (err) {
      setNotice((err as Error)?.message || "追加到本次失败，请稍后重试");
    } finally {
      setBusyKey(null);
    }
  };

  const handleToggleQueuedMode = async (id: string, currentMode?: string) => {
    const nextMode = nextQueueMode(currentMode);
    setBusyKey(`mode:${id}`);
    setNotice(null);
    if (!onToggleQueuedMode && !(token && runId)) {
      updateLocalQueue((prev) => setQueuedItemMode(prev, id, nextMode));
      setBusyKey(null);
      return;
    }
    try {
      if (onToggleQueuedMode) await onToggleQueuedMode(id, nextMode);
      else await updateInboxMode(token as string, runId as string, id, nextMode, harnessBase);
      updateLocalQueue((prev) => setQueuedItemMode(prev, id, nextMode));
    } catch (err) {
      setNotice((err as Error)?.message || "切换排队/插话模式失败");
    } finally {
      setBusyKey(null);
    }
  };

  const handlePickLocalFolder = async () => {
    if (onPickLocalFolder) {
      const picked = await onPickLocalFolder();
      if (picked) setInnerLocalFolder(picked);
      return;
    }
    if (!desktopLocalReady) return;
    try {
      const win = window as unknown as { __TAURI_INTERNALS__?: { invoke?: (cmd: string) => Promise<unknown> } };
      const picked = await win.__TAURI_INTERNALS__?.invoke?.("pick_local_workspace");
      if (typeof picked === "string" && picked) setInnerLocalFolder(picked);
    } catch {
      setNotice("无法打开本地授权目录选择器，请重试");
    }
  };

  const handleSubmit = async () => {
    const currentStructured = structuredRef.current?.getValue() ?? structuredValueRef.current;
    const text = (currentStructured?.text ?? draft).trim();
    if (!text || working) return;
    setNotice(null);
    if (running) {
      // 默认排队「待发送」：不打断当前运行，运行结束后依次处理。
      const ok = await handleEnqueue(text);
      if (ok) {
        structuredRef.current?.clear();
        structuredValueRef.current = EMPTY_COMPOSER_VALUE;
        setDraft("");
      }
      return;
    }
    if (!onSend) {
      setNotice("尚未接入发送服务，草稿已保留");
      return;
    }
    if (!activeSpaceId) {
      setNotice("请先选择空间再发送");
      return;
    }
    const payload = buildComposerSendPayload({
      text,
      spaceId: activeSpaceId,
      runtimeEnv: activeEnv,
      permissionTier: activeTier,
      skillIds: activeSkills,
      modelId: activeModelId,
      structured: currentStructured,
    });
    if (!payload) return;
    setBusyKey("send");
    try {
      await onSend(payload);
      structuredRef.current?.clear();
      structuredValueRef.current = EMPTY_COMPOSER_VALUE;
      setDraft("");
    } catch (err) {
      setNotice((err as Error)?.message || "发送失败，请稍后重试");
    } finally {
      setBusyKey(null);
    }
  };

  const stopDictation = () => {
    speechRef.current?.stop();
    speechRef.current = null;
  };

  const toggleVoice = () => {
    if (onToggleVoice) {
      onToggleVoice();
      return;
    }
    if (isListening) {
      stopDictation();
      setInnerListening(false);
      setVoiceMuted(false);
      return;
    }
    const Ctor = speechCtor();
    if (!Ctor) {
      setNotice("当前浏览器不支持语音输入，可以直接打字。");
      return;
    }
    const rec = new Ctor();
    rec.lang = "zh-CN";
    rec.interimResults = true;
    rec.continuous = true;
    rec.onresult = (event) => {
      let spoken = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const res = event.results[i] as ArrayLike<{ transcript: string }> & { isFinal?: boolean };
        const txt = res[0]?.transcript || "";
        if (res.isFinal === false) {
          setVoiceTranscript(txt.trim());
        } else {
          spoken += txt;
        }
      }
      const clean = spoken.trim();
      if (!clean) return;
      setVoiceTranscript(clean);
      if (structuredRef.current) {
        // 追加到结构化输入末尾，已有 @ / 命令 Token 保持原子块不被冲成纯文本。
        structuredRef.current.appendText(clean);
        return;
      }
      const base = draftRef.current;
      setDraft(`${base}${base && !/\s$/.test(base) ? " " : ""}${clean}`);
    };
    rec.onerror = () => setInnerListening(false);
    rec.onend = () => {
      if (voiceMutedRef.current) return;
      speechRef.current = null;
      setInnerListening(false);
      setVoiceMuted(false);
    };
    voiceMutedRef.current = false;
    speechRef.current = rec;
    setVoiceElapsed(0);
    setVoiceTranscript("");
    setVoiceMuted(false);
    setInnerListening(true);
    setNotice(null);
    try {
      rec.start();
    } catch {
      // start() 可能同步抛错（权限已拒 / 识别已在运行），不能把按钮卡在「停止语音输入」。
      speechRef.current = null;
      setInnerListening(false);
      setNotice("语音输入启动失败，可以直接打字。");
    }
  };

  const toggleSkillMenu = () => {
    if (!skillMenuOpen && skillBtnRef.current) {
      const rect = skillBtnRef.current.getBoundingClientRect();
      const width = Math.min(260, window.innerWidth - 16);
      const left = Math.max(8, Math.min(window.innerWidth - width - 8, rect.left));
      const estHeight = Math.min(320, (skills?.length || 0) * 44 + 12);
      const top = window.innerHeight - rect.bottom < estHeight + 12 ? Math.max(8, rect.top - estHeight - 6) : rect.bottom + 6;
      setSkillMenuPos({ left, top });
    }
    setSkillMenuOpen((open) => !open);
  };

  const spaceOptions = spaces.map((space) => ({ value: space.id, label: space.name, hint: space.hint }));
  const modelOptions = models.map((model) => ({ value: model.id, label: model.label, hint: model.hint }));
  const tierOptions = PERMISSION_TIERS.map((tier) => ({ value: tier.id, label: tier.label, hint: tier.hint }));
  const runtimeOptions = getRuntimeEnvs(desktopLocalReady).map((env) => ({ value: env.id, label: env.label, hint: env.hint, disabled: !env.available }));
  const skillCount = activeSkills.length;
  const hasSkills = Boolean(skills && skills.length > 0);

  return (
    <form
      className={cn("w-full", className)}
      onSubmit={(event) => {
        event.preventDefault();
        void handleSubmit();
      }}
    >
      {queuedItems.length > 0 && (
        <section className="mb-2 rounded-2xl border border-[var(--line-soft)] bg-white p-2.5" aria-label="待发送队列">
          <div className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 px-1">
            <span className="text-xs font-semibold text-[var(--ink-secondary)]">{queueCountLabel(queuedItems.length)}</span>
            <span className="text-[11px] text-[var(--ink-tertiary)]">默认排队发送，当前运行结束后依次处理；也可以追加到本次一起执行</span>
          </div>
          <ul className="space-y-1">
            {queuedItems.map((item) => (
              <li key={item.id} className="flex items-center gap-2 rounded-xl bg-black/[0.03] px-2.5 py-1.5">
                <button
                  type="button"
                  onClick={() => void handleToggleQueuedMode(item.id, item.mode)}
                  disabled={working}
                  title="点击切换：排队（本轮完自动续跑）↔ 插话（下一步自动注入）"
                  className={cn(
                    "ui-press shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium disabled:opacity-40",
                    item.mode === "steer" ? "bg-[#0071e3]/12 text-[#0062c4]" : "bg-black/[0.05] text-[var(--ink-secondary)]",
                  )}
                >
                  {item.mode === "steer" ? "插话" : "排队"}
                </button>
                <span className="min-w-0 flex-1 truncate text-xs text-[var(--ink-primary)]" title={item.content}>
                  {item.content}
                </span>
                <button
                  type="button"
                  onClick={() => void handlePromoteQueued(item.id)}
                  disabled={working}
                  className="ui-press shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium text-[#0062c4] hover:bg-[#0071e3]/10 disabled:opacity-40"
                >
                  追加到本次
                </button>
                <button
                  type="button"
                  onClick={() => void handleCancelQueued(item.id)}
                  disabled={working}
                  aria-label={`撤回待发送消息：${item.content}`}
                  title="撤回（×）"
                  className="ui-press inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[var(--ink-tertiary)] hover:bg-black/[0.06] hover:text-[var(--ink-primary)] disabled:opacity-40"
                >
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <div className="ui-composer overflow-hidden">
        <div className="flex items-center justify-between gap-2 border-b border-[var(--line-soft)] px-4 py-1.5">
          <span className="text-[11px] tabular-nums text-[var(--ink-tertiary)]" aria-label="本次消耗">
            {consumptionLine}
          </span>
          <span className="text-[11px] text-[var(--ink-tertiary)]">{envOption.label}</span>
        </div>

        <div className="px-4 pt-2.5">
          <StructuredComposerInput
            ref={structuredRef}
            candidates={structuredCandidates}
            onValueChange={handleStructuredChange}
            onSubmit={() => {
              void handleSubmit();
            }}
            ariaLabel="输入消息"
            placeholder={placeholder}
            plainText={draft}
            className="w-full"
            editorClassName="min-h-[44px] max-h-40"
          />
        </div>

        {attachedShot && (
          <div className="mx-4 mt-2 flex items-center gap-2 rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)]/60 px-2.5 py-1.5 text-xs">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={attachedShot.previewUrl} alt={attachedShot.name} className="h-8 w-8 rounded-md object-cover" />
            <span className="min-w-0 flex-1 truncate text-[var(--ink-primary)]">{attachedShot.name}</span>
            <button
              type="button"
              aria-label="移除截图"
              onClick={() => { URL.revokeObjectURL(attachedShot.previewUrl); setAttachedShot(null); }}
              className="ui-icon-btn h-6 w-6"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        )}

        {notice && (
          <p role="alert" className="mx-4 mt-1.5 rounded-xl bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
            {notice}
          </p>
        )}

        <div className="flex flex-wrap items-center gap-1.5 px-3 pb-2.5 pt-2">
          <MenuSelect value={activeSpaceId} onChange={(id) => { if (spaceId === undefined) setInnerSpaceId(id); onSpaceChange?.(id); }} options={spaceOptions} label="选择空间" icon={FolderOpen} menuWidth={240} placeholder="选择空间" />
          <MenuSelect
            value={activeEnv}
            onChange={(id) => {
              const nextEnv: RuntimeEnvId = id === "local" && desktopLocalReady ? "local" : "cloud";
              if (runtimeEnv === undefined) setInnerEnv(nextEnv);
              onRuntimeEnvChange?.(nextEnv);
            }}
            options={runtimeOptions}
            label="运行环境"
            icon={activeEnv === "local" ? Laptop : Cloud}
            menuWidth={260}
          />
          {activeEnv === "local" && desktopLocalReady && (
            <button
              type="button"
              onClick={() => void handlePickLocalFolder()}
              className="ui-pill max-w-[180px] text-xs"
              title={activeLocalFolder || "选择本机授权目录"}
            >
              <FolderOpen className="h-3.5 w-3.5 shrink-0 opacity-60" strokeWidth={1.75} aria-hidden="true" />
              <span className="truncate">{activeLocalFolder ? activeLocalFolder.split(/[\\/]/).pop() : "选授权目录"}</span>
            </button>
          )}
          <InfoTip label="运行环境说明">
            {desktopLocalReady
              ? "可切云电脑（后台持续执行）或本地电脑（仅读取你显式选择的单个目录）。"
              : "本轮默认在云电脑中运行，关掉页面任务也会继续；本地电脑需在桌面客户端内使用。"}
          </InfoTip>
          <MenuSelect
            value={activeTier}
            onChange={(id) => {
              const next = permissionTierOption(id).id;
              if (permissionTier === undefined) setInnerTier(next);
              onPermissionChange?.(next);
            }}
            options={tierOptions}
            label="权限档位"
            icon={ShieldCheck}
            menuWidth={300}
          />
          <button
            ref={skillBtnRef}
            type="button"
            aria-haspopup="listbox"
            aria-expanded={skillMenuOpen}
            aria-label="选择技能"
            title={hasSkills ? "选择技能" : "当前没有可用技能"}
            disabled={!hasSkills}
            onClick={toggleSkillMenu}
            className={cn("ui-pill", skillMenuOpen && "ui-pill-active", !hasSkills && "cursor-not-allowed opacity-45")}
          >
            <Wrench className="h-4 w-4 shrink-0 opacity-60" strokeWidth={1.75} aria-hidden="true" />
            <span className="min-w-0 truncate">{skillCount > 0 ? `技能 ${skillCount}` : "技能"}</span>
            <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-45", skillMenuOpen && "rotate-180")} aria-hidden="true" />
          </button>
          <MenuSelect value={activeModelId} onChange={(id) => { if (modelId === undefined) setInnerModelId(id); onModelChange?.(id); }} options={modelOptions} label="选择模型" icon={Cpu} menuWidth={260} align="right" placeholder="选择模型" />
          <span className="min-w-0 flex-1" />
          {onAttachFile && (
            <button type="button" onClick={onAttachFile} aria-label="引用文件" title="引用文件" className="ui-icon-btn h-8 w-8">
              <Paperclip className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            </button>
          )}
          <button
            type="button"
            onClick={() => setCropOpen(true)}
            aria-label="截图裁剪"
            title="截图裁剪"
            className="ui-icon-btn h-8 w-8"
          >
            <Scissors className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
          </button>
          <button
            type="button"
            onClick={toggleVoice}
            disabled={speechSupported === false}
            aria-label={isListening ? "停止语音输入" : "语音输入"}
            title={isListening ? "停止语音输入" : "语音输入"}
            className={cn("ui-icon-btn h-8 w-8 disabled:cursor-not-allowed disabled:opacity-40", isListening && "bg-rose-50 text-rose-600")}
          >
            {isListening ? <span className="h-2.5 w-2.5 rounded-[3px] bg-rose-500" aria-hidden="true" /> : <Mic className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />}
          </button>
          <button
            type="submit"
            aria-label={running ? "加入待发送队列" : "发送"}
            title={running ? "当前有任务在运行：发送会进入待发送队列，可撤回或追加到本次" : "发送（Enter）"}
            disabled={working || !draft.trim()}
            className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--brand)] text-white hover:opacity-90 disabled:cursor-not-allowed disabled:bg-black/[0.06] disabled:text-[var(--ink-quaternary)]"
          >
            {busyKey === "send" || sending ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" /> : <ArrowUp className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />}
          </button>
        </div>
      </div>

      {mounted &&
        skillMenuOpen &&
        skillMenuPos &&
        hasSkills &&
        createPortal(
          <div
            ref={skillPopRef}
            role="listbox"
            aria-multiselectable="true"
            aria-label="选择技能"
            className="ui-menu ui-enter-scale fixed z-[70] max-h-[min(60vh,320px)] overflow-y-auto"
            style={{ left: skillMenuPos.left, top: skillMenuPos.top, width: Math.min(260, typeof window !== "undefined" ? window.innerWidth - 16 : 260) }}
          >
            {(skills || []).map((skill) => {
              const active = activeSkills.includes(skill.id);
              return (
                <button key={skill.id} type="button" role="option" aria-selected={active} onClick={() => changeSkills(toggleSkill(activeSkills, skill.id))} className="ui-menu-item">
                  <span
                    className={cn(
                      "flex h-4 w-4 shrink-0 items-center justify-center rounded-[5px] border",
                      active ? "border-[#0071e3] bg-[#0071e3] text-white" : "border-black/15 bg-white text-transparent",
                    )}
                  >
                    <Check className="h-3 w-3" strokeWidth={2.4} aria-hidden="true" />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{skill.name}</span>
                    {skill.hint && <span className="block truncate text-[11px] font-normal text-[var(--ink-tertiary)]">{skill.hint}</span>}
                  </span>
                </button>
              );
            })}
          </div>,
          document.body,
        )}
      <FloatingVoiceCapsule
        active={isListening}
        muted={voiceMuted}
        elapsedSeconds={voiceElapsed}
        transcript={voiceTranscript}
        onToggleMute={() => {
          setVoiceMuted((prev) => {
            const next = !prev;
            voiceMutedRef.current = next;
            if (next) speechRef.current?.stop();
            else {
              try {
                speechRef.current?.start();
              } catch {
                voiceMutedRef.current = false;
                setInnerListening(false);
              }
            }
            return next;
          });
        }}
        onHangup={() => {
          voiceMutedRef.current = false;
          if (onToggleVoice) { onToggleVoice(); return; }
          stopDictation();
          setInnerListening(false);
          setVoiceMuted(false);
        }}
      />

      {cropOpen && (
        <ScreenshotCropModal
          onClose={() => setCropOpen(false)}
          onCapture={(file, previewUrl) => {
            if (attachedShot?.previewUrl) URL.revokeObjectURL(attachedShot.previewUrl);
            setAttachedShot({ name: file.name, previewUrl });
            if (onAttachScreenshot) void onAttachScreenshot(file);
            else setNotice(`已截取 ${file.name}（当前视图未配置上传回调，已暂存预览）`);
          }}
        />
      )}
    </form>
  );
}
