"use client";
import React, { useState } from "react";
import { FolderOpen, ListTodo, MessageSquare, MessagesSquare, Plus } from "lucide-react";
import { Button, EmptyState, Tabs } from "@/components/ui";
import { SpaceChatWorkspace } from "@/components/space-chat/SpaceChatWorkspace";
import type { Drawer } from "@/lib/types";
import { CollabTasksWorkspace } from "./CollabTasksWorkspace";

export type CollabHubTab = "tasks" | "chat";

const HUB_TABS: ReadonlyArray<{ key: CollabHubTab; label: string }> = [
  { key: "tasks", label: "协作任务" },
  { key: "chat", label: "轻群聊" },
];

/**
 * 工作台内嵌的「协作办公」中心（不跳离主壳体）：
 * 左侧二级导航按抽屉结构列出所有协同空间，右侧主区一键切换「协作任务（看板 / 光影连线图 / 列表）」与「轻群聊」。
 */
export function CollabSpaceHub({
  token,
  currentUserId,
  drawer,
  tab,
  onTabChange,
  onOpenFiles,
  onCreateCollab,
}: {
  token: string;
  currentUserId: string;
  drawer: Drawer | null;
  tab: CollabHubTab;
  onTabChange: (tab: CollabHubTab) => void;
  onOpenFiles: (drawerId: string) => void;
  onCreateCollab: () => void;
}) {
  const [visitedChat, setVisitedChat] = useState(tab === "chat");
  const [visitedTasks, setVisitedTasks] = useState(tab === "tasks");

  if (tab === "chat" && !visitedChat) setVisitedChat(true);
  if (tab === "tasks" && !visitedTasks) setVisitedTasks(true);

  if (!drawer) {
    return (
      <div className="mx-auto flex min-h-[60vh] max-w-lg items-center justify-center">
        <EmptyState icon={MessagesSquare} className="ui-card w-full py-14">
          <span className="text-base font-semibold text-[var(--ink-primary)]">还没有协作空间</span>
          <span className="max-w-sm text-xs leading-5 text-[var(--ink-secondary)]">
            从个人配额里划出一个协作空间，就能把成员拉进来立目标、排光影任务连线图、在空间轻群聊里 @AI 协同推进。
          </span>
          <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={onCreateCollab}>
            新建协作空间
          </Button>
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-[var(--line-soft)] pb-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <span className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--brand-soft)] text-[var(--brand)]">
            {tab === "tasks" ? (
              <ListTodo className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            ) : (
              <MessageSquare className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
            )}
          </span>
          <div className="min-w-0">
            <h2 className="truncate text-[17px] font-semibold tracking-tight text-[var(--ink-primary)]">{drawer.name}</h2>
            <p className="truncate text-xs text-[var(--ink-secondary)]">
              协作空间 · 同一空间内联动目标、依赖连线图与轻群聊，权限随空间实时生效
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Tabs<CollabHubTab> label="协作办公视图" value={tab} onChange={onTabChange} items={HUB_TABS} />
          <Button variant="outline" size="sm" icon={<FolderOpen className="h-4 w-4" strokeWidth={1.75} />} onClick={() => onOpenFiles(drawer.id)}>
            空间文件
          </Button>
        </div>
      </header>

      {(visitedTasks || tab === "tasks") && (
        <div className={tab === "tasks" ? "block" : "hidden"}>
          <CollabTasksWorkspace
            key={`tasks:${drawer.id}`}
            drawerId={drawer.id}
            embedded
            tokenProp={token}
            drawerName={drawer.name}
            onOpenChat={() => onTabChange("chat")}
          />
        </div>
      )}

      {(visitedChat || tab === "chat") && (
        <div className={tab === "chat" ? "block" : "hidden"}>
          <SpaceChatWorkspace
            key={`chat:${drawer.id}`}
            drawerId={drawer.id}
            embedded
            tokenProp={token}
            drawerNameProp={drawer.name}
            drawerTypeProp={drawer.drawer_type}
            currentUserIdProp={currentUserId}
            onOpenTaskGraph={() => onTabChange("tasks")}
          />
        </div>
      )}
    </div>
  );
}
