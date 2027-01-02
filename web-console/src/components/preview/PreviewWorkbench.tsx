"use client";
import React, { useEffect, useState } from "react";
import {
  Check,
  Copy,
  Download,
  FileCode2,
  FileText,
  Film,
  FolderPlus,
  Image as ImageIcon,
  Maximize2,
  Minimize2,
  PanelRightClose,
  RefreshCw,
  X,
} from "lucide-react";
import { Button, Spinner, cn } from "@/components/ui";
import { EvidenceTag } from "@/components/run-progress/EvidenceTag";
import { REPORT_IFRAME_SANDBOX } from "@/components/run-progress/ReportPreviewCard";
import type { EvidenceTier } from "@/components/run-progress/runProgressLogic";
import { SafeMarkdown } from "./SafeMarkdown";
import {
  defaultMimeForKind,
  formatPreviewText,
  isTextPreviewKind,
  officeDeliverableLabel,
  previewKindLabel,
  safeDownloadFileName,
  supportsSourceToggle,
  triggerBlobDownload,
  type PreviewFileKind,
  type PreviewTab,
  type PreviewViewMode,
} from "./previewLogic";

export interface PreviewWorkbenchProps {
  tabs: PreviewTab[];
  activeTabId: string | null;
  maximized?: boolean;
  onSelectTab: (tabId: string) => void;
  onCloseTab: (tabId: string) => void;
  onClosePane: () => void;
  onToggleMaximize?: () => void;
  onRetryTab?: (tab: PreviewTab) => void;
  onSaveReport?: (tab: PreviewTab) => void | Promise<void>;
  onDownloadTab?: (tab: PreviewTab) => void | Promise<void>;
  className?: string;
}

const TIER_ORDER: EvidenceTier[] = ["verified", "derived", "inferred", "unknown"];

function kindIcon(kind: PreviewFileKind) {
  if (kind === "html") return FileCode2;
  if (kind === "video") return Film;
  if (kind === "image") return ImageIcon;
  return FileText;
}

/**
 * IDE 式右侧多标签预览工作台：
 * 支持 HTML（受限沙箱 srcDoc，仅 allow-downloads，禁脚本与同源）、Markdown、文本 / JSON、图片、视频（MP4/WebM）、PDF 多标签切换预览与原始文本查看。
 */
export function PreviewWorkbench({
  tabs,
  activeTabId,
  maximized = false,
  onSelectTab,
  onCloseTab,
  onClosePane,
  onToggleMaximize,
  onRetryTab,
  onSaveReport,
  onDownloadTab,
  className,
}: PreviewWorkbenchProps) {
  const activeTab = tabs.find((tab) => tab.id === activeTabId) ?? tabs[0] ?? null;
  const [viewModeByTab, setViewModeByTab] = useState<Record<string, PreviewViewMode>>({});
  const [copiedTabId, setCopiedTabId] = useState<string | null>(null);
  const [imageFit, setImageFit] = useState<Record<string, boolean>>({});
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    setNotice(null);
  }, [activeTab?.id]);

  if (!activeTab) return null;

  const canToggleSource = supportsSourceToggle(activeTab);
  const viewMode: PreviewViewMode = canToggleSource ? viewModeByTab[activeTab.id] ?? "preview" : "preview";
  const textContent = activeTab.content ?? "";
  const hasText = isTextPreviewKind(activeTab.kind) && textContent.length > 0;
  const hasBlob = Boolean(activeTab.blobUrl);
  const summaryRows = activeTab.evidenceSummary
    ? TIER_ORDER.map((tier) => ({ tier, count: Math.max(0, Number(activeTab.evidenceSummary?.[tier] || 0)) })).filter((row) => row.count > 0)
    : [];
  const fitWindow = imageFit[activeTab.id] ?? true;

  const handleCopy = async () => {
    if (!hasText || typeof navigator === "undefined" || !navigator.clipboard) {
      setNotice("当前环境不支持一键复制，请选中文本复制。");
      return;
    }
    try {
      await navigator.clipboard.writeText(textContent);
      setCopiedTabId(activeTab.id);
      window.setTimeout(() => setCopiedTabId((curr) => (curr === activeTab.id ? null : curr)), 1600);
    } catch {
      setNotice("复制失败，请手动选中文本复制。");
    }
  };

  const handleDownload = () => {
    setNotice(null);
    if (onDownloadTab) {
      void onDownloadTab(activeTab);
      return;
    }
    const fileName = safeDownloadFileName(activeTab.title, activeTab.kind);
    if (isTextPreviewKind(activeTab.kind) && hasText) {
      const ok = triggerBlobDownload(fileName, new Blob([textContent], { type: activeTab.mimeType || defaultMimeForKind(activeTab.kind) }));
      if (!ok) setNotice("当前环境无法直接下载。");
      return;
    }
    if (hasBlob && activeTab.blobUrl) {
      const link = document.createElement("a");
      link.href = activeTab.blobUrl;
      link.download = fileName;
      link.rel = "noopener";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      return;
    }
    setNotice("文件尚未加载完成，请稍后再试。");
  };

  return (
    <aside
      aria-label="右侧文档预览工作台"
      data-preview-workbench="true"
      className={cn(
        "flex min-h-0 flex-col overflow-hidden border border-[var(--line-soft)] bg-white",
        maximized
          ? "fixed inset-2 z-[60] rounded-[18px] shadow-[var(--shadow-float)] lg:inset-4"
          : "fixed inset-0 z-[60] lg:static lg:z-auto lg:h-full lg:rounded-[18px]",
        className,
      )}
    >
      {/* 多标签栏 */}
      <div className="flex h-10 shrink-0 items-center border-b border-[var(--line-soft)] bg-[#fafafa] px-1.5">
        <div role="tablist" aria-label="已打开的预览标签" className="no-scrollbar flex min-w-0 flex-1 items-center gap-1 overflow-x-auto px-0.5">
          {tabs.map((tab) => {
            const Icon = kindIcon(tab.kind);
            const selected = tab.id === activeTab.id;
            return (
              <div
                key={tab.id}
                role="presentation"
                className={cn(
                  "group flex h-8 max-w-[210px] shrink-0 items-center gap-1.5 rounded-lg border px-2.5 text-xs transition-colors",
                  selected
                    ? "border-[var(--line-soft)] bg-white font-semibold text-[var(--ink-primary)]"
                    : "border-transparent bg-transparent text-[var(--ink-secondary)] hover:bg-black/[0.04] hover:text-[var(--ink-primary)]",
                )}
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  title={tab.title}
                  onClick={() => onSelectTab(tab.id)}
                  className="flex min-w-0 flex-1 items-center gap-1.5 text-left"
                >
                  <Icon className={cn("h-3.5 w-3.5 shrink-0", selected ? "text-[var(--brand)]" : "text-[var(--ink-tertiary)]")} strokeWidth={1.75} aria-hidden="true" />
                  <span className="truncate">{tab.title}</span>
                </button>
                <button
                  type="button"
                  aria-label={`关闭标签：${tab.title}`}
                  title="关闭标签"
                  onClick={() => onCloseTab(tab.id)}
                  className="ui-press inline-flex h-4 w-4 shrink-0 items-center justify-center rounded text-[var(--ink-tertiary)] hover:bg-black/[0.08] hover:text-[var(--ink-primary)]"
                >
                  <X className="h-3 w-3" strokeWidth={1.75} aria-hidden="true" />
                </button>
              </div>
            );
          })}
        </div>

        <div className="ml-1 flex shrink-0 items-center gap-0.5">
          {onToggleMaximize && (
            <button
              type="button"
              onClick={onToggleMaximize}
              aria-label={maximized ? "还原预览窗口" : "最大化预览窗口"}
              title={maximized ? "还原" : "最大化"}
              className="ui-press inline-flex h-7 w-7 items-center justify-center rounded-lg text-[var(--ink-secondary)] hover:bg-black/[0.05] hover:text-[var(--ink-primary)]"
            >
              {maximized ? <Minimize2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" /> : <Maximize2 className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />}
            </button>
          )}
          <button
            type="button"
            onClick={onClosePane}
            aria-label="收起右侧预览"
            title="收起预览"
            className="ui-press inline-flex h-7 w-7 items-center justify-center rounded-lg text-[var(--ink-secondary)] hover:bg-black/[0.05] hover:text-[var(--ink-primary)]"
          >
            <PanelRightClose className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>
      </div>

      {/* 文档工具栏 */}
      <div className="flex shrink-0 flex-col gap-2 border-b border-[var(--line-soft)] px-3.5 py-2 sm:flex-row sm:flex-wrap sm:items-center">
        <div className="flex min-w-0 items-center gap-2 sm:flex-1">
          <span className="truncate text-[13px] font-semibold text-[var(--ink-primary)]" title={activeTab.title}>
            {activeTab.title}
          </span>
          <span className="ui-chip shrink-0">
            {officeDeliverableLabel(activeTab.title, activeTab.mimeType) || previewKindLabel(activeTab.kind, activeTab.sourceType)}
          </span>
          {activeTab.visualQa && (
            <span
              className={cn(
                "shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium",
                activeTab.visualQa.passed ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800",
              )}
              title={activeTab.visualQa.summary || undefined}
            >
              {activeTab.visualQa.passed
                ? (activeTab.visualQa.auto_repaired ? "视觉自检已自动修复通过" : "视觉自检通过")
                : "视觉自检待复核"}
            </span>
          )}
          {activeTab.originId && (
            <span className="ui-chip shrink-0" title={`来源 origin_id：${activeTab.originId}`}>
              来源 {activeTab.originId.slice(0, 8)}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {canToggleSource && (
            <div role="group" aria-label="预览模式" className="inline-flex rounded-full bg-[var(--fill-subtle)] p-0.5 text-[11px] font-semibold">
              <button
                type="button"
                aria-pressed={viewMode === "preview"}
                onClick={() => setViewModeByTab((prev) => ({ ...prev, [activeTab.id]: "preview" }))}
                className={cn(
                  "rounded-full px-2.5 py-1 transition-colors",
                  viewMode === "preview" ? "bg-white text-[var(--ink-primary)] shadow-[0_1px_2px_rgba(0,0,0,0.06)]" : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                )}
              >
                预览
              </button>
              <button
                type="button"
                aria-pressed={viewMode === "source"}
                onClick={() => setViewModeByTab((prev) => ({ ...prev, [activeTab.id]: "source" }))}
                className={cn(
                  "rounded-full px-2.5 py-1 transition-colors",
                  viewMode === "source" ? "bg-white text-[var(--ink-primary)] shadow-[0_1px_2px_rgba(0,0,0,0.06)]" : "text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]",
                )}
              >
                原始文本
              </button>
            </div>
          )}

          {activeTab.kind === "image" && hasBlob && (
            <Button
              variant="soft"
              size="xs"
              onClick={() => setImageFit((prev) => ({ ...prev, [activeTab.id]: !fitWindow }))}
            >
              {fitWindow ? "原始大小" : "适应窗口"}
            </Button>
          )}

          {hasText && (
            <Button
              variant="soft"
              size="xs"
              icon={copiedTabId === activeTab.id ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              onClick={() => void handleCopy()}
            >
              {copiedTabId === activeTab.id ? "已复制" : "复制"}
            </Button>
          )}

          <Button
            variant="soft"
            size="xs"
            icon={<Download className="h-3.5 w-3.5" />}
            disabled={!hasText && !hasBlob && !onDownloadTab}
            onClick={handleDownload}
          >
            下载
          </Button>

          {activeTab.sourceType === "report" && onSaveReport && (
            <Button
              variant="soft"
              size="xs"
              icon={<FolderPlus className="h-3.5 w-3.5" />}
              loading={activeTab.saving}
              disabled={!hasText || activeTab.saving || activeTab.saved}
              onClick={() => void onSaveReport(activeTab)}
            >
              {activeTab.saved ? "已回存空间" : "回存空间"}
            </Button>
          )}
        </div>
      </div>

      {summaryRows.length > 0 && (
        <div className="flex shrink-0 flex-wrap items-center gap-1.5 border-b border-[var(--line-soft)] bg-[#fafafa] px-3.5 py-1.5">
          <span className="text-[11px] text-[var(--ink-tertiary)]">证据分级</span>
          {summaryRows.map((row) => (
            <span key={row.tier} className="inline-flex items-center gap-1">
              <EvidenceTag tier={row.tier} />
              <span className="text-[11px] tabular-nums text-[var(--ink-secondary)]">{row.count}</span>
            </span>
          ))}
        </div>
      )}

      {notice && (
        <p role="alert" className="shrink-0 border-b border-amber-200 bg-amber-50 px-3.5 py-1.5 text-xs text-amber-800">
          {notice}
        </p>
      )}

      {/* 内容主区 */}
      <div className="min-h-0 flex-1 overflow-auto bg-white">
        {activeTab.loading ? (
          <div className="flex h-full min-h-[260px] flex-col items-center justify-center gap-2 text-xs text-[var(--ink-secondary)]">
            <Spinner className="h-5 w-5 text-[var(--brand)]" />
            正在读取「{activeTab.title}」…
          </div>
        ) : activeTab.error ? (
          <div className="flex h-full min-h-[260px] flex-col items-center justify-center gap-3 px-6 text-center">
            <p className="text-sm font-medium text-red-700">{activeTab.error}</p>
            {onRetryTab && (
              <Button variant="outline" size="sm" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => onRetryTab(activeTab)}>
                重试加载
              </Button>
            )}
          </div>
        ) : activeTab.kind === "html" ? (
          hasText ? (
            viewMode === "source" ? (
              <pre className="h-full overflow-auto whitespace-pre-wrap break-words p-4 font-mono text-[12.5px] leading-6 text-[var(--ink-primary)]">
                {textContent}
              </pre>
            ) : (
              <iframe
                title={`报告预览：${activeTab.title}`}
                sandbox={REPORT_IFRAME_SANDBOX}
                srcDoc={textContent}
                referrerPolicy="no-referrer"
                className="block h-full min-h-[420px] w-full border-0 bg-white"
              />
            )
          ) : (
            <EmptyPreview message="HTML 内容为空，未能渲染预览。" />
          )
        ) : activeTab.kind === "markdown" ? (
          hasText ? (
            viewMode === "source" ? (
              <pre className="whitespace-pre-wrap break-words p-5 font-mono text-[12.5px] leading-6 text-[var(--ink-primary)]">
                {textContent}
              </pre>
            ) : (
              <div className="p-6">
                <SafeMarkdown content={textContent} />
              </div>
            )
          ) : (
            <EmptyPreview message="Markdown 文件内容为空。" />
          )
        ) : activeTab.kind === "text" ? (
          hasText ? (
            <pre className="whitespace-pre-wrap break-words p-5 font-mono text-[12.5px] leading-6 text-[var(--ink-primary)]">
              {viewMode === "preview" ? formatPreviewText(textContent, activeTab.title, activeTab.mimeType) : textContent}
            </pre>
          ) : (
            <EmptyPreview message="文本文件内容为空。" />
          )
        ) : activeTab.kind === "video" ? (
          hasBlob && activeTab.blobUrl ? (
            <div className="flex h-full min-h-[300px] items-center justify-center bg-black p-3">
              <video controls preload="metadata" src={activeTab.blobUrl} className="max-h-full max-w-full rounded-lg bg-black" aria-label={`视频预览：${activeTab.title}`} />
            </div>
          ) : (
            <EmptyPreview message="视频文件尚未加载。" />
          )
        ) : activeTab.kind === "image" ? (
          hasBlob && activeTab.blobUrl ? (
            <div className={cn("flex min-h-full bg-[#fafafa] p-4", fitWindow ? "items-center justify-center" : "items-start justify-start overflow-auto")}>
              <img
                src={activeTab.blobUrl}
                alt={activeTab.title}
                className={cn("rounded-lg border border-[var(--line-soft)] bg-white", fitWindow ? "max-h-full max-w-full object-contain" : "max-w-none")}
              />
            </div>
          ) : (
            <EmptyPreview message="图片尚未加载。" />
          )
        ) : activeTab.kind === "pdf" ? (
          hasBlob && activeTab.blobUrl ? (
            <iframe
              title={`PDF 预览：${activeTab.title}`}
              src={activeTab.blobUrl}
              referrerPolicy="no-referrer"
              className="block h-full min-h-[480px] w-full border-0 bg-white"
            />
          ) : (
            <EmptyPreview message="PDF 文档尚未加载。" />
          )
        ) : (
          <div className="flex h-full min-h-[260px] flex-col items-center justify-center gap-3 px-6 text-center text-sm text-[var(--ink-secondary)]">
            {officeDeliverableLabel(activeTab.title, activeTab.mimeType) ? (
              <>
                <p className="font-semibold text-[var(--ink-primary)]">
                  {officeDeliverableLabel(activeTab.title, activeTab.mimeType)}
                </p>
                <p className="max-w-sm text-xs leading-5 text-[var(--ink-tertiary)]">
                  该成品为标准可编辑办公文件（已保留来源血缘），点击下方按钮直接下载并在本地软件中打开编辑。
                </p>
              </>
            ) : (
              <p>该文件格式暂不支持浏览器内嵌渲染，请下载后查看。</p>
            )}
            <Button variant="primary" size="sm" icon={<Download className="h-3.5 w-3.5" />} onClick={handleDownload}>
              下载文件
            </Button>
          </div>
        )}
      </div>

      {activeTab.kind === "html" && viewMode === "preview" && hasText && (
        <p className="shrink-0 border-t border-[var(--line-soft)] bg-[#fafafa] px-3.5 py-1.5 text-[11px] leading-4 text-[var(--ink-tertiary)]">
          安全沙箱预览：仅允许下载，不执行脚本，也不会访问宿主页面。
        </p>
      )}
    </aside>
  );
}

function EmptyPreview({ message }: { message: string }) {
  return (
    <div className="flex h-full min-h-[240px] items-center justify-center px-6 text-center text-xs text-[var(--ink-tertiary)]">
      {message}
    </div>
  );
}
