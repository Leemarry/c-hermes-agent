"use client";
import React from "react";
import { GitBranch } from "lucide-react";
import { Badge, Button, CloseButton, Modal, Skeleton, Spinner } from "@/components/ui";
import { statusLabel } from "@/lib/displayLabels";
import type { LineageInfo } from "@/lib/types";

const DERIVATION_LABEL: Record<string, string> = {
  original: "原始上传",
  promoted_to_public: "投递到公共空间",
  shared_copy: "共享副本",
  moved: "移动",
  copied: "副本",
  cloned: "克隆",
  fork: "空间派生 (Fork)",
  offboarding_handover: "离职交接",
};
const RELAY_STATUS_TEXT: Record<string, string> = {
  sent: "待处理",
  adopted: "已采纳",
  changes_requested: "已提修改意见",
  forwarded: "已转发",
  retracted: "已撤回",
};

export function LineageModal({ loading, lineageData, busy, onRollback, onClose }: {
  loading: boolean;
  lineageData: LineageInfo | null;
  busy: string | null;
  onRollback: (assetId: string, version: number) => void;
  onClose: () => void;
}) {
  const rowBadge = (t: string) => (
    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-900 text-sm font-bold text-white">{t}</span>
  );
  return (
    <Modal label="最源头血缘溯源" onClose={onClose} className="max-h-[90vh] max-w-3xl overflow-auto rounded-2xl bg-white p-6">
      <div className="flex items-center justify-between border-b border-black/[0.06] pb-3">
        <div className="flex items-center gap-2"><GitBranch className="h-5 w-5 text-[#0071e3]" strokeWidth={1.75} /><h4 className="text-lg font-bold text-slate-900">最源头血缘溯源 & Git 版本日志</h4></div>
        <CloseButton onClick={onClose} disabled={loading} label="关闭溯源" />
      </div>
      {loading || !lineageData ? (
        <div className="space-y-3 py-6">
          <div className="flex items-center justify-center gap-2 text-sm text-slate-500"><Spinner /> 正在追溯最源头血缘与版本日志…</div>
          <Skeleton className="h-24 w-full rounded-xl" /><Skeleton className="h-12 w-full" /><Skeleton className="h-12 w-full" /><Skeleton className="h-20 w-full rounded-lg" />
        </div>
      ) : (
        <div className="ui-fade-in">
          <div className="mt-4 rounded-xl bg-[#0071e3]/[0.06] p-4">
            <div className="text-xs font-semibold text-[#0062c4]">不可篡改最源头记录（OriginRecord）</div>
            <div className="mt-2 grid grid-cols-2 gap-2 text-xs text-slate-700">
              <div>原始文件：{lineageData.origin_filename}</div><div>最源头上传人：{lineageData.origin_uploader_name}</div>
              <div>最初空间：{lineageData.origin_drawer_name}</div><div>接入通道：{lineageData.origin_channel}</div>
              <div className="col-span-2 font-mono text-[11px] text-slate-500">SHA-256: {lineageData.origin_sha256}</div>
            </div>
          </div>
          <h5 className="mt-5 text-sm font-semibold text-slate-800">跨空间流转血缘链</h5>
          <div className="mt-2 space-y-2">
            {lineageData.ancestry_chain.map((step, i) => (
              <div key={step.asset_id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                {rowBadge(String(i + 1))}
                <div className="min-w-0 flex-1">
                  <div className="font-semibold text-slate-900">{step.drawer_name} / {step.title}</div>
                  <div className="text-slate-500">操作人：{step.actor_name} · 类型：{DERIVATION_LABEL[step.derivation_type] || "文件"} · 当前 v{step.version_num}</div>
                </div>
              </div>
            ))}
          </div>
          {(lineageData.downstream_nodes?.length || 0) > 0 && (
            <>
              <h5 className="mt-5 text-sm font-semibold text-slate-800">向下流转与接力状态（同源下游分支）</h5>
              <div className="mt-2 space-y-2">
                {(lineageData.downstream_nodes || []).map((n) => (
                  <div key={n.asset_id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold text-slate-900">{n.drawer_name} / {n.title} {!n.can_view && <Badge tone="amber">受隐私保护</Badge>}</div>
                      <div className="text-slate-500">操作人：{n.actor_name} · 类型：{DERIVATION_LABEL[n.derivation_type] || "文件"} · v{n.version_num}{n.publish_status ? ` · ${statusLabel(n.publish_status)}` : ""}</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
          {(lineageData.relays?.length || 0) > 0 && (
            <>
              <h5 className="mt-5 text-sm font-semibold text-slate-800">接力推荐记录</h5>
              <div className="mt-2 space-y-2">
                {(lineageData.relays || []).map((r) => (
                  <div key={r.id} className="ui-row flex items-center gap-3 p-2.5 text-xs">
                    {rowBadge("#")}
                    <div className="min-w-0 flex-1">
                      <div className="font-semibold text-slate-900">#{r.short_code} · {r.source_asset_title} <Badge tone={r.status === "adopted" || r.status === "forwarded" ? "green" : r.status === "retracted" ? "gray" : "amber"}>{RELAY_STATUS_TEXT[r.status] || r.status}</Badge></div>
                      <div className="text-slate-500">{r.sender_name} → {r.recipient_name} · 风险 {r.risk_level} · {new Date(r.created_at).toLocaleString()}</div>
                    </div>
                  </div>
                ))}
              </div>
            </>
          )}
          <h5 className="mt-5 text-sm font-semibold text-slate-800">版本与改动记录</h5>
          <div className="mt-2 space-y-2">
            {lineageData.versions.map((v, idx) => (
              <div key={v.id} className="ui-row p-3 text-xs">
                <div className="flex justify-between font-semibold text-slate-900">
                  <span>v{v.version_num} — {v.commit_message}</span>
                  <span className="font-normal text-slate-500">{v.editor_name} · {new Date(v.created_at).toLocaleString()}</span>
                </div>
                <div className="mt-1 flex items-center justify-between gap-2">
                  <p className="text-slate-600">{v.via_agent_id ? "助手代改 · " : ""}{v.diff_summary}</p>
                  {idx === 0 ? <span className="text-slate-500">当前版本</span> : lineageData.can_rollback && (
                    <Button size="xs" variant="outline" disabled={!!busy} loading={busy === `restore-${v.version_num}`} onClick={() => onRollback(lineageData.asset_id, v.version_num)}>恢复为新版本</Button>
                  )}
                </div>
                {v.diff_patch && <pre className="mt-2 max-h-40 oa rd s9 p-2.5 t1 ce3">{v.diff_patch}</pre>}
              </div>
            ))}
          </div>
        </div>
      )}
    </Modal>
  );
}
