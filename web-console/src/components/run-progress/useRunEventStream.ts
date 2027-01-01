"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { streamRunEvents } from "@/lib/space-chat-api";
import { applyRunEvent, emptyRunProgress, normalizeRunEvent, resumeLastSeqForRun, type RunEvent, type RunProgressState } from "./runProgressLogic";

export interface UseRunEventStreamOptions {
  runId: string | null | undefined;
  token?: string;
  harnessBase?: string;
  enabled?: boolean;
  initialEvents?: readonly RunEvent[];
  onEvent?: (event: RunEvent) => void;
}

export interface UseRunEventStreamResult {
  state: RunProgressState;
  /** 已发起订阅且未被中断；断线或错误后变为 false，可调 reconnect() 重连（带 Last-Event-ID 断点续看）。 */
  connected: boolean;
  error: string | null;
  reconnect: () => void;
}

/** 订阅 Harness 运行事件流并归约为进度卡状态（断线重连用 Last-Event-ID，重复事件幂等忽略）。 */
export function useRunEventStream({
  runId,
  token,
  harnessBase = "",
  enabled = true,
  initialEvents,
  onEvent,
}: UseRunEventStreamOptions): UseRunEventStreamResult {
  const [state, setState] = useState<RunProgressState>(() => {
    const initial = (initialEvents || []).reduce<RunProgressState>((acc, item) => applyRunEvent(acc, item), emptyRunProgress(runId || ""));
    return initial;
  });
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [round, setRound] = useState(0);
  const stateRef = useRef(state);
  stateRef.current = state;
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!runId) return;
    // 切换 runId 时立刻清空上一个运行的进度，避免旧 run 的终态在首帧被误判成新 run 的结果。
    setState((prev) => (prev.runId !== runId ? emptyRunProgress(runId) : prev));
  }, [runId]);

  useEffect(() => {
    if (!enabled || !runId || token) return;
    // 缺登录凭证时静默不连会让人以为「没进度」，明确给出错误提示。
    setConnected(false);
    setError("登录状态已失效，请重新登录后查看进度");
  }, [enabled, runId, token]);

  useEffect(() => {
    if (!enabled || !runId || !token) return;
    const controller = new AbortController();
    let closed = false;
    // 切换 runId 时旧 state 还留在 stateRef 里：只认同一 run 的 lastSeq，避免把别的 run 的 seq 当 Last-Event-ID 发出去。
    let lastSeq = resumeLastSeqForRun(stateRef.current, runId);
    setError(null);
    setConnected(true);
    streamRunEvents({
      token,
      runId,
      harnessBase,
      signal: controller.signal,
      lastEventId: lastSeq,
      onEvent: (wire) => {
        const event = normalizeRunEvent(wire);
        if (!event) return;
        lastSeq = Math.max(lastSeq, event.seq || 0);
        setState((prev) => applyRunEvent(prev, event));
        onEventRef.current?.(event);
      },
    })
      .then(() => {
        if (!closed) setConnected(false);
      })
      .catch((err: unknown) => {
        if (closed || controller.signal.aborted) return;
        setConnected(false);
        setError((err as Error)?.message || "运行事件流中断");
      });
    return () => {
      closed = true;
      controller.abort();
    };
  }, [enabled, runId, token, harnessBase, round]);

  const reconnect = useCallback(() => setRound((value) => value + 1), []);
  return { state, connected, error, reconnect };
}
