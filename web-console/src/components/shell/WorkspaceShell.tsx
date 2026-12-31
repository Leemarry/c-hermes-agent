"use client";
import React from "react";
/**
 * 二级壳体：一级 Rail + 二级导航 + 主内容区。
 * <1024px 由 globals.css 媒体查询降级：Rail 变横向顶栏，二级导航变覆盖面板。
 */
export function WorkspaceShell({
  rail,
  secondary,
  children,
}: {
  rail: React.ReactNode;
  secondary?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="flex h-screen flex-col overflow-hidden bg-[var(--bg-canvas)] lg:flex-row"> {rail} {secondary} {children} </div>
  );
}
