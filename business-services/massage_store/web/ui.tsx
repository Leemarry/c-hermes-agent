"use client";

import React from "react";

export const inputCls =
  "w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 outline-none focus:border-blue-500 disabled:opacity-60";

export const btnPrimary =
  "inline-flex items-center justify-center rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50";

export const btnGhost =
  "inline-flex items-center justify-center rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50";

export function ErrorBanner({ message }: { message: string }) {
  if (!message) return null;
  return (
    <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-700">{message}</div>
  );
}

export function Notice({ children }: { children: React.ReactNode }) {
  if (!children) return null;
  return <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-700">{children}</div>;
}

export function Badge({ tone, children }: { tone: "green" | "amber" | "red" | "slate" | "blue"; children: React.ReactNode }) {
  const cls: Record<string, string> = {
    green: "bg-emerald-100 text-emerald-700",
    amber: "bg-amber-100 text-amber-700",
    red: "bg-rose-100 text-rose-700",
    blue: "bg-blue-100 text-blue-700",
    slate: "bg-slate-100 text-slate-600",
  };
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${cls[tone]}`}>{children}</span>;
}

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`rounded-xl border border-slate-200 bg-white p-3 shadow-sm sm:p-4 ${className}`}>{children}</div>;
}

export function EmptyState({ text }: { text: string }) {
  return <div className="rounded-xl border border-dashed border-slate-200 bg-slate-50 p-6 text-center text-sm text-slate-500">{text}</div>;
}

export function deviceStatusMeta(status: string): { label: string; tone: "green" | "amber" | "red" | "slate" } {
  switch (status) {
    case "normal":
      return { label: "正常", tone: "green" };
    case "fault":
      return { label: "故障", tone: "red" };
    case "repairing":
      return { label: "维修中", tone: "amber" };
    case "disabled":
      return { label: "已停用", tone: "slate" };
    default:
      return { label: status, tone: "slate" };
  }
}

export function ticketStatusMeta(status: string): { label: string; tone: "green" | "amber" | "red" | "slate" | "blue" } {
  switch (status) {
    case "open":
      return { label: "待接单", tone: "red" };
    case "assigned":
      return { label: "维修中", tone: "amber" };
    case "resolved":
      return { label: "待确认", tone: "blue" };
    case "closed":
      return { label: "已关闭", tone: "green" };
    default:
      return { label: status, tone: "slate" };
  }
}
