"use client";
import React, { useEffect, useRef, useState } from "react";
import { ExternalLink, FileText, FolderOpen, MessagesSquare, Plus, RefreshCw, Upload } from "lucide-react";
import { Badge, Button, Card, EmptyState, Skeleton, useToast } from "@/components/ui";
import { SpaceChatWorkspace } from "@/components/space-chat/SpaceChatWorkspace";
import { api, formatBytes } from "@/lib/api";
import type { Asset, Department, Drawer, User, UserGroup } from "@/lib/types";
import { CollabTasksWorkspace } from "./CollabTasksWorkspace";

export type CollabHubTab = "tasks" | "chat" | "files";

const HUB_TABS: ReadonlyArray<{ key: CollabHubTab; label: string }> = [
  { key: "tasks", label: "协作任务" },
  { key: "chat", label: "轻群聊" },
  { key: "files", label: "项目文件" },
];

function ProjectFilesPane({
  token,
  drawer,
  eventTick,
  onOpenInDrive,
  onRefreshAll,
}: {
  token: string;
  drawer: Drawer;
  eventTick: number;
  onOpenInDrive?: (drawerId: string) => void;
  onRefreshAll: () => Promise<void>;
}) {
  const toast = useToast();
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [assets, setAssets] = useState<Asset[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const canUpload = drawer.capabilities.includes("upload") || drawer.effective_role === "owner" || drawer.effective_role === "editor";

  const loadAssets = async () => {
    setLoading(true);
    try {
      const list = await api.listAssets(token, drawer.id);
      setAssets(Array.isArray(list) ? list : []);
    } catch (err) {
      toast.error((err as Error).message || "加载项目文件失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadAssets();
  }, [drawer.id, eventTick]);

  const handleUpload = async (file: File) => {
    setUploading(true);
    try {
      await api.uploadAsset(token, drawer.id, file);
      toast.success(`已上传项目资料：${file.name}`);
      await loadAssets();
      await onRefreshAll();
    } catch (err) {
      toast.error((err as Error).message || "上传文件失败");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  const quotaPoolText = drawer.quota.pool_type === "collab_project"
    ? `企业存储池 · 实际已用 ${formatBytes(drawer.quota.used_bytes)} / 上限 ${formatBytes(drawer.quota.quota_limit_bytes)}`
    : `已用 ${formatBytes(drawer.quota.used_bytes)} / ${formatBytes(drawer.quota.quota_limit_bytes)}`;

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-black/[0.06] pb-3.5">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <FolderOpen className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
            <h3 className="text-sm font-semibold text-[#111112]">本项目参考资料与交付物</h3>
            <Badge tone="gray">{assets.length} 份</Badge>
          </div>
          <p className="mt-1 text-xs text-[#6e6e73]">{quotaPoolText} · 完整目录、Wiki、权限与版本回滚请前往企业云盘</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button size="xs" variant="outline" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void loadAssets()} disabled={loading}>刷新</Button>
          {canUpload && (
            <>
              <input ref={fileInputRef} type="file" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) void handleUpload(f); }} />
              <Button size="xs" variant="soft" loading={uploading} icon={<Upload className="h-3.5 w-3.5" />} onClick={() => fileInputRef.current?.click()}>上传参考资料</Button>
            </>
          )}
          {onOpenInDrive && (
            <Button size="xs" variant="primary-soft" icon={<ExternalLink className="h-3.5 w-3.5" />} onClick={() => onOpenInDrive(drawer.id)}>
              去云盘打开完整目录 ↗
            </Button>
          )}
        </div>
      </div>

      {loading ? (
        <div className="space-y-2"><Skeleton className="h-12 w-full rounded-xl" /><Skeleton className="h-12 w-full rounded-xl" /></div>
      ) : assets.length === 0 ? (
        <EmptyState icon={FileText} className="py-10 text-xs">
          <span>本项目还没有参考资料或 AI 交付物。上传参考文档后，AI 执行任务会自动引用。</span>
        </EmptyState>
      ) : (
        <ul className="divide-y divide-black/[0.05]">
          {assets.map((asset) => (
            <li key={asset.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
              <div className="flex min-w-0 items-center gap-2.5">
                <FileText className="h-4 w-4 shrink-0 text-[#6e6e73]" strokeWidth={1.75} />
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-[#111112]">{asset.title}</p>
                  <p className="text-[11px] text-[#8e8e93]">
                    v{asset.current_version_num} · {formatBytes(asset.size_bytes)} · {asset.creator_name || "成员"} · {new Date(asset.updated_at).toLocaleString()}
                  </p>
                </div>
              </div>
              <div className="flex items-center gap-2">
                {asset.tags_json?.includes("visual-qa:pass") && <Badge tone="green">视觉自检通过</Badge>}
                {asset.tags_json?.includes("visual-qa:warn") && <Badge tone="amber">视觉自检提示</Badge>}
                {asset.tags_json?.filter((tag) => !tag.startsWith("visual-qa:")).slice(0, 2).map((tag) => <Badge key={tag} tone="gray">{tag}</Badge>)}
                {asset.can_download && (
                  <Button
                    size="xs"
                    variant="outline"
                    onClick={() => void api.downloadAsset(token, asset.id, asset.title).catch((err) => toast.error((err as Error).message || "下载失败"))}
                  >
                    下载
                  </Button>
                )}
                {onOpenInDrive && (
                  <Button size="xs" variant="outline" onClick={() => onOpenInDrive(drawer.id)}>云盘查看</Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

/**
 * 工作台内嵌的「协作办公」中心（不跳离主壳体）：
 * 一行细页头（项目名 + 页签），原地切换「协作任务 / 轻群聊 / 项目文件」，
 * 「项目文件」仅展示本项目资料与交付物并提供「去云盘打开完整目录 ↗」，不再重复嵌入整页云盘工作区。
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
  onOpenInDrive,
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
  onOpenInDrive?: (drawerId: string) => void;
  onJumpToWiki?: (drawerId: string, wikiPageId: string) => void;
}) {
  void allAccessibleDrawers;
  void departments;
  void groups;
  void onJumpToWiki;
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
          <span className="text-base font-semibold text-[var(--ink-primary)]">还没有协作项目</span>
          <span className="max-w-sm text-xs leading-5 text-[var(--ink-secondary)]">
            新建项目占 0 字节，拉跨部门同事一起立目标、排任务依赖连线图，在轻群聊里 @AI 协同推进。
          </span>
          <Button variant="primary" size="sm" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={onCreateCollab}>
            新建协作项目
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
            allCompanyUsers={users}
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
          <ProjectFilesPane
            key={`files:${drawer.id}`}
            token={token}
            drawer={drawer}
            eventTick={eventTick}
            onOpenInDrive={onOpenInDrive}
            onRefreshAll={onRefreshAll}
          />
        </div>
      )}
    </div>
  );
}
