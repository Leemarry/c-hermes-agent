"use client";
import React, { useEffect, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { api, getStoredToken } from "@/lib/api";
import "./collab-tasks.css";

export type CollabStandaloneTab = "tasks" | "chat";

const TABS: ReadonlyArray<{ key: CollabStandaloneTab; label: string; path: string }> = [
  { key: "tasks", label: "协作任务", path: "tasks" },
  { key: "chat", label: "轻群聊", path: "chat" },
];

/**
 * 协作空间独立深链页的统一薄壳（/spaces/{id}/tasks 与 /spaces/{id}/chat）：
 * 与工作台内嵌协作办公页同一套细页头 + 常规下划线页签，不再用大标题条和胶囊开关。
 */
export function SpaceStandaloneShell({
  drawerId,
  active,
  children,
}: {
  drawerId: string;
  active: CollabStandaloneTab;
  children: React.ReactNode;
}) {
  const [spaceName, setSpaceName] = useState("");

  useEffect(() => {
    let cancelled = false;
    const token = getStoredToken();
    if (!token) return;
    void api.listDrawers(token).then((res) => {
      if (cancelled) return;
      const found = [...res.accessible, ...res.discoverable].find((d) => d.id === drawerId);
      if (found) setSpaceName(found.name);
    }).catch(() => { /* 名称读取失败时保留占位标题，权限错误交由子工作区展示 */ });
    return () => { cancelled = true; };
  }, [drawerId]);

  return (
    <main className="collab-standalone">
      <div className="collab-standalone-inner">
        <header className="collab-hub-bar">
          <div className="collab-standalone-left">
            <a href="/" className="collab-standalone-back" aria-label="返回工作台">
              <ArrowLeft className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />工作台
            </a>
            <h1 className="collab-hub-name" title={spaceName || undefined}>{spaceName || "协作空间"}</h1>
          </div>
          <nav className="collab-hub-tabs" aria-label="协作办公视图">
            {TABS.map((item) => (
              <a
                key={item.key}
                href={`/spaces/${encodeURIComponent(drawerId)}/${item.path}`}
                aria-current={active === item.key ? "page" : undefined}
                className={active === item.key ? "collab-hub-tab collab-hub-tab-active" : "collab-hub-tab"}
              >
                {item.label}
              </a>
            ))}
          </nav>
        </header>
        {children}
      </div>
    </main>
  );
}
