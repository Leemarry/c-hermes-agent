"use client";
import React, { useEffect, useMemo, useState } from "react";
import { Newspaper, RefreshCw } from "lucide-react";
import { EmptyState, InfoTip, Skeleton, useToast } from "@/components/ui";
import { SplitChatPane, type SplitChatContext } from "@/components/shell/SplitChatPane";
import { SplitWorkspaceShell, useSplitState } from "@/components/shell/SplitWorkspaceShell";
import { WorkspaceFeedCard } from "@/components/shell/WorkspaceFeedCard";
import { WorkspacePublishBox } from "@/components/shell/WorkspacePublishBox";
import {
  drawerNameMap,
  governanceToEntries,
  insightToEntries,
  localPostsToEntries,
  notificationToEntries,
  readLocalPosts,
  sortFeedEntries,
  type LocalWorkspacePost,
  type WorkspaceFeedEntry,
} from "@/components/shell/workspaceFeed";
import { useWorkspaceFeedExtras } from "@/components/shell/useWorkspaceFeedExtras";
import type { Drawer, NotificationInboxItem } from "@/lib/types";
type FeedPanelProps = {
  token: string;
  currentUserName: string;
  accessibleDrawers: Drawer[];
  discoverableDrawers: Drawer[];
  notifItems: NotificationInboxItem[];
  eventTick: number;
  onOpenDrawer: (drawerId: string) => void;
  onOpenNotificationItem: (item: NotificationInboxItem) => void;
  onApplyDrawer: (drawer: Drawer) => void;
  onOpenAssistants: () => void;
  onOpenModelsAdmin?: () => void;
  onCreateDrawer: () => void;
};
export function FeedPanel({
  token,
  currentUserName,
  accessibleDrawers,
  discoverableDrawers,
  notifItems,
  eventTick,
  onOpenDrawer,
  onOpenNotificationItem,
  onApplyDrawer,
  onOpenAssistants,
  onOpenModelsAdmin,
  onCreateDrawer,
}: FeedPanelProps) {
  const toast = useToast();
  const [split, setSplit] = useSplitState();
  const [context, setContext] = useState<SplitChatContext | null>(null);
  const [posts, setPosts] = useState<LocalWorkspacePost[]>([]);
  const [reloadNonce, setReloadNonce] = useState(0);
  const { insightRuns, governance, loading } = useWorkspaceFeedExtras(token, eventTick + reloadNonce);
  useEffect(() => { setPosts(readLocalPosts()); }, []);
  const drawerNames = useMemo(() => drawerNameMap(accessibleDrawers), [accessibleDrawers]);
  const entries = useMemo(
    () =>
      sortFeedEntries([
        ...notificationToEntries(notifItems, drawerNames),
        ...insightToEntries(insightRuns),
        ...governanceToEntries(governance),
        ...localPostsToEntries(posts, "feed"),
      ]),
    [notifItems, drawerNames, insightRuns, governance, posts],
  );
  const startChat = (entry: WorkspaceFeedEntry) => {
    setContext({ id: entry.id, title: entry.title, summary: entry.body.slice(0, 240) });
    if (!split) setSplit(true);
  };
  const openSource = (entry: WorkspaceFeedEntry) => {
    if (entry.notification) {
      onOpenNotificationItem(entry.notification);
      return;
    }
    if (entry.drawerId && accessibleDrawers.some((drawer) => drawer.id === entry.drawerId)) {
      onOpenDrawer(entry.drawerId);
      return;
    }
    toast.info("暂无可直达的来源（可能无权访问原空间或内容已归档）");
  };
  return (
    <SplitWorkspaceShell
      split={split}
      onSplitChange={setSplit}
      rightLabel="动态信息流"
      left={
        <SplitChatPane
          token={token}
          accessibleDrawers={accessibleDrawers}
          discoverableDrawers={discoverableDrawers}
          onApplyDrawer={onApplyDrawer}
          onOpenAssistants={onOpenAssistants}
          onOpenModelsAdmin={onOpenModelsAdmin}
          onCreateDrawer={onCreateDrawer}
          onOpenDrawer={onOpenDrawer}
          context={context}
          onClearContext={() => setContext(null)}
          onCollapse={() => setSplit(false)}
        />
      }
      right={
        <div className="mx-auto w-full max-w-[720px] px-4 py-6 sm:px-6 lg:py-8">
          <header className="mb-5 flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h1 className="ui-page-title flex items-center gap-1.5">动态<InfoTip label="文件更新和团队消息">文件更新和团队消息</InfoTip></h1>
            </div>
            <button type="button" onClick={() => setReloadNonce((n) => n + 1)} disabled={loading} aria-label="刷新动态" title="刷新动态" className="ui-icon-btn mt-1 shrink-0 disabled:opacity-40">
              <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} strokeWidth={1.75} />
            </button>
          </header>
          <WorkspacePublishBox scope="feed" author={currentUserName} placeholderTitle="分享一条团队动态…" placeholderBody="写下进展、结论，或需要同事知道的事…" onPublished={(post) => setPosts((current) => [post, ...current])} />
          {loading && entries.length === 0 ? (
            <div className="mt-5 space-y-5" aria-label="正在加载动态">
              {[0, 1, 2].map((index) => (
                <div key={index} className="flex gap-3 px-3">
                  <Skeleton className="h-9 w-9 shrink-0 rounded-full" />
                  <div className="flex-1 space-y-2 pt-0.5">
                    <Skeleton className="h-4 w-1/3" />
                    <Skeleton className="h-3 w-full" />
                    <Skeleton className="h-3 w-4/5" />
                  </div>
                </div>
              ))}
            </div>
          ) : entries.length === 0 ? (
            <EmptyState icon={Newspaper} className="py-16">
              <p className="text-sm font-medium text-[#1d1d1f]">还没有动态</p>
              <p className="text-xs text-[#8e8e93]">文件更新和团队消息会出现在这里。</p>
            </EmptyState>
          ) : (
            <div className="mt-3 space-y-0.5">
              {entries.map((entry) => (
                <WorkspaceFeedCard key={entry.id} entry={entry} activeContext={context?.id === entry.id} onChat={startChat} onOpenSource={openSource} />
              ))}
            </div>
          )}
        </div>
      }
    />
  );
}
