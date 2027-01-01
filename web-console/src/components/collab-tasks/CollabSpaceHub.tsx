"use client";
import React, { useState } from "react";
import { MessagesSquare, Plus } from "lucide-react";
import { Button, EmptyState } from "@/components/ui";
import { DrawerWorkspace } from "@/components/DrawerWorkspace";
import { SpaceChatWorkspace } from "@/components/space-chat/SpaceChatWorkspace";
import type { Department, Drawer, User, UserGroup } from "@/lib/types";
import { CollabTasksWorkspace } from "./CollabTasksWorkspace";

export type CollabHubTab = "tasks" | "chat" | "files";

const HUB_TABS: ReadonlyArray<{ key: CollabHubTab; label: string }> = [
  { key: "tasks", label: "协作任务" },
  { key: "chat", label: "轻群聊" },
  { key: "files", label: "空间文件" },
];

/**
 * 工作台内嵌的「协作办公」中心（不跳离主壳体）：
 * 唯一一处导航 = 一行细页头（空间名 + 常规下划线页签），
 * 下面原地切换「协作任务 / 轻群聊 / 空间文件」，三个视图都懒挂载并保持状态，不跳页、不丢进度。
 */
export function CollabSpaceHub({
  token,
  currentUser,
  drawer,
  tab,
  onTabChange,
  onCreateCollab,
  allAccessibleDrawers,
  users,
  departments,
  groups,
  eventTick,
  onRefreshAll,
  onJumpToWiki,
}: {
  token: string;
  currentUser: User;
  drawer: Drawer | null;
  tab: CollabHubTab;
  onTabChange: (tab: CollabHubTab) => void;
  onCreateCollab: () => void;
  allAccessibleDrawers: Drawer[];
  users: User[];
  departments: Department[];
  groups: UserGroup[];
  eventTick: number;
  onRefreshAll: () => Promise<void>;
  onJumpToWiki?: (drawerId: string, wikiPageId: string) => void;
}) {
  const [visitedChat, setVisitedChat] = useState(tab === "chat");
  const [visitedTasks, setVisitedTasks] = useState(tab === "tasks");
  const [visitedFiles, setVisitedFiles] = useState(tab === "files");

  if (tab === "chat" && !visitedChat) setVisitedChat(true);
  if (tab === "tasks" && !visitedTasks) setVisitedTasks(true);
  if (tab === "files" && !visitedFiles) setVisitedFiles(true);

  if (!drawer) {
    return (
      <div className="mx-auto flex min-h-[60vh] max-w-lg items-center justify-center">
        <EmptyState icon={MessagesSquare} className="ui-card w-full py-14">
          <span className="text-base font-semibold text-[var(--ink-primary)]">还没有协作空间</span>
          <span className="max-w-sm text-xs leading-5 text-[var(--ink-secondary)]">
            从个人配额里划出一个协作空间，就能把成员拉进来立目标、排任务依赖连线图、在空间轻群聊里 @AI 协同推进。
          </span>
          <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={onCreateCollab}>
            新建协作空间
          </Button>
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="collab-hub space-y-3.5">
      <header className="collab-hub-bar">
        <h2 className="collab-hub-name" title={drawer.name}>{drawer.name}</h2>
        <div className="collab-hub-tabs" role="tablist" aria-label="协作办公视图">
          {HUB_TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              onClick={() => onTabChange(item.key)}
              className={tab === item.key ? "collab-hub-tab collab-hub-tab-active" : "collab-hub-tab"}
            >
              {item.label}
            </button>
          ))}
        </div>
      </header>

      {(visitedTasks || tab === "tasks") && (
        <div role="tabpanel" aria-hidden={tab !== "tasks"} className={tab === "tasks" ? "block" : "hidden"}>
          <CollabTasksWorkspace
            key={`tasks:${drawer.id}`}
            drawerId={drawer.id}
            embedded
            tokenProp={token}
            drawerName={drawer.name}
            canEdit={drawer.capabilities.includes("edit_own")}
            active={tab === "tasks"}
            onOpenChat={() => onTabChange("chat")}
          />
        </div>
      )}

      {(visitedChat || tab === "chat") && (
        <div role="tabpanel" aria-hidden={tab !== "chat"} className={tab === "chat" ? "block" : "hidden"}>
          <SpaceChatWorkspace
            key={`chat:${drawer.id}`}
            drawerId={drawer.id}
            embedded
            tokenProp={token}
            drawerNameProp={drawer.name}
            drawerTypeProp={drawer.drawer_type}
            currentUserIdProp={currentUser.id}
            onOpenTaskGraph={() => onTabChange("tasks")}
          />
        </div>
      )}

      {(visitedFiles || tab === "files") && (
        <div role="tabpanel" aria-hidden={tab !== "files"} className={tab === "files" ? "block" : "hidden"}>
          <DrawerWorkspace
            key={`files:${drawer.id}`}
            embedded
            token={token}
            currentUser={currentUser}
            drawer={drawer}
            allAccessibleDrawers={allAccessibleDrawers}
            users={users}
            departments={departments}
            groups={groups}
            eventTick={eventTick}
            initialTab="files"
            onJumpToWiki={onJumpToWiki}
            onRefreshAll={onRefreshAll}
          />
        </div>
      )}
    </div>
  );
}
