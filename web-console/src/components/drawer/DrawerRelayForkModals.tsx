"use client";
import React from "react";
import { GitBranch, Send } from "lucide-react";
import { Button, Field, Input, Modal, Select, Textarea } from "@/components/ui";
import type { Asset, Drawer, User } from "@/lib/types";
import { ModalHead } from "./DrawerSecondaryModals";

const RELAY_MODE_LABEL: Record<string, string> = {
  temp_share: "限时共享（查看/下载受控）",
  dept_handoff: "部门交接（可下载留存）",
  public_promote: "推荐入公共库",
};

export function RelayAssetModal({
  relayTarget, drawer, busy, relayUserIds, relayCandidates, relayMode, relayExpires,
  relayNoteText, relayRiskConfirm,
  onToggleUser, onChangeMode, onChangeExpires, onChangeNote, onChangeRiskConfirm, onSubmit, onClose,
}: {
  relayTarget: Asset;
  drawer: Drawer;
  busy: string | null;
  relayUserIds: string[];
  relayCandidates: User[];
  relayMode: "temp_share" | "dept_handoff" | "public_promote";
  relayExpires: string;
  relayNoteText: string;
  relayRiskConfirm: boolean;
  onToggleUser: (userId: string, checked: boolean) => void;
  onChangeMode: (m: "temp_share" | "dept_handoff" | "public_promote") => void;
  onChangeExpires: (v: string) => void;
  onChangeNote: (v: string) => void;
  onChangeRiskConfirm: (v: boolean) => void;
  onSubmit: () => void;
  onClose: () => void;
}) {
  return (
    <Modal label="接力推荐" onClose={() => { if (busy !== "relay") onClose(); }} className="max-h-[90vh] max-w-lg overflow-y-auto rounded-2xl bg-white p-6">
      <ModalHead title={<span className="text-base">接力推荐《{relayTarget.title}》</span>} label="关闭接力推荐" disabled={busy === "relay"} onClose={onClose} />
      <p className="mt-1 text-xs text-slate-500">发送后生成唯一短码与限时分享，接收人可采纳、反馈修改意见或一键转发到本部门空间；转发始终保留最源头 Origin 血缘。</p>
      {drawer.drawer_type === "personal" && (
        <div className="mt-2 rounded-xl border border-red-200 bg-red-50 p-2.5 text-xs text-red-800">
          <b>高风险提醒：</b>当前是个人私有空间。推荐给他人会创建限时访问分享，请确认文件不含敏感信息；撤回后分享立即失效。
          <label className="mt-1.5 flex items-center gap-1.5 font-semibold"><input type="checkbox" checked={relayRiskConfirm} onChange={(e) => onChangeRiskConfirm(e.target.checked)} /> 我已确认风险并授权本次接力</label>
        </div>
      )}
      <div className="mt-3 space-y-3">
        <Field label={`选择接收人（${relayUserIds.length} 人已选）`}>
          <div className="max-h-36 space-y-1 overflow-y-auto rounded-xl border border-black/[0.08] p-2">
            {!relayCandidates.length ? <p className="text-xs text-slate-500">暂无可选同事</p> : relayCandidates.map((u) => (
              <label key={u.id} className="ui-row flex cursor-pointer items-center gap-2 px-1 py-0.5 text-xs text-slate-700">
                <input type="checkbox" checked={relayUserIds.includes(u.id)} onChange={(e) => onToggleUser(u.id, e.target.checked)} />
                <span className="truncate">{u.display_name} (@{u.username})</span>
              </label>
            ))}
          </div>
        </Field>
        <div className="grid gap-2 sm:grid-cols-2">
          <Field label="接力方式">
            <Select className="ui-input-sm" value={relayMode} disabled={busy === "relay"} onChange={(e) => onChangeMode(e.target.value as typeof relayMode)}>
              {Object.entries(RELAY_MODE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </Select>
          </Field>
          <Field label="限时有效天数（1–90）"><Input className="ui-input-sm" type="number" min={1} max={90} value={relayExpires} onChange={(e) => onChangeExpires(e.target.value)} disabled={busy === "relay"} /></Field>
        </div>
        <Field label="推荐语（可选，最多 500 字）"><Textarea className="ui-input-sm min-h-[64px] w-full" maxLength={500} value={relayNoteText} onChange={(e) => onChangeNote(e.target.value)} placeholder="说明为什么推荐给对方，例如：请查收最新报价，重点看付款条款。" disabled={busy === "relay"} /></Field>
        <Button className="w-full" size="md" loading={busy === "relay"} icon={<Send className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />} disabled={!relayUserIds.length || (drawer.drawer_type === "personal" && !relayRiskConfirm)} onClick={onSubmit}>确认发出接力推荐</Button>
      </div>
    </Modal>
  );
}

export function ForkDrawerModal({
  drawer, busy, forkName, forkDesc, forkQuotaMb, forkPrivacy, forkIncludeAssets, forkIncludeWiki,
  onChangeName, onChangeDesc, onChangeQuotaMb, onChangePrivacy, onChangeIncludeAssets, onChangeIncludeWiki,
  onSubmit, onClose,
}: {
  drawer: Drawer;
  busy: string | null;
  forkName: string;
  forkDesc: string;
  forkQuotaMb: string;
  forkPrivacy: Drawer["ai_privacy_mode"];
  forkIncludeAssets: boolean;
  forkIncludeWiki: boolean;
  onChangeName: (v: string) => void;
  onChangeDesc: (v: string) => void;
  onChangeQuotaMb: (v: string) => void;
  onChangePrivacy: (v: Drawer["ai_privacy_mode"]) => void;
  onChangeIncludeAssets: (v: boolean) => void;
  onChangeIncludeWiki: (v: boolean) => void;
  onSubmit: (e: React.FormEvent) => void;
  onClose: () => void;
}) {
  return (
    <Modal label="派生空间 (Fork)" onClose={() => { if (busy !== "fork-drawer") onClose(); }} className="max-w-md rounded-2xl bg-white p-6">
      <ModalHead title={<span className="text-base">派生空间 (Fork)：{drawer.name}</span>} label="关闭派生空间" disabled={busy === "fork-drawer"} onClose={onClose} />
      <p className="mt-1 text-xs leading-relaxed text-slate-500">基于当前空间派生独立协同空间，从您的个人主配额池划拨独立容量；已发布资料的复制自动保留不可变 <code>origin_id</code> 血缘，支持独立成员权限与隐私模式。</p>
      <form onSubmit={onSubmit} className="mt-3 space-y-3">
        <Field label="新空间名称"><Input value={forkName} onChange={(e) => onChangeName(e.target.value)} required disabled={busy === "fork-drawer"} /></Field>
        <Field label="空间说明"><Input value={forkDesc} onChange={(e) => onChangeDesc(e.target.value)} disabled={busy === "fork-drawer"} /></Field>
        <div className="grid grid-cols-2 gap-2">
          <Field label="划拨配额 (MB)"><Input type="number" min={10} value={forkQuotaMb} onChange={(e) => onChangeQuotaMb(e.target.value)} disabled={busy === "fork-drawer"} /></Field>
          <Field label="AI 隐私模式">
            <Select value={forkPrivacy} onChange={(e) => onChangePrivacy(e.target.value as Drawer["ai_privacy_mode"])} disabled={busy === "fork-drawer"}>
              <option value="cloud_allowed">允许云端模型</option>
              <option value="local_only">仅本地模型</option>
              <option value="disabled">停用 AI</option>
            </Select>
          </Field>
        </div>
        <div className="flex flex-wrap gap-4 text-xs text-slate-700">
          <label className="flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={forkIncludeAssets} onChange={(e) => onChangeIncludeAssets(e.target.checked)} disabled={busy === "fork-drawer"} /> 派生已发布文件（保留 Origin）</label>
          <label className="flex cursor-pointer items-center gap-1.5"><input type="checkbox" checked={forkIncludeWiki} onChange={(e) => onChangeIncludeWiki(e.target.checked)} disabled={busy === "fork-drawer"} /> 派生知识页</label>
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <Button type="button" variant="outline" disabled={busy === "fork-drawer"} onClick={onClose}>取消</Button>
          <Button type="submit" variant="primary" loading={busy === "fork-drawer"} icon={<GitBranch className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />}>确认派生空间</Button>
        </div>
      </form>
    </Modal>
  );
}
