"use client";
import React, { useState } from "react";
import { Download, FileText, FolderPlus } from "lucide-react";
import { Button } from "@/components/ui";
import { downloadHtmlFile } from "@/lib/space-chat-api";
import { EvidenceTag } from "./EvidenceTag";
import type { EvidenceTier } from "./runProgressLogic";

/**
 * 报告预览沙箱白名单：只允许下载，不开放脚本执行、同源访问与顶层跳转。
 * 报告 HTML 只能经 srcDoc 交给 iframe，严禁直接注入宿主页面 DOM。
 */
export const REPORT_IFRAME_SANDBOX = "allow-downloads";

export interface ReportPreviewCardProps {
  title: string;
  /** 报告 HTML 文本（来自 harness 生成、Kernel 资产内容接口读取）。 */
  html?: string | null;
  assetId?: string | null;
  originId?: string | null;
  evidenceSummary?: Partial<Record<EvidenceTier, number>> | null;
  defaultOpen?: boolean;
  loading?: boolean;
  saving?: boolean;
  saved?: boolean;
  onDownload?: () => void;
  onLoad?: () => void | Promise<void>;
  onSaveToSpace?: () => void | Promise<void>;
  onOpenAsset?: (assetId: string) => void;
  /** 打开完整报告视图（传给右侧多标签预览工作台时，卡片收起为摘要入口）。 */
  onOpenReport?: (assetId: string) => void;
}

const TIER_ORDER: EvidenceTier[] = ["verified", "derived", "inferred", "unknown"];

/**
 * 单页 HTML 报告预览卡：受限 iframe sandbox + srcDoc 安全预览 + 一键下载 + 回存空间入口。
 */
export function ReportPreviewCard({
  title,
  html,
  assetId,
  originId,
  evidenceSummary,
  defaultOpen = true,
  loading = false,
  saving = false,
  saved = false,
  onDownload,
  onLoad,
  onSaveToSpace,
  onOpenAsset,
  onOpenReport,
}: ReportPreviewCardProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [notice, setNotice] = useState<string | null>(null);
  const trimmed = (html || "").trim();
  const hasHtml = trimmed.length > 0;
  const opensSidePane = Boolean(assetId && onOpenReport);
  const summaryRows = evidenceSummary
    ? TIER_ORDER.map((tier) => ({ tier, count: Math.max(0, Number(evidenceSummary[tier] || 0)) })).filter((row) => row.count > 0)
    : [];

  const handleDownload = () => {
    setNotice(null);
    if (onDownload) {
      onDownload();
      return;
    }
    if (!hasHtml) {
      setNotice(loading ? "报告正在加载，请稍候…" : "报告内容尚未加载，先点「加载预览」。");
      return;
    }
    const ok = downloadHtmlFile(title, trimmed);
    if (!ok) setNotice("当前环境无法直接下载，请先回存空间后再下载。");
  };

  return (
    <section className="rounded-2xl border border-[var(--line-soft)] bg-white p-3.5" aria-label={`HTML 报告：${title}`}>
      <div className="flex flex-wrap items-center gap-2">
        <FileText className="h-4 w-4 shrink-0 text-[var(--brand)]" aria-hidden="true" />
        <h4 className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--ink-primary)]" title={title}>
          {title}
        </h4>
        <span className="ui-chip">单页 HTML 报告</span>
        {originId && (
          <span className="ui-chip" title={`来源 origin_id：${originId}`}>
            来源 {originId.slice(0, 8)}
          </span>
        )}
      </div>

      {summaryRows.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="text-[11px] text-[var(--ink-tertiary)]">证据分级</span>
          {summaryRows.map((row) => (
            <span key={row.tier} className="inline-flex items-center gap-1">
              <EvidenceTag tier={row.tier} />
              <span className="text-[11px] tabular-nums text-[var(--ink-secondary)]">{row.count}</span>
            </span>
          ))}
        </div>
      )}

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {opensSidePane ? (
          <Button variant="primary-soft" size="xs" onClick={() => onOpenReport?.(assetId as string)}>
            右侧预览
          </Button>
        ) : (
          <Button variant="soft" size="xs" aria-expanded={open} onClick={() => setOpen((value) => !value)}>
            {open ? "收起预览" : "预览"}
          </Button>
        )}
        <Button variant="soft" size="xs" icon={<Download className="h-3.5 w-3.5" />} disabled={!hasHtml && !loading} onClick={handleDownload}>
          下载
        </Button>
        {onSaveToSpace && (
          <Button
            variant="soft"
            size="xs"
            icon={<FolderPlus className="h-3.5 w-3.5" />}
            loading={saving}
            disabled={!hasHtml || saving || saved}
            onClick={() => void onSaveToSpace()}
          >
            {saved ? "已回存空间" : "回存空间"}
          </Button>
        )}
        {assetId && onOpenAsset && (
          <Button variant="ghost" size="xs" onClick={() => onOpenAsset(assetId)}>
            在空间中查看
          </Button>
        )}
      </div>

      {notice && (
        <p role="alert" className="mt-2 text-xs text-amber-800">
          {notice}
        </p>
      )}

      {!opensSidePane && open && (
        <div className="mt-2.5">
          {hasHtml ? (
            <iframe
              title={`报告预览：${title}`}
              sandbox={REPORT_IFRAME_SANDBOX}
              srcDoc={trimmed}
              referrerPolicy="no-referrer"
              className="h-[360px] w-full rounded-xl border border-[var(--line-soft)] bg-white"
            />
          ) : loading ? (
            <div className="flex h-24 items-center justify-center gap-2 rounded-xl border border-[var(--line-soft)] text-xs text-[var(--ink-tertiary)]">
              <span className="ui-skeleton h-2 w-24" aria-hidden="true" />
              正在读取报告…
            </div>
          ) : (
            <div className="flex flex-col items-center gap-2 rounded-xl border border-dashed border-[var(--line-soft)] px-3 py-5 text-xs text-[var(--ink-secondary)]">
              <span>报告正文尚未加载。</span>
              {onLoad && (
                <Button variant="outline" size="xs" loading={loading} onClick={() => void onLoad()}>
                  加载预览
                </Button>
              )}
            </div>
          )}
        </div>
      )}

      <p className="mt-2 text-[11px] leading-4 text-[var(--ink-tertiary)]">
        报告在安全预览中打开：只允许下载，不执行脚本，也不会访问当前页面。
      </p>
    </section>
  );
}
