import type { EvidenceTier } from "@/components/run-progress/runProgressLogic";

export type PreviewFileKind = "html" | "markdown" | "text" | "image" | "video" | "pdf" | "binary";
export type PreviewViewMode = "preview" | "source";

export interface VisualQaSummary {
  passed: boolean;
  attempts?: number;
  auto_repaired?: boolean;
  summary?: string;
}

export interface PreviewTab {
  id: string;
  title: string;
  kind: PreviewFileKind;
  sourceType: "report" | "asset";
  assetId?: string;
  originId?: string | null;
  mimeType?: string;
  content?: string | null;
  blobUrl?: string | null;
  loading?: boolean;
  error?: string | null;
  evidenceSummary?: Partial<Record<EvidenceTier, number>> | null;
  visualQa?: VisualQaSummary | null;
  saving?: boolean;
  saved?: boolean;
}

const TEXT_EXTENSIONS = new Set([
  "txt",
  "log",
  "json",
  "csv",
  "tsv",
  "xml",
  "yaml",
  "yml",
  "toml",
  "ini",
  "env",
  "sql",
  "py",
  "ts",
  "tsx",
  "js",
  "jsx",
  "mjs",
  "cjs",
  "css",
  "sh",
  "ps1",
  "bat",
]);

const IMAGE_EXTENSIONS = new Set(["png", "jpg", "jpeg", "webp", "gif", "bmp", "svg", "avif"]);
const VIDEO_EXTENSIONS = new Set(["mp4", "webm", "mov", "m4v", "ogv"]);

export function fileExtension(title: string): string {
  const clean = (title || "").split(/[?#]/)[0].trim();
  const idx = clean.lastIndexOf(".");
  if (idx <= 0 || idx === clean.length - 1) return "";
  return clean.slice(idx + 1).toLowerCase();
}

export function detectPreviewKind(title: string, mimeType?: string | null): PreviewFileKind {
  const mime = (mimeType || "").split(";")[0].trim().toLowerCase();
  const ext = fileExtension(title);

  if (mime === "text/html" || mime === "application/xhtml+xml" || ext === "html" || ext === "htm") return "html";
  if (mime === "text/markdown" || mime === "text/x-markdown" || ext === "md" || ext === "markdown") return "markdown";
  if (mime === "application/pdf" || ext === "pdf") return "pdf";
  if (mime.startsWith("video/") || VIDEO_EXTENSIONS.has(ext)) return "video";
  if (mime.startsWith("image/") || IMAGE_EXTENSIONS.has(ext)) return "image";
  if (
    mime.startsWith("text/") ||
    mime === "application/json" ||
    mime === "application/xml" ||
    mime === "application/javascript" ||
    mime === "application/x-yaml" ||
    TEXT_EXTENSIONS.has(ext)
  ) {
    return "text";
  }
  return "binary";
}

export function previewKindLabel(kind: PreviewFileKind, sourceType?: "report" | "asset"): string {
  if (kind === "html") return sourceType === "report" ? "单页 HTML 报告" : "HTML 文档";
  if (kind === "markdown") return "Markdown";
  if (kind === "text") return "文本 / 代码";
  if (kind === "image") return "图片";
  if (kind === "video") return "视频";
  if (kind === "pdf") return "PDF 文档";
  return "文件";
}

export function officeDeliverableLabel(title: string, mimeType?: string | null): string | null {
  const ext = fileExtension(title);
  const mime = (mimeType || "").split(";")[0].trim().toLowerCase();
  if (ext === "docx" || mime.includes("wordprocessingml")) return "可编辑 Word 文档 (.docx)";
  if (ext === "xlsx" || mime.includes("spreadsheetml")) return "可编辑 Excel 表格 (.xlsx)";
  if (ext === "pptx" || mime.includes("presentationml")) return "可编辑 PPT 演示稿 (.pptx)";
  if (ext === "xmind" || mime.includes("xmind")) return "可编辑 XMind 思维导图 (.xmind)";
  return null;
}

export function isTextPreviewKind(kind: PreviewFileKind): boolean {
  return kind === "html" || kind === "markdown" || kind === "text";
}

export function isJsonLike(title: string, mimeType?: string | null, content?: string | null): boolean {
  const mime = (mimeType || "").split(";")[0].trim().toLowerCase();
  const ext = fileExtension(title);
  if (mime === "application/json" || ext === "json") return true;
  const trimmed = (content || "").trim();
  if (!trimmed || (trimmed[0] !== "{" && trimmed[0] !== "[")) return false;
  try {
    JSON.parse(trimmed);
    return true;
  } catch {
    return false;
  }
}

export function formatPreviewText(content: string, title: string, mimeType?: string | null): string {
  if (!isJsonLike(title, mimeType, content)) return content;
  try {
    return JSON.stringify(JSON.parse(content), null, 2);
  } catch {
    return content;
  }
}

export function supportsSourceToggle(tab: Pick<PreviewTab, "kind" | "title" | "mimeType" | "content">): boolean {
  if (tab.kind === "html" || tab.kind === "markdown") return true;
  if (tab.kind === "text") return isJsonLike(tab.title, tab.mimeType, tab.content);
  return false;
}

/** 仅允许安全相对路径与 http/https/mailto 链接，阻断 javascript:/data:/vbscript:。 */
export function safePreviewHref(raw: string): string | null {
  const value = (raw || "").trim();
  if (!value) return null;
  if (value.startsWith("#") || value.startsWith("/") || value.startsWith("./") || value.startsWith("../")) {
    return value.startsWith("//") ? null : value;
  }
  try {
    const parsed = new URL(value);
    const proto = parsed.protocol.toLowerCase();
    if (proto === "http:" || proto === "https:" || proto === "mailto:") return parsed.toString();
    return null;
  } catch {
    return null;
  }
}

export function openPreviewTab(tabs: readonly PreviewTab[], nextTab: PreviewTab): PreviewTab[] {
  const idx = tabs.findIndex((item) => item.id === nextTab.id);
  if (idx === -1) return [...tabs, nextTab];
  const copy = tabs.slice();
  copy[idx] = { ...copy[idx], ...nextTab };
  return copy;
}

export function updatePreviewTab(
  tabs: readonly PreviewTab[],
  tabId: string,
  patch: Partial<PreviewTab>,
): PreviewTab[] {
  return tabs.map((item) => (item.id === tabId ? { ...item, ...patch } : item));
}

export function closePreviewTab(
  tabs: readonly PreviewTab[],
  activeId: string | null,
  targetId: string,
): { tabs: PreviewTab[]; activeId: string | null } {
  const idx = tabs.findIndex((item) => item.id === targetId);
  if (idx === -1) return { tabs: tabs.slice(), activeId };
  const nextTabs = tabs.filter((item) => item.id !== targetId);
  if (activeId !== targetId) return { tabs: nextTabs, activeId };
  if (nextTabs.length === 0) return { tabs: [], activeId: null };
  const fallbackIdx = Math.min(idx, nextTabs.length - 1);
  return { tabs: nextTabs, activeId: nextTabs[fallbackIdx].id };
}

export function safeDownloadFileName(title: string, kind: PreviewFileKind): string {
  const base = (title || "file").replace(/[\\/:*?"<>|\r\n]+/g, " ").trim().slice(0, 80) || "file";
  if (fileExtension(base)) return base;
  if (kind === "html") return `${base}.html`;
  if (kind === "markdown") return `${base}.md`;
  if (kind === "text") return `${base}.txt`;
  if (kind === "pdf") return `${base}.pdf`;
  return base;
}

export function triggerBlobDownload(filename: string, blob: Blob): boolean {
  if (typeof document === "undefined" || typeof URL === "undefined") return false;
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  if (typeof window !== "undefined") window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}

export function defaultMimeForKind(kind: PreviewFileKind): string {
  if (kind === "html") return "text/html;charset=utf-8";
  if (kind === "markdown") return "text/markdown;charset=utf-8";
  if (kind === "pdf") return "application/pdf";
  return "text/plain;charset=utf-8";
}
