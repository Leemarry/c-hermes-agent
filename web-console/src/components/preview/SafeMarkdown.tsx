"use client";
import React from "react";
import { safePreviewHref } from "./previewLogic";

/**
 * 零依赖安全 Markdown 渲染器（纯 React 节点，禁 dangerouslySetInnerHTML，原始 HTML 按纯文本转义）。
 * 覆盖标题、段落、行内粗体/斜体/删除线/代码/安全链接、代码块、引用块、列表、分割线与基础表格。
 */
export function SafeMarkdown({ content }: { content: string }) {
  const blocks = parseBlocks(content || "");
  return (
    <article className="mx-auto max-w-[76ch] space-y-4 text-[14px] leading-7 text-[var(--ink-primary)]" aria-label="Markdown 渲染预览">
      {blocks.map((block, index) => renderBlock(block, index))}
    </article>
  );
}

type Block =
  | { type: "heading"; level: number; text: string }
  | { type: "code"; lang: string; code: string }
  | { type: "quote"; lines: string[] }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "hr" }
  | { type: "table"; headers: string[]; rows: string[][] }
  | { type: "paragraph"; text: string };

const TABLE_SEP_RE = /^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/;

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function parseBlocks(raw: string): Block[] {
  const lines = raw.replace(/\r\n?/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i += 1;
      continue;
    }

    const fence = line.match(/^```([\w-]*)\s*$/);
    if (fence) {
      const lang = fence[1] || "";
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      blocks.push({ type: "code", lang, code: codeLines.join("\n") });
      continue;
    }

    const heading = line.match(/^(#{1,6})\s+(.+?)\s*#*$/);
    if (heading) {
      blocks.push({ type: "heading", level: heading[1].length, text: heading[2] });
      i += 1;
      continue;
    }

    if (/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(line)) {
      blocks.push({ type: "hr" });
      i += 1;
      continue;
    }

    if (line.includes("|") && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      const headers = splitTableRow(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      blocks.push({ type: "table", headers, rows });
      continue;
    }

    if (/^\s*>\s?/.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      blocks.push({ type: "quote", lines: quoteLines });
      continue;
    }

    if (/^\s*[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*+]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*+]\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ""));
        i += 1;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    const paraLines: string[] = [line];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^```/.test(lines[i]) &&
      !/^#{1,6}\s+/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^\s*[-*+]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !/^\s*(?:---+|\*\*\*+|___+)\s*$/.test(lines[i]) &&
      !(lines[i].includes("|") && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1]))
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }
    blocks.push({ type: "paragraph", text: paraLines.join("\n") });
  }

  return blocks;
}

function renderBlock(block: Block, key: number): React.ReactNode {
  switch (block.type) {
    case "heading": {
      if (block.level === 1) {
        return (
          <h1 key={key} className="border-b border-[var(--line-soft)] pb-2 text-[22px] font-semibold tracking-tight text-[var(--ink-primary)]">
            {renderInline(block.text)}
          </h1>
        );
      }
      if (block.level === 2) {
        return (
          <h2 key={key} className="pt-2 text-[18px] font-semibold tracking-tight text-[var(--ink-primary)]">
            {renderInline(block.text)}
          </h2>
        );
      }
      if (block.level === 3) {
        return (
          <h3 key={key} className="pt-1 text-[15px] font-semibold text-[var(--ink-primary)]">
            {renderInline(block.text)}
          </h3>
        );
      }
      return (
        <h4 key={key} className="text-[14px] font-semibold text-[var(--ink-secondary)]">
          {renderInline(block.text)}
        </h4>
      );
    }
    case "code":
      return (
        <div key={key} className="overflow-hidden rounded-xl border border-[var(--line-soft)] bg-[#fafafa]">
          {block.lang && (
            <div className="border-b border-[var(--line-soft)] px-3 py-1 text-[11px] font-medium text-[var(--ink-tertiary)]">
              {block.lang}
            </div>
          )}
          <pre className="overflow-x-auto p-3 font-mono text-[12.5px] leading-6 text-[var(--ink-primary)]">
            <code>{block.code}</code>
          </pre>
        </div>
      );
    case "quote":
      return (
        <blockquote key={key} className="space-y-1 border-l-2 border-[var(--brand)]/40 bg-[var(--fill-subtle)]/60 py-2 pl-3.5 pr-3 text-[13.5px] text-[var(--ink-secondary)]">
          {block.lines.map((line, i) => (
            <p key={i}>{renderInline(line)}</p>
          ))}
        </blockquote>
      );
    case "ul":
      return (
        <ul key={key} className="list-disc space-y-1 pl-5 text-[var(--ink-primary)]">
          {block.items.map((item, i) => (
            <li key={i}>{renderInline(item)}</li>
          ))}
        </ul>
      );
    case "ol":
      return (
        <ol key={key} className="list-decimal space-y-1 pl-5 text-[var(--ink-primary)]">
          {block.items.map((item, i) => (
            <li key={i}>{renderInline(item)}</li>
          ))}
        </ol>
      );
    case "hr":
      return <hr key={key} className="border-0 border-t border-[var(--line-soft)]" />;
    case "table":
      return (
        <div key={key} className="overflow-x-auto rounded-xl border border-[var(--line-soft)]">
          <table className="ui-table">
            <thead>
              <tr className="bg-[var(--fill-subtle)]">
                {block.headers.map((header, i) => (
                  <th key={i}>{renderInline(header)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, ri) => (
                <tr key={ri}>
                  {block.headers.map((_, ci) => (
                    <td key={ci}>{renderInline(row[ci] ?? "")}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "paragraph":
      return (
        <p key={key} className="whitespace-pre-wrap break-words">
          {renderInline(block.text)}
        </p>
      );
  }
}

const INLINE_TOKEN_RE = /(`[^`]+`|\*\*[^*]+\*\*|~~[^~]+~~|\*[^*\n]+\*|\[[^\]]+\]\([^)]+\))/g;

function renderInline(text: string): React.ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE);
  return parts.map((part, idx) => {
    if (!part) return null;
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={idx} className="rounded bg-[var(--fill-subtle)] px-1.5 py-0.5 font-mono text-[12.5px] text-[var(--ink-primary)]">
          {part.slice(1, -1)}
        </code>
      );
    }
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={idx} className="font-semibold text-[var(--ink-primary)]">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("~~") && part.endsWith("~~") && part.length > 4) {
      return (
        <del key={idx} className="text-[var(--ink-tertiary)]">
          {part.slice(2, -2)}
        </del>
      );
    }
    if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      return <em key={idx}>{part.slice(1, -1)}</em>;
    }
    const linkMatch = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
    if (linkMatch) {
      const safe = safePreviewHref(linkMatch[2]);
      if (safe) {
        return (
          <a
            key={idx}
            href={safe}
            target={safe.startsWith("#") ? undefined : "_blank"}
            rel={safe.startsWith("#") ? undefined : "noopener noreferrer"}
            className="text-[var(--brand)] underline decoration-[var(--brand)]/40 underline-offset-2 hover:decoration-[var(--brand)]"
          >
            {linkMatch[1]}
          </a>
        );
      }
      return <span key={idx}>{linkMatch[1]}</span>;
    }
    return <React.Fragment key={idx}>{part}</React.Fragment>;
  });
}
