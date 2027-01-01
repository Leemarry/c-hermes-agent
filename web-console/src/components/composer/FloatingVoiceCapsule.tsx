"use client";
import React, { useState } from "react";
import { Maximize2, Mic, MicOff, Minimize2, PhoneOff } from "lucide-react";
import { AiMark, cn } from "@/components/ui";

export function formatVoiceTimer(seconds: number): string {
  const safe = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
  const mins = String(Math.floor(safe / 60)).padStart(2, "0");
  const secs = String(safe % 60).padStart(2, "0");
  return `${mins}:${secs}`;
}

export interface FloatingVoiceCapsuleProps {
  active: boolean;
  muted?: boolean;
  elapsedSeconds: number;
  transcript?: string;
  onToggleMute: () => void;
  onHangup: () => void;
}

/**
 * 悬浮语音胶囊：在语音听写开启期间浮在右下角，支持实时计时、展开文字预览、静音与挂断。
 * 严格遵守 UI v4 单蓝线性风（无吉祥物 / 无表情符号）。
 */
export function FloatingVoiceCapsule({
  active,
  muted = false,
  elapsedSeconds,
  transcript = "",
  onToggleMute,
  onHangup,
}: FloatingVoiceCapsuleProps) {
  const [expanded, setExpanded] = useState(false);
  if (!active) return null;

  return (
    <aside
      aria-label="语音输入状态"
      data-testid="floating-voice-capsule"
      className="fixed bottom-5 right-5 z-[60] max-w-[min(360px,calc(100vw-24px))] rounded-2xl border border-[var(--line)] bg-white/95 p-2.5 shadow-sm backdrop-blur"
    >
      {expanded && (
        <div className="mb-2 max-h-24 overflow-y-auto rounded-xl bg-[var(--fill-subtle)] px-3 py-2 text-xs leading-5 text-[var(--ink-primary)]">
          {transcript.trim() ? transcript : "正在等待语音识别文字…"}
        </div>
      )}
      <div className="flex items-center gap-2.5">
        <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--brand)]/10 text-[var(--brand)]", !muted && "animate-pulse")}>
          <AiMark className="h-4 w-4" />
        </span>
        <div className="min-w-0 flex-1 pr-1">
          <p className="truncate text-xs font-semibold text-[var(--ink-primary)]">
            {muted ? "已静音" : "正在听你说"}
          </p>
          <p className="text-[11px] tabular-nums text-[var(--ink-tertiary)]">
            {formatVoiceTimer(elapsedSeconds)}
          </p>
        </div>
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-label={expanded ? "收起识别文字" : "展开识别文字"}
          title={expanded ? "收起" : "展开"}
          className="ui-icon-btn h-8 w-8"
        >
          {expanded ? <Minimize2 className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Maximize2 className="h-3.5 w-3.5" strokeWidth={1.75} />}
        </button>
        <button
          type="button"
          onClick={onToggleMute}
          aria-label={muted ? "取消静音" : "静音"}
          title={muted ? "取消静音" : "静音"}
          aria-pressed={muted}
          className={cn("ui-icon-btn h-8 w-8", muted && "bg-amber-50 text-amber-700")}
        >
          {muted ? <MicOff className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Mic className="h-3.5 w-3.5" strokeWidth={1.75} />}
        </button>
        <button
          type="button"
          onClick={onHangup}
          aria-label="结束语音输入"
          title="结束语音输入"
          className="ui-press inline-flex h-8 w-8 items-center justify-center rounded-full bg-[var(--danger)] text-white hover:opacity-90"
        >
          <PhoneOff className="h-3.5 w-3.5" strokeWidth={1.75} />
        </button>
      </div>
    </aside>
  );
}
