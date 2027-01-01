"use client";
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { AlertCircle, Archive, Check, CheckCircle2, ChevronDown, CircleAlert, Info, Loader2, Pencil, Trash2, X } from "lucide-react";
export function cn(...parts: Array<string | false | null | undefined>): string {
  return parts.filter(Boolean).join(" ");
}
export type IconType = React.ComponentType<{ className?: string; strokeWidth?: number | string }>;
/** 统一图标入口：单一线性图标族（Lucide）+ 固定描边 1.75，业务文件只引用语义图标。 */
export function Icon({ icon: Glyph, className, size = 16 }: { icon: IconType; className?: string; size?: 14 | 16 | 18 | 20 | 24 }) {
  const dim: Record<number, string> = { 14: "h-3.5 w-3.5", 16: "h-4 w-4", 18: "h-[18px] w-[18px]", 20: "h-5 w-5", 24: "h-6 w-6" };
  return <Glyph className={cn(dim[size], className)} strokeWidth={1.75} />;
}
/** AI 助手标识：四角星芒（自有抽象记号，禁止机器人头 / emoji）。 */
export function AiMark({ className }: { className?: string; strokeWidth?: number | string }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={className} aria-hidden="true">
      <path d="M12 2.5c.55 5.1 4.4 8.95 9.5 9.5-5.1.55-8.95 4.4-9.5 9.5-.55-5.1-4.4-8.95-9.5-9.5 5.1-.55 8.95-4.4 9.5-9.5Z" />
    </svg>
  );
}
/* Toasts                                                                     */
export type ToastTone = "success" | "error" | "info";
export interface ToastApi { success: (message: string) => void; error: (message: string) => void; info: (message: string) => void; }
interface ToastEntry { id: number; tone: ToastTone; message: string; duration: number; leaving: boolean; }
interface TimerHandle { timer: number; startedAt: number; remaining: number; }
const ToastContext = createContext<ToastApi | null>(null);
const TOAST_STYLE: Record<ToastTone, string> = { success: "text-emerald-700", error: "text-red-700", info: "text-blue-700", };
const TOAST_ICON: Record<ToastTone, React.ComponentType<{ className?: string }>> = { success: CheckCircle2, error: AlertCircle, info: Info, };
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
      timers.current.set(id, { timer: window.setTimeout(() => dismiss(id), Math.max(0, delay)), startedAt: Date.now(), remaining: Math.max(0, delay), });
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
  useEffect(() => () => { timers.current.forEach((handle) => window.clearTimeout(handle.timer)); }, []);
  const api = useMemo<ToastApi>(
    () => ({ success: (message) => push("success", message), error: (message) => push("error", message), info: (message) => push("info", message), }),
    [push],
  );
  return (
    <ToastContext.Provider value={api}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed right-4 top-4 z-[100] flex w-[min(92vw,380px)] flex-col gap-2" >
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
              <button type="button" onClick={() => dismiss(item.id)} aria-label="关闭提示" className="ui-press rounded-md p-0.5 opacity-60 transition hover:bg-black/5 hover:opacity-100" >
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
const NOOP_TOAST: ToastApi = { success: () => {}, error: () => {}, info: () => {} };
export function useToast(): ToastApi {
  return useContext(ToastContext) || NOOP_TOAST;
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
/* Basic visuals                                                              */
export function Spinner({ className }: { className?: string }) {
  return <Loader2 className={cn("shrink-0 animate-spin", className || "h-4 w-4")} aria-hidden="true" />;
}
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("ui-skeleton h-4 w-full", className)} aria-hidden="true" />;
}
export function Card({ className, children, ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn("ui-card", className)} {...rest}> {children} </div>
  );
}
const BADGE_TONE: Record<string, string> = {
  gray: "bg-black/[0.055] text-[#6e6e73]",
  blue: "bg-[#0071e3]/10 text-[#0062c4]",
  green: "bg-emerald-500/12 text-emerald-700",
  amber: "bg-amber-500/14 text-amber-800",
  red: "bg-red-500/10 text-red-700",
  purple: "bg-black/[0.055] text-[#6e6e73]",
  indigo: "bg-[#0071e3]/10 text-[#0062c4]",
  orange: "bg-amber-500/14 text-amber-800",
  sky: "bg-[#0071e3]/10 text-[#0062c4]",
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
    <span className={cn( "inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-medium", BADGE_TONE[tone] || BADGE_TONE.gray, className, )} >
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
    <div className={cn("flex flex-col items-center gap-2.5 py-12 text-center text-sm text-[#6e6e73]", className)}>
      <Icon className="h-6 w-6 text-[#b0b0b5]" strokeWidth={1.5} />
      {children}
    </div>
  );
}
const PROGRESS_TONE: Record<string, string> = { blue: "bg-[#0071e3]", green: "bg-emerald-500", amber: "bg-amber-500", red: "bg-red-500", };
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
    <div className={cn("h-2 overflow-hidden rounded-full bg-black/[0.06]", className)} role="progressbar" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value} >
      <div
        className={cn("ui-progress-stripes h-full rounded-full transition-all duration-500", PROGRESS_TONE[tone])}
        style={{ width: `${value}%` }}
      />
    </div>
  );
}
/* Form bits                                                                  */
export function Input({ className, ...rest }: React.ComponentPropsWithRef<"input">) {
  return <input className={cn("ui-input", className)} {...rest} />;
}
export function Select({ className, ...rest }: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return <select className={cn("ui-input", className)} {...rest} />;
}
export type MenuSelectOption = { value: string; label: string; hint?: string; disabled?: boolean };
/**
 * 胶囊下拉：pill 触发 + portal 浮层，同时保留视觉隐藏的原生 select 供 SSR 与读屏使用。
 */
export function MenuSelect({
  value,
  onChange,
  options,
  label,
  icon: Icon,
  className,
  menuWidth = 260,
  align = "left",
  placeholder = "请选择",
}: {
  value: string;
  onChange: (value: string) => void;
  options: MenuSelectOption[];
  label: string;
  icon?: IconType;
  className?: string;
  menuWidth?: number;
  align?: "left" | "right";
  placeholder?: string;
}) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target || btnRef.current?.contains(target) || popRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  const current = options.find((option) => option.value === value) || options[0];
  const toggle = () => {
    if (!open && btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      const width = Math.min(menuWidth, window.innerWidth - 16);
      const rawLeft = align === "right" ? rect.right - width : rect.left;
      const left = Math.max(8, Math.min(window.innerWidth - width - 8, rawLeft));
      const estHeight = Math.min(340, options.length * 38 + 12);
      const top = window.innerHeight - rect.bottom < estHeight + 12 ? Math.max(8, rect.top - estHeight - 6) : rect.bottom + 6;
      setPos({ left, top });
    }
    setOpen((prev) => !prev);
  };
  return (
    <>
      <button ref={btnRef} type="button" aria-haspopup="listbox" aria-expanded={open} aria-label={label} onClick={toggle} className={cn("ui-pill min-w-0 max-w-full", open && "ui-pill-active", className)} >
        {Icon && <Icon className="h-4 w-4 shrink-0 opacity-60" aria-hidden="true" />}
        <span className="min-w-0 truncate">{current?.label ?? placeholder}</span>
        <ChevronDown className={cn("h-3.5 w-3.5 shrink-0 opacity-45 transition-transform duration-150", open && "rotate-180")} aria-hidden="true" />
      </button>
      <select aria-label={label} aria-hidden="true" tabIndex={-1} value={value} onChange={(event) => onChange(event.target.value)} className="sr-only" >
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}> {option.label} </option>
        ))}
      </select>
      {mounted && open && pos &&
        createPortal(
          <div ref={popRef} role="listbox" aria-label={label} className="ui-menu ui-enter-scale fixed z-[70] max-h-[min(60vh,360px)] overflow-y-auto" style={{ left: pos.left, top: pos.top, width: Math.min(menuWidth, typeof window !== "undefined" ? window.innerWidth - 16 : menuWidth) }} >
            {options.map((option) => {
              const active = option.value === value;
              return (
                <button key={option.value} type="button" role="option" aria-selected={active} disabled={option.disabled} onClick={() => { onChange(option.value); setOpen(false); }} className={cn("ui-menu-item", active && "bg-black/[0.045] font-semibold", option.disabled && "cursor-not-allowed opacity-45")} >
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">{option.label}</span>
                    {option.hint && <span className="block truncate text-[11px] font-normal text-[#8e8e93]">{option.hint}</span>}
                  </span>
                  {active && <Check className="h-3.5 w-3.5 shrink-0 text-[#0071e3]" aria-hidden="true" />}
                </button>
              );
            })}
          </div>,
          document.body,
        )}
    </>
  );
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
/* Button                                                                     */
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
  primary: "bg-[#0071e3] text-white hover:bg-[#0077ed] active:bg-[#006edb]",
  success: "bg-[#34c759] text-white hover:bg-[#2fb350] active:bg-[#2aa64a]",
  danger: "bg-[#ff3b30] text-white hover:bg-[#ff453a] active:bg-[#e0352b]",
  outline: "border border-black/[0.09] bg-white text-[#1d1d1f] hover:border-black/[0.16] hover:bg-black/[0.03]",
  dark: "bg-[#1d1d1f] text-white hover:bg-[#2f2f31] active:bg-black",
  soft: "bg-black/[0.055] text-[#1d1d1f] hover:bg-black/[0.08] active:bg-black/[0.11]",
  ghost: "text-slate-600 hover:bg-black/[0.05] hover:text-[#1d1d1f]",
  "danger-outline": "border border-red-200 bg-white text-red-600 hover:bg-red-50 active:bg-red-100",
  "primary-soft": "bg-[#0071e3]/10 text-[#0062c4] hover:bg-[#0071e3]/15 active:bg-[#0071e3]/20",
  "indigo-soft": "bg-[#0071e3]/10 text-[#0062c4] hover:bg-[#0071e3]/15 active:bg-[#0071e3]/20",
  "purple-soft": "bg-black/[0.055] text-[#1d1d1f] hover:bg-black/[0.08] active:bg-black/[0.11]",
};
const SIZE_CLS: Record<ButtonSize, string> = { xs: "gap-1 px-2.5 py-1 text-xs", sm: "gap-1.5 px-3 py-1.5 text-xs", md: "gap-1.5 px-3.5 py-2 text-sm", lg: "gap-2 px-4 py-2.5 text-sm", };
export function btnClass(variant: ButtonVariant = "primary", size: ButtonSize = "sm", extra = ""): string {
  return cn("ui-btn", VARIANT_CLS[variant], SIZE_CLS[size], extra);
}
export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant; size?: ButtonSize; loading?: boolean; icon?: React.ReactNode;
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
    <button type={type} disabled={disabled || loading} aria-busy={loading || undefined} className={btnClass(variant, size, className ?? "")} {...rest} >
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
          <button key={item.key} type="button" role="tab" aria-selected={active} onClick={() => onChange(item.key)} className={cn("ui-tab", active && "ui-tab-active")} >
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
          <div className="flex min-w-0 items-center gap-1.5">
            <h2 className="whitespace-nowrap text-base font-bold tracking-tight text-slate-900">{title}</h2>
            {description && <InfoTip label={description}>{description}</InfoTip>}
          </div>
        </div>
      </div>
      {children}
    </div>
  );
}
const STAT_TONE: Record<string, string> = { blue: "text-[#0071e3]", indigo: "text-[#0071e3]", amber: "text-amber-600", green: "text-emerald-600", };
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
/* Switch：所有开关类设置统一用拨动开关，不再使用复选框。 */
export function Switch({
  checked,
  onChange,
  disabled = false,
  label,
  size = "md",
  className,
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  label?: string;
  size?: "sm" | "md";
  className?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn("ui-switch", size === "sm" && "ui-switch-sm", className)}
    >
      <span className="ui-switch-thumb" aria-hidden="true" />
    </button>
  );
}
/* Modal                                                                      */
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
    <div className="ui-backdrop fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={label} onMouseDown={(event) => { if (closeOnBackdrop && event.target === event.currentTarget) onCloseRef.current(); }} >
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
    <button type="button" onClick={onClick} disabled={disabled} aria-label={label} className={cn( "ui-press rounded-xl p-1.5 text-slate-500 transition hover:bg-black/[0.05] hover:text-slate-700 disabled:opacity-40", className, )} >
      <X className="h-5 w-5" />
    </button>
  );
}
/** 小提示图标（圆圈感叹号）：点击/聚焦展开说明浮层，复杂解释收在这里而不堆在界面上。 */
export function InfoTip({ label, children }: { label: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ left: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (!target || btnRef.current?.contains(target) || popRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  const toggle = () => {
    if (!open && btnRef.current) {
      const rect = btnRef.current.getBoundingClientRect();
      const width = Math.min(280, window.innerWidth - 16);
      setPos({ left: Math.max(8, Math.min(window.innerWidth - width - 8, rect.left - 8)), top: Math.min(window.innerHeight - 120, rect.bottom + 8) });
    }
    setOpen((v) => !v);
  };
  return (
    <>
      <button ref={btnRef} type="button" onClick={toggle} aria-label={label} aria-expanded={open} title={label} className="ui-press inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[var(--ink-tertiary)] transition hover:bg-black/[0.05] hover:text-[var(--ink-primary)]">
        <CircleAlert className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
      </button>
      {mounted && open && pos && createPortal(
        <div ref={popRef} role="tooltip" className="ui-menu ui-enter-scale fixed z-[70] w-[280px] px-3.5 py-3 text-xs leading-5 text-[var(--ink-secondary)]" style={{ left: pos.left, top: pos.top }}>
          {children}
        </div>, document.body)}
    </>
  );
}
/** 会话行：标题 + 悬停操作（重命名 / 归档 / 删除），内联重命名不依赖原生弹窗。 */
export function SessionItem({
  title, active = false, archived = false, onSelect, onRename, onArchive, onDelete,
}: {
  title: string;
  active?: boolean;
  archived?: boolean;
  onSelect: () => void;
  onRename?: (title: string) => void;
  onArchive?: () => void;
  onDelete?: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(title);
  useEffect(() => { if (!editing) setValue(title); }, [title, editing]);
  const commit = () => {
    const next = value.trim();
    setEditing(false);
    if (next && next !== title) onRename?.(next);
  };
  if (editing) {
    return (
      <div className="flex items-center gap-1 rounded-xl bg-black/[0.04] px-2 py-1">
        <input autoFocus value={value} maxLength={60} aria-label="重命名会话" onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") commit(); if (e.key === "Escape") { setValue(title); setEditing(false); } }}
          onBlur={commit} className="min-w-0 flex-1 rounded-lg border border-[var(--brand)] bg-white px-2 py-1 text-[13px] outline-none" />
        <button type="button" aria-label="保存名称" title="保存" onMouseDown={(e) => e.preventDefault()} onClick={commit} className="ui-icon-btn h-7 w-7 text-[var(--brand)]"><Check className="h-3.5 w-3.5" /></button>
      </div>
    );
  }
  return (
    <div className={cn("group flex items-center gap-1 rounded-xl pr-1 transition-colors", active ? "bg-black/[0.055]" : "hover:bg-black/[0.04]")}>
      <button type="button" onClick={onSelect} aria-current={active ? "page" : undefined} className="min-w-0 flex-1 truncate px-2.5 py-2 text-left text-[13px] text-[var(--ink-primary)]">{title || "新对话"}</button>
      <span className="flex shrink-0 items-center opacity-100 transition-opacity sm:opacity-0 sm:group-hover:opacity-100 sm:group-focus-within:opacity-100">
        {onRename && <button type="button" aria-label="重命名会话" title="重命名" onClick={(e) => { e.stopPropagation(); setEditing(true); }} className="ui-icon-btn h-7 w-7"><Pencil className="h-3.5 w-3.5" /></button>}
        {onArchive && <button type="button" aria-label={archived ? "恢复会话" : "归档会话"} title={archived ? "恢复" : "归档"} onClick={(e) => { e.stopPropagation(); onArchive(); }} className="ui-icon-btn h-7 w-7"><Archive className="h-3.5 w-3.5" /></button>}
        {onDelete && <button type="button" aria-label="删除会话" title="删除" onClick={(e) => { e.stopPropagation(); onDelete(); }} className="ui-icon-btn h-7 w-7 hover:!text-rose-600"><Trash2 className="h-3.5 w-3.5" /></button>}
      </span>
    </div>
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
