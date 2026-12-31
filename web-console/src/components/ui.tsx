"use client";
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AlertCircle, CheckCircle2, Info, Loader2, X } from "lucide-react";
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}
export type IconType = React.ComponentType<{ className?: string }>;
/* Toast */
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
  timer: ReturnType<typeof setTimeout>;
  startedAt: number;
  remaining: number;
}
const ToastContext = createContext<ToastApi | null>(null);
const TOAST_STYLE: Record<ToastTone, string> = {
  success: "border-emerald-200 bg-emerald-50/95 text-emerald-800",
  error: "border-red-200 bg-red-50/95 text-red-800",
  info: "border-blue-200 bg-blue-50/95 text-blue-800",
};
export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastEntry[]>([]);
  const seqRef = useRef(0);
  const timers = useRef(new Map<number, TimerHandle>());
  const dismiss = useCallback((id: number) => {
    const h = timers.current.get(id);
    if (h) {
      clearTimeout(h.timer);
      timers.current.delete(id);
    }
    setToasts((prev) => prev.map((t) => (t.id === id ? { ...t, leaving: true } : t)));
    setTimeout(() => setToasts((prev) => prev.filter((t) => t.id !== id)), 200);
  }, []);
  const schedule = useCallback(
    (id: number, delay: number) => {
      timers.current.set(id, {
        timer: setTimeout(() => dismiss(id), Math.max(0, delay)),
        startedAt: Date.now(),
        remaining: Math.max(0, delay),
      });
    },
    [dismiss],
  );
  const pause = (id: number) => {
    const h = timers.current.get(id);
    if (!h) return;
    clearTimeout(h.timer);
    h.remaining = Math.max(0, h.remaining - (Date.now() - h.startedAt));
  };
  const resume = (id: number) => {
    const h = timers.current.get(id);
    if (h) schedule(id, h.remaining);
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
  useEffect(() => () => timers.current.forEach((t) => clearTimeout(t.timer)), []);
  const api = useMemo<ToastApi>(
    () => ({ success: (m) => push("success", m), error: (m) => push("error", m), info: (m) => push("info", m) }),
    [push],
  );
  return (
    <ToastContext.Provider value={api}>
      {children}
      <div
        aria-live="polite"
        className="pointer-events-none fixed right-4 top-4 z-[100] flex w-[min(92vw,380px)] flex-col gap-2"
      >
        {toasts.map((t) => {
          const Icon = t.tone === "success" ? CheckCircle2 : t.tone === "error" ? AlertCircle : Info;
          return (
            <div
              key={t.id}
              role="status"
              onMouseEnter={() => pause(t.id)}
              onMouseLeave={() => resume(t.id)}
              className={cn(
                "ui-toast pointer-events-auto relative f is gap-2.5 oh r3 b px-3.5 y3 tm shadow-lg shadow-slate-900/10 backdrop-blur",
                TOAST_STYLE[t.tone],
                t.leaving ? "ui-toast-out" : "ui-toast-in",
              )}
            >
              <Icon className="mt-0.5 hx wx s0" />
              <span className="f1 break-words lr">{t.message}</span>
              <button
                type="button"
                onClick={() => dismiss(t.id)}
                aria-label="关闭提示"
                className="ui-press r1 p-0.5 opacity-60 transition hover:bg-black/5 hover:opacity-100"
              >
                <X className="h3 w3" />
              </button>
              {!t.leaving && (
                <span
                  aria-hidden="true"
                  className="ui-toast-bar absolute bottom-0 left-0 h-[2px] wf bg-current opacity-30"
                  style={{ animationDuration: `${t.duration}ms` }}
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
/* Basic visuals */
export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("s0 as", className || "hx wx")} aria-hidden="true" />;
}
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("ui-skeleton hx wf", className)} aria-hidden="true" />;
}
export function Card({ className, children, ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("ui-card", className)} {...rest}>
      {children}
    </div>
  );
}
const TONE: Record<string, string> = {
  gray: "s1 c6",
  blue: "bb cb7",
  green: "be50 text-emerald-700",
  amber: "ba50 ca8",
  red: "br50 text-red-700",
  purple: "bg-purple-50 cp7",
  indigo: "bi50 ci7",
  orange: "bg-orange-50 text-orange-700",
  sky: "bg-sky-50 text-sky-700",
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
  return <span className={cn("inline-flex ic g1 rf p2 y1 tx fm", TONE[tone] || TONE.gray, className)}>{children}</span>;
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
    <div className={cn("f flex-col ic g2 py-10 tm c4", className)}>
      <Icon className="h-7 w-7 c3" />
      {children}
    </div>
  );
}
const PROGRESS_TONE: Record<string, string> = {
  blue: "bg-blue-600",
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
      className={cn("h-2 oh rf bg-slate-200", className)}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
    >
      <div
        className={cn("ui-progress-stripes h-full rf ta duration-500", PROGRESS_TONE[tone])}
        style={{ width: `${value}%` }}
      />
    </div>
  );
}
/* Form bits */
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
/* Button */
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
  primary: "bg-blue-600 cw ss shadow-blue-600/25 hover:bg-blue-700 active:bg-blue-800",
  success: "bg-emerald-600 cw ss shadow-emerald-600/20 hover:bg-emerald-700 active:bg-emerald-800",
  danger: "bg-red-600 cw ss shadow-red-600/20 hover:bg-red-700 active:bg-red-800",
  outline: "b b2 bw c7 hb3 hb0 active:bg-slate-100",
  dark: "s9 cw ss shadow-slate-900/15 hover:bg-slate-800 active:bg-slate-950",
  soft: "s1 c7 hover:bg-slate-200 active:bg-slate-300",
  ghost: "c6 hb1 ht9",
  "danger-outline": "b border-red-200 bw text-red-600 hover:bg-red-50 active:bg-red-100",
  "primary-soft": "b border-blue-200 bb cb7 hover:bg-blue-100 active:bg-blue-200",
  "indigo-soft": "b border-indigo-200 bi50 ci7 hover:bg-indigo-100 active:bg-indigo-200",
  "purple-soft": "b border-purple-200 bg-purple-50 cp7 hover:bg-purple-100 active:bg-purple-200",
};
const SIZE_CLS: Record<ButtonSize, string> = {
  xs: "g1 px-2.5 py-1 tx",
  sm: "g5 p3 pv tx",
  md: "g5 px-3.5 y2 tm",
  lg: "g2 px-4 py-2.5 tm",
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
      {loading ? <Spinner className={size === "lg" || size === "md" ? "hx wx" : "h3 w3"} /> : icon}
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
      <div className="flex min-w-0 items-center gap-3">
        {Icon && (
          <span className="ui-page-icon">
            <Icon className="hx wx" />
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
  blue: "text-blue-600",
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
/* Modal */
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
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCloseRef.current();
    };
    window.addEventListener("keydown", handleKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", handleKey);
      document.body.style.overflow = prev;
    };
  }, []);
  const content = (
    <div
      className="ui-backdrop fixed inset-0 z-50 f ic jc p-4"
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onMouseDown={(e) => {
        if (closeOnBackdrop && e.target === e.currentTarget) onCloseRef.current();
      }}
    >
      <div className={cn("ui-modal-panel wf", className)}>{children}</div>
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
      className={cn("ui-press r2 p-1.5 c4 transition hb1 hover:text-slate-700 disabled:opacity-40", className)}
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
    /* fall through */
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
