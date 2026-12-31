"use client";

import React from "react";

export const inputCls = "ms-input";
export const btnPrimary = "ms-btn-primary";
export const btnGhost = "ms-btn-ghost";

export function ErrorBanner({ message }: { message: string }) {
  if (!message) return null;
  return <div className="ms-alert-error" role="alert">{message}</div>;
}

export function Notice({ children }: { children: React.ReactNode }) {
  if (!children) return null;
  return <div className="ms-alert-ok" role="status">{children}</div>;
}

const BADGE_TONE: Record<string, string> = {
  green: "bg-emerald-500/12 text-emerald-700",
  amber: "bg-amber-500/16 text-amber-800",
  red: "bg-red-500/10 text-red-700",
  blue: "bg-[#0071e3]/10 text-[#0062c4]",
  slate: "bg-slate-500/10 text-slate-600",
};

export function Badge({
  tone,
  children,
}: {
  tone: "green" | "amber" | "red" | "slate" | "blue";
  children: React.ReactNode;
}) {
  return <span className={`ms-badge ${BADGE_TONE[tone] ?? BADGE_TONE.slate}`}>{children}</span>;
}

export function Card({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  return <div className={`ms-card ${className}`}>{children}</div>;
}

export function EmptyState({ text }: { text: string }) {
  return <div className="ms-empty">{text}</div>;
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
