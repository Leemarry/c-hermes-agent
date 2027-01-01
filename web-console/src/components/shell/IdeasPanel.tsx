"use client";
import React, { useEffect, useMemo, useState } from "react";
import { Lightbulb, RefreshCw } from "lucide-react";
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
  readLocalPosts,
  sortFeedEntries,
  type LocalWorkspacePost,
  type WorkspaceFeedEntry,
} from "@/components/shell/workspaceFeed";
import { useWorkspaceFeedExtras } from "@/components/shell/useWorkspaceFeedExtras";
import type { Drawer } from "@/lib/types";
type IdeasPanelProps = {
  token: string;
  currentUserName: string;
  accessibleDrawers: Drawer[];
  discoverableDrawers: Drawer[];
  eventTick: number;
  onOpenDrawer: (drawerId: string) => void;
  onApplyDrawer: (drawer: Drawer) => void;
  onOpenAssistants: () => void;
  onOpenModelsAdmin?: () => void;
  onCreateDrawer: () => void;
};
export function IdeasPanel({
  token,
  currentUserName,
  accessibleDrawers,
  discoverableDrawers,
  eventTick,
  onOpenDrawer,
  onApplyDrawer,
  onOpenAssistants,
  onOpenModelsAdmin,
  onCreateDrawer,
}: IdeasPanelProps) {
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
      sortFeedEntries([ ...insightToEntries(insightRuns), ...governanceToEntries(governance, { wikiOnly: true }), ...localPostsToEntries(posts, "idea"), ]).map((entry) =>
        entry.drawerId && !entry.drawerName ? { ...entry, drawerName: drawerNames[entry.drawerId] ?? null } : entry,
      ),
    [insightRuns, governance, posts, drawerNames],
  );
  const startChat = (entry: WorkspaceFeedEntry) => {
    setContext({ id: entry.id, title: entry.title, summary: entry.body.slice(0, 240) });
    if (!split) setSplit(true);
  };
  const openSource = (entry: WorkspaceFeedEntry) => {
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
      rightLabel="灵感信息流"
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
              <h1 className="ui-page-title flex items-center gap-1.5">灵感<InfoTip label="团队的想法和发现">团队的想法和发现</InfoTip></h1>
            </div>
            <button type="button" onClick={() => setReloadNonce((n) => n + 1)} disabled={loading} aria-label="刷新灵感" title="刷新灵感" className="ui-icon-btn mt-1 shrink-0 disabled:opacity-40">
              <RefreshCw className={loading ? "h-4 w-4 animate-spin" : "h-4 w-4"} strokeWidth={1.75} />
            </button>
          </header>
          <WorkspacePublishBox scope="idea" author={currentUserName} placeholderTitle="一句话说清你的想法…" placeholderBody="补充背景，或你希望怎么推进…" onPublished={(post) => setPosts((current) => [post, ...current])} />
          {loading && entries.length === 0 ? (
            <div className="mt-5 space-y-5" aria-label="正在加载灵感">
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
            <EmptyState icon={Lightbulb} className="py-16">
              <p className="text-sm font-medium text-[#1d1d1f]">还没有灵感</p>
              <p className="text-xs text-[#8e8e93]">写下第一条想法，或等巡检发现。</p>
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
