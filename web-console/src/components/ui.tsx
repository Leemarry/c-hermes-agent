"use client";

import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AlertCircle, CheckCircle2, Info, Loader2, X } from "lucide-react";

export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}

export type IconType = React.ComponentType<{ className?: string }>;

/* -------------------------------------------------------------------------- */
/* Toasts                                                                     */
/* -------------------------------------------------------------------------- */

export type ToastTone = "success" | "error" | "info";

export interface ToastApi {
  success: (message: string) => void;
  error: (message: string) => void;
  info: (message: string) => void;
}

interface ToastEntry {
  id: number;
  tone: ToastTone;
  message: string;
  duration: number;
  leaving: boolean;
}

interface TimerHandle {
  timer: number;
  startedAt: number;
  remaining: number;
}

const ToastContext = createContext<ToastApi | null>(null);

const TOAST_STYLE: Record<ToastTone, string> = {
  success: "text-emerald-700",
  error: "text-red-700",
  info: "text-blue-700",
};

const TOAST_ICON: Record<ToastTone, React.ComponentType<{ className?: string }>> = {
  success: CheckCircle2,
  error: AlertCircle,
  info: Info,
};

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastEntry[]>([]);
  const seqRef = useRef(0);
  const timers = useRef(new Map<number, TimerHandle>());

  const dismiss = useCallback((id: number) => {
    const handle = timers.current.get(id);
    if (handle) {
      window.window.clearTimeout(handle.timer);
      timers.current.delete(id);
    }
    setToasts((prev) => prev.map((item) => (item.id === id ? { ...item, leaving: true } : item)));
    window.setTimeout(() => setToasts((prev) => prev.filter((item) => item.id !== id)), 200);
  }, []);

  const schedule = useCallback(
    (id: number, delay: number) => {
      timers.current.set(id, {
        timer: window.setTimeout(() => dismiss(id), Math.max(0, delay)),
        startedAt: Date.now(),
        remaining: Math.max(0, delay),
      });
    },
    [dismiss],
  );

  const pause = (id: number) => {
    const handle = timers.current.get(id);
    if (!handle) return;
    window.window.clearTimeout(handle.timer);
    handle.remaining = Math.max(0, handle.remaining - (Date.now() - handle.startedAt));
  };

  const resume = (id: number) => {
    const handle = timers.current.get(id);
    if (handle) schedule(id, handle.remaining);
  };

  const push = useCallback(
    (tone: ToastTone, message: string) => {
      const text = (message || "").trim();
      if (!text) return;
      seqRef.current += 1;
      const id = seqRef.current;
      const duration = tone === "error" ? 6000 : 3800;
      setToasts((prev) => [...prev.slice(-3), { id, tone, message: text, duration, leaving: false }]);
      schedule(id, duration);
    },
    [schedule],
  );

  useEffect(() => () => {
    timers.current.forEach((handle) => window.clearTimeout(handle.timer));
  }, []);

  const api = useMemo<ToastApi>(
    () => ({
      success: (message) => push("success", message),
      error: (message) => push("error", message),
      info: (message) => push("info", message),
    }),
    [push],
  );

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed right-4 top-4 z-[100] flex w-[min(92vw,380px)] flex-col gap-2"
      >
        {toasts.map((item) => {
          const Icon = TOAST_ICON[item.tone];
          return (
            <div
              key={item.id}
              role="status"
              onMouseEnter={() => pause(item.id)}
              onMouseLeave={() => resume(item.id)}
              className={cn(
                "ui-toast pointer-events-auto relative flex items-start gap-2.5 overflow-hidden rounded-2xl border border-black/[0.06] px-4 py-3 text-sm shadow-lg shadow-slate-900/10",
                TOAST_STYLE[item.tone],
                item.leaving ? "ui-toast-out" : "ui-toast-in",
              )}
            >
              <Icon className="mt-0.5 h-4 w-4 shrink-0" />
              <span className="flex-1 break-words leading-relaxed text-[#1d1d1f]">{item.message}</span>
              <button
                type="button"
                onClick={() => dismiss(item.id)}
                aria-label="关闭提示"
                className="ui-press rounded-md p-0.5 opacity-60 transition hover:bg-black/5 hover:opacity-100"
              >
                <X className="h-3.5 w-3.5" />
              </button>
              {!item.leaving && (
                <span
                  aria-hidden="true"
                  className="ui-toast-bar absolute bottom-0 left-0 h-[2px] w-full bg-current opacity-30"
                  style={{ animationDuration: `${item.duration}ms` }}
                />
              )}
            </div>
          );
        })}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastApi {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast 必须在 ToastProvider 内使用");
  return ctx;
}

/** One busy-key state + error toast for every async button group. */
export function useBusy(fallback = "操作失败，请稍后重试") {
  const toast = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const activeRef = useRef<string | null>(null);

  const run = useCallback(
    async (key: string, fn: () => Promise<void>) => {
      if (activeRef.current === key) return;
      activeRef.current = key;
      setBusy(key);
      try {
        await fn();
      } catch (err) {
        toast.error((err as Error).message || fallback);
      } finally {
        activeRef.current = null;
        setBusy(null);
      }
    },
    [toast, fallback],
  );

  return { busy, run };
}

/* -------------------------------------------------------------------------- */
/* Basic visuals                                                              */
/* -------------------------------------------------------------------------- */

export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("shrink-0 animate-spin", className || "h-4 w-4")} aria-hidden="true" />;
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("ui-skeleton h-4 w-full", className)} aria-hidden="true" />;
}

export function Card({ className, children, ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("ui-card", className)} {...rest}>
      {children}
    </div>
  );
}

const BADGE_TONE: Record<string, string> = {
  gray: "bg-slate-500/10 text-slate-600",
  blue: "bg-[#0071e3]/10 text-[#0062c4]",
  green: "bg-emerald-500/12 text-emerald-700",
  amber: "bg-amber-500/14 text-amber-800",
  red: "bg-red-500/10 text-red-700",
  purple: "bg-purple-500/10 text-purple-700",
  indigo: "bg-indigo-500/10 text-indigo-700",
  orange: "bg-orange-500/12 text-orange-700",
  sky: "bg-sky-500/10 text-sky-700",
};

export function Badge({
  tone = "gray",
  className,
  children,
}: {
  tone?: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium",
        BADGE_TONE[tone] || BADGE_TONE.gray,
        className,
      )}
    >
      {children}
    </span>
  );
}

export function EmptyState({
  icon: Icon,
  children,
  className,
}: {
  icon: IconType;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center gap-2 py-10 text-sm text-slate-400", className)}>
      <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-black/[0.035]">
        <Icon className="h-6 w-6 text-slate-400" />
      </span>
      {children}
    </div>
  );
}

const PROGRESS_TONE: Record<string, string> = {
  blue: "bg-[#0071e3]",
  green: "bg-emerald-500",
  amber: "bg-amber-500",
  red: "bg-red-500",
};

export function Progress({
  value,
  tone = "blue",
  className,
  label,
}: {
  value: number;
  tone?: string;
  className?: string;
  label?: string;
}) {
  return (
    <div
      className={cn("h-2 overflow-hidden rounded-full bg-black/[0.06]", className)}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
    >
      <div
        className={cn("ui-progress-stripes h-full rounded-full transition-all duration-500", PROGRESS_TONE[tone])}
        style={{ width: `${value}%` }}
      />
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Form bits                                                                  */
/* -------------------------------------------------------------------------- */

export function Input({ className, ...rest }: React.InputHTMLAttributes<HTMLInputElement>) {
  return <input className={cn("ui-input", className)} {...rest} />;
}

export function Select({ className, ...rest }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn("ui-input", className)} {...rest} />;
}

export function Textarea({ className, ...rest }: React.TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={cn("ui-input", className)} {...rest} />;
}

export function Field({
  label,
  children,
  className,
}: {
  label: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <label className={cn("block", className)}>
      <span className="ui-label">{label}</span>
      <div className="mt-1">{children}</div>
    </label>
  );
}

/* -------------------------------------------------------------------------- */
/* Button                                                                     */
/* -------------------------------------------------------------------------- */

export type ButtonVariant =
  | "primary"
  | "success"
  | "danger"
  | "outline"
  | "dark"
  | "soft"
  | "ghost"
  | "danger-outline"
  | "primary-soft"
  | "indigo-soft"
  | "purple-soft";

export type ButtonSize = "xs" | "sm" | "md" | "lg";

const VARIANT_CLS: Record<ButtonVariant, string> = {
  primary:
    "bg-[#0071e3] text-white shadow-[0_8px_18px_-8px_rgba(0,113,227,0.65)] hover:bg-[#0077ed] active:bg-[#006edb]",
  success: "bg-[#34c759] text-white shadow-[0_8px_18px_-8px_rgba(52,199,89,0.55)] hover:bg-[#2fb350] active:bg-[#2aa64a]",
  danger: "bg-[#ff3b30] text-white shadow-[0_8px_18px_-8px_rgba(255,59,48,0.5)] hover:bg-[#ff453a] active:bg-[#e0352b]",
  outline: "border border-black/[0.09] bg-white/80 text-[#1d1d1f] hover:bg-white hover:border-black/[0.14]",
  dark: "bg-[#1d1d1f] text-white shadow-[0_8px_18px_-8px_rgba(0,0,0,0.45)] hover:bg-[#2f2f31] active:bg-black",
  soft: "bg-black/[0.055] text-[#1d1d1f] hover:bg-black/[0.08] active:bg-black/[0.11]",
  ghost: "text-slate-600 hover:bg-black/[0.05] hover:text-[#1d1d1f]",
  "danger-outline": "border border-red-200 bg-white/70 text-red-600 hover:bg-red-50 active:bg-red-100",
  "primary-soft": "border border-[#0071e3]/15 bg-[#0071e3]/10 text-[#0062c4] hover:bg-[#0071e3]/15 active:bg-[#0071e3]/20",
  "indigo-soft": "border border-indigo-200/70 bg-indigo-500/10 text-indigo-700 hover:bg-indigo-500/15 active:bg-indigo-500/20",
  "purple-soft": "border border-purple-200/70 bg-purple-500/10 text-purple-700 hover:bg-purple-500/15 active:bg-purple-500/20",
};

const SIZE_CLS: Record<ButtonSize, string> = {
  xs: "gap-1 px-2.5 py-1 text-xs",
  sm: "gap-1.5 px-3 py-1.5 text-xs",
  md: "gap-1.5 px-3.5 py-2 text-sm",
  lg: "gap-2 px-4 py-2.5 text-sm",
};

export function btnClass(variant: ButtonVariant = "primary", size: ButtonSize = "sm", extra = ""): string {
  return cn("ui-btn", VARIANT_CLS[variant], SIZE_CLS[size], extra);
}

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  icon?: React.ReactNode;
}

export function Button({
  variant = "primary",
  size = "sm",
  loading = false,
  icon,
  children,
  className,
  disabled,
  type = "button",
  ...rest
}: ButtonProps) {
  return (
    <button
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={btnClass(variant, size, className ?? "")}
      {...rest}
    >
      {loading ? <Spinner className={size === "lg" || size === "md" ? "h-4 w-4" : "h-3.5 w-3.5"} /> : icon}
      {children}
    </button>
  );
}

export function Tabs<K extends string>({
  items,
  value,
  onChange,
  label,
  className,
}: {
  items: ReadonlyArray<{ key: K; label: string }>;
  value: K;
  onChange: (key: K) => void;
  label: string;
  className?: string;
}) {
  return (
    <div role="tablist" aria-label={label} className={cn("ui-tabs", className)}>
      {items.map((item) => {
        const active = value === item.key;
        return (
          <button
            key={item.key}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.key)}
            className={cn("ui-tab", active && "ui-tab-active")}
          >
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

export function PageHeader({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon?: IconType;
  title: string;
  description?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="ui-page-head">
      <div className="flex min-w-0 items-center gap-3.5">
        {Icon && (
          <span className="ui-page-icon">
            <Icon className="h-5 w-5" />
          </span>
        )}
        <div className="min-w-0">
          <h2 className="text-base font-bold tracking-tight text-slate-900">{title}</h2>
          {description && <p className="mt-0.5 text-xs leading-5 text-slate-500">{description}</p>}
        </div>
      </div>
      {children}
    </div>
  );
}

const STAT_TONE: Record<string, string> = {
  blue: "text-[#0071e3]",
  indigo: "text-indigo-600",
  amber: "text-amber-600",
  green: "text-emerald-600",
};

export function StatTile({
  label,
  value,
  hint,
  tone = "blue",
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
  tone?: "blue" | "indigo" | "amber" | "green";
}) {
  return (
    <div className={cn("ui-stat", STAT_TONE[tone] ?? STAT_TONE.blue)}>
      <p className="text-[11px] font-semibold uppercase tracking-[0.12em] opacity-80">{label}</p>
      <p className="mt-1.5 truncate text-2xl font-bold tracking-tight text-slate-900">{value}</p>
      {hint && <p className="mt-1 truncate text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

/* -------------------------------------------------------------------------- */
/* Modal                                                                      */
/* -------------------------------------------------------------------------- */

export function Modal({
  onClose,
  children,
  className,
  label,
  closeOnBackdrop = true,
}: {
  onClose: () => void;
  children: React.ReactNode;
  className?: string;
  label?: string;
  closeOnBackdrop?: boolean;
}) {
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", handleKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", handleKey);
      document.body.style.overflow = prevOverflow;
    };
  }, []);

  const content = (
    <div
      className="ui-backdrop fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onMouseDown={(event) => {
        if (closeOnBackdrop && event.target === event.currentTarget) onCloseRef.current();
      }}
    >
      <div className={cn("ui-modal-panel w-full", className)}>{children}</div>
    </div>
  );

  if (typeof document === "undefined") return content;
  return mounted ? createPortal(content, document.body) : null;
}

export function CloseButton({
  onClick,
  disabled,
  label = "关闭",
  className,
}: {
  onClick: () => void;
  disabled?: boolean;
  label?: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className={cn(
        "ui-press rounded-xl p-1.5 text-slate-400 transition hover:bg-black/[0.05] hover:text-slate-700 disabled:opacity-40",
        className,
      )}
    >
      <X className="h-5 w-5" />
    </button>
  );
}

export async function copyToClipboard(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to execCommand */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.cssText = "position:fixed;opacity:0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}
