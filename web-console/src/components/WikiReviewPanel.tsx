"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Check, GitBranch, History, RotateCcw } from "lucide-react";
import { Badge, Button, Card, cn } from "@/components/ui";
import type { WikiPageDetail } from "@/lib/types";

const revisionStatus = {
  committed: ["已合入", "green"],
  candidate_pending: ["待审候选", "amber"],
  rejected: ["已驳回", "red"],
} satisfies Record<string, [label: string, tone: string]>;

export function wikiDiffLines(patch: string) {
  let oldLine: number | null = null;
  let newLine: number | null = null;
  return patch.split("\n").filter((line, index, lines) => line !== "" || index !== lines.length - 1).map((text) => {
    const range = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(text);
    if (range) {
      oldLine = Number(range[1]);
      newLine = Number(range[2]);
    }
    const marker = text[0];
    if (!range && oldLine !== null && newLine !== null && (marker === " " || marker === "+" || marker === "-")) {
      return {
        text: text.slice(1),
        kind: marker === "+" ? "added" : marker === "-" ? "removed" : "context",
        oldLine: marker !== "+" ? oldLine++ : null,
        newLine: marker !== "-" ? newLine++ : null,
      };
    }
    return { text, kind: "meta", oldLine: null, newLine: null };
  });
}

export function WikiReviewPanel({ page, busy, editor, onDecide, onRollback }: {
  page: WikiPageDetail;
  busy: string | null;
  editor?: ReactNode;
  onDecide: (id: string, decision: "approve" | "reject") => void;
  onRollback: (id: string) => void;
}) {
  const [revisionId, setRevisionId] = useState<string | null>(null);
  const [showRevision, setShowRevision] = useState(false);
  const [lineJump, setLineJump] = useState<{ revisionId: string; line: number } | null>(null);
  const activeLine = useRef<HTMLLIElement>(null);
  const visibleRevisions = page.revisions.filter((revision) => revision.status === "committed"
    || (page.can_review && (revision.status === "candidate_pending" || revision.status === "rejected")));
  const current = visibleRevisions.find((revision) => revision.id === page.current_revision_id);
  const selected = visibleRevisions.find((revision) => revision.id === revisionId)
    ?? visibleRevisions.find((revision) => revision.status === "candidate_pending")
    ?? current ?? visibleRevisions[0];
  const preview = showRevision ? selected : undefined;
  const lineNumber = lineJump && preview?.id === lineJump.revisionId ? lineJump.line : null;
  const markdown = preview?.content_md ?? page.content_md;
  const compareLines = selected?.diff_patch ? wikiDiffLines(selected.diff_patch) : [];
  const mayReview = !editor && !!selected && page.can_review && selected.status === "candidate_pending";
  const mayRollback = !editor && !!selected && page.can_rollback && selected.status === "committed" && selected.id !== page.current_revision_id;
  const mutationPending = busy !== null;

  useEffect(() => {
    if (lineNumber !== null) {
      activeLine.current?.scrollIntoView({ block: "nearest" });
      activeLine.current?.focus({ preventScroll: true });
    }
  }, [lineJump, lineNumber, editor]);

  function jumpToRevisionLine(line: number) {
    if (!selected) return;
    setShowRevision(true);
    setLineJump({ revisionId: selected.id, line });
  }

  return (
    <div className="grid min-w-0 items-start gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(15rem,0.52fr)]">
      <Card className="min-w-0 space-y-4 p-4" aria-label="知识页正文与差异">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="font-semibold text-slate-900">
            {editor ? "编辑正文" : preview && preview.id !== page.current_revision_id ? `修订 v${preview.revision_num} 正文` : current ? `当前正文 · v${current.revision_num}` : "当前正文"}
            <span className="ml-2 text-xs font-normal text-slate-500">Markdown</span>
          </h4>
          {selected && !editor && selected.id !== page.current_revision_id && (
            <Button size="xs" variant="outline" onClick={() => { setShowRevision(!showRevision); setLineJump(null); }}>
              {showRevision ? "查看当前正文" : `查看 v${selected.revision_num} 正文`}
            </Button>
          )}
        </div>
        {editor || (markdown ? (
          <ol aria-label="带行号的 Markdown" className="max-h-[28rem] overflow-auto rounded-lg border border-slate-200 bg-slate-50 py-2 font-mono text-xs text-slate-800">
            {markdown.split(/\r?\n/).map((line, index) => (
              <li key={index} tabIndex={-1} ref={index + 1 === lineNumber ? activeLine : null}
                className={cn("grid min-w-0 grid-cols-[3rem_minmax(0,1fr)] gap-2 px-2 py-0.5 outline-blue-400", index + 1 === lineNumber && "bg-blue-100")}>
                <span className="select-none text-right text-slate-500">L{index + 1}</span>
                <code className="min-w-0 whitespace-pre-wrap break-words">{line || " "}</code>
              </li>
            ))}
          </ol>
        ) : <p className="rounded-lg bg-slate-50 p-4 text-sm text-slate-500">此知识页暂无正文。</p>)}
        <section aria-label="选中修订差异" className="space-y-2 rounded-lg border border-slate-200 bg-slate-50 p-3">
          <h4 className="flex items-center gap-2 text-sm font-semibold text-slate-800">
            <GitBranch className="h-4 w-4" aria-hidden="true" />
            {selected ? `修订 v${selected.revision_num} 的差异` : "修订差异"}
          </h4>
          {compareLines.length ? (
            <ul className="max-h-64 overflow-auto text-xs font-mono">
              {compareLines.map(({ text, kind, oldLine, newLine }, index) => kind === "meta" ? (
                <li key={index} className="break-words px-1 py-0.5 text-slate-500"><code>{text}</code></li>
              ) : (
                <li key={index} className={cn("grid min-w-0 grid-cols-[3rem_3rem_1ch_minmax(0,1fr)] items-start gap-1.5 px-1 py-0.5",
                  kind === "removed" && "bg-red-50 text-red-800", kind === "added" && "bg-emerald-50 text-emerald-800")}>
                  <span className="text-right text-slate-500" aria-label={oldLine === null ? undefined : `原稿第 ${oldLine} 行`}>{oldLine ?? ""}</span>
                  <span className="text-right">
                    {newLine !== null && !editor ? (
                      <button type="button" className="rounded px-1 text-blue-700 hover:bg-blue-100" aria-label={`跳到修订正文第 ${newLine} 行`} onClick={() => jumpToRevisionLine(newLine)}>{newLine}</button>
                    ) : newLine}
                  </span>
                  <span aria-label={kind === "added" ? "新增" : kind === "removed" ? "删除" : undefined}>{kind === "added" ? "+" : kind === "removed" ? "−" : ""}</span>
                  <code className="whitespace-pre-wrap break-words">{text}</code>
                </li>
              ))}
            </ul>
          ) : <p className="text-xs text-slate-500">{selected ? "此修订没有正文差异。" : "此知识页暂无可查看的修订。"}</p>}
        </section>
      </Card>
      <Card className="min-w-0 space-y-3 border-indigo-100 p-4" aria-label="修订审校">
        <h4 className="flex items-center gap-2 text-sm font-semibold text-indigo-800"><History className="h-4 w-4" aria-hidden="true" />修订审校</h4>
        {!visibleRevisions.length ? <p className="text-xs text-slate-500">暂无可查看的修订。</p> : (
          <ul className="max-h-80 space-y-2 overflow-auto">
            {visibleRevisions.map((revision) => {
              const [label, tone] = revisionStatus[revision.status as keyof typeof revisionStatus];
              return (
                <li key={revision.id}>
                  <button type="button" aria-pressed={revision.id === selected?.id}
                    className={cn("w-full space-y-1 rounded-lg border p-2.5 text-left text-xs", revision.id === selected?.id ? "border-indigo-300 bg-indigo-50" : "border-slate-200 hover:bg-slate-50")}
                    onClick={() => { setRevisionId(revision.id); setShowRevision(false); setLineJump(null); }}>
                    <span className="flex flex-wrap items-center gap-1.5">
                      <span className="font-semibold text-slate-900">v{revision.revision_num}</span>
                      <Badge tone={tone}>{label}</Badge>
                      {revision.id === page.current_revision_id && <Badge tone="blue">当前正文</Badge>}
                    </span>
                    <span className="block break-words text-slate-800">{revision.change_summary}</span>
                    <span className="block text-slate-500">{revision.is_ai_generated ? "助手修订" : "人工修订"} · {new Date(revision.created_at).toLocaleString()}</span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
        {mayReview && (
          <div className="flex flex-wrap gap-2 border-t border-slate-200 pt-3">
            <Button size="xs" variant="success" loading={busy === `cand-${selected.id}-approve`} disabled={mutationPending}
              icon={<Check className="h-3.5 w-3.5" aria-hidden="true" />} onClick={() => onDecide(selected.id, "approve")}>
              同意合入 v{selected.revision_num}
            </Button>
            <Button size="xs" variant="danger-outline" loading={busy === `cand-${selected.id}-reject`} disabled={mutationPending}
              onClick={() => onDecide(selected.id, "reject")}>驳回候选</Button>
          </div>
        )}
        {mayRollback && (
          <div className="space-y-2 border-t border-slate-200 pt-3">
            <Button size="xs" variant="outline" loading={busy === `rollback-${selected.id}`} disabled={mutationPending}
              icon={<RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />} onClick={() => onRollback(selected.id)}>
              回滚至 v{selected.revision_num}
            </Button>
            <p className="text-xs text-slate-500">回滚会创建新修订，保留已有历史。</p>
          </div>
        )}
      </Card>
    </div>
  );
}
