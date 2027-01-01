"use client";
import React, { useState } from "react";
import { Badge, Button, CloseButton, Field, InfoTip, Input, Modal, Select, cn } from "@/components/ui";
import type { AgentPersona, AgentScope, AgentTokenInfo, Drawer, StewardMount } from "@/lib/types";
import {
  GROUP_PLATFORM_OPTIONS, OVERFLOW_POLICY_OPTIONS, RUNTIME_OPTIONS, STEWARD_SCOPES, THROTTLE_WINDOW_OPTIONS,
  drawerTypeLabel, isPersonaDisabled, matchesOwner, parseSlotList, rolePresetLabel, runtimeLabel, scopeLabel, toggleId,
  type BindingDraft, type MountDraft,
} from "./stewardCenterLogic";
const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };
const AMBER_CLS = "flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200/70 bg-amber-50/50 px-3 py-2 text-xs text-amber-800";
type Opt = { value: string; label: string; disabled?: boolean };
function ModalHead({ title, desc, busy, onClose }: { title: string; desc: string; busy: boolean; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="flex min-w-0 items-center gap-1.5">
        <h3 className="ui-title whitespace-nowrap">{title}</h3>
        {desc && <InfoTip label={desc}>{desc}</InfoTip>}
      </div>
      <CloseButton onClick={onClose} disabled={busy} />
    </div>
  );
}
function ModalFooter({ busy, onClose, submitLabel }: { busy: boolean; onClose: () => void; submitLabel: string }) {
  return (
    <div className="flex justify-end gap-2">
      <Button variant="outline" disabled={busy} onClick={onClose}>取消</Button>
      <Button type="submit" variant="primary" loading={busy}>{submitLabel}</Button>
    </div>
  );
}
function SelectBox({ label, ariaLabel, value, onChange, options, disabled }: {
  label: string; ariaLabel: string; value: string; onChange: (value: string) => void; options: Opt[]; disabled?: boolean;
}) {
  return (
    <Field label={label}>
      <Select aria-label={ariaLabel} value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        {options.map((option) => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
      </Select>
    </Field>
  );
}
function CheckCard({ checked, onChange, disabled, children, trailing }: {
  checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; children: React.ReactNode; trailing?: React.ReactNode;
}) {
  return (
    <label className={cn("flex cursor-pointer items-center justify-between gap-2 rounded-xl border px-3 py-2 text-xs transition", checked ? "border-[#0071e3]/40 bg-[#0071e3]/[0.06] text-[#005bb9]" : "border-black/[0.08] text-slate-700 hover:bg-black/[0.03]")}>
      <span className="flex min-w-0 flex-1 items-center gap-2">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} disabled={disabled} />
        <span className="min-w-0">{children}</span>
      </span>
      {trailing && <span className="flex shrink-0 items-center gap-1">{trailing}</span>}
    </label>
  );
}
export function MountEditorModal({
  editingId, draft, personas, tokens, scopes, busy, onChange, onSubmit, onClose, onOpenAuthorization,
}: {
  editingId: string | null; draft: MountDraft; personas: AgentPersona[]; tokens: AgentTokenInfo[]; scopes: AgentScope[]; busy: boolean;
  onChange: (patch: Partial<MountDraft>) => void; onSubmit: (e: React.FormEvent) => void; onClose: () => void; onOpenAuthorization?: () => void;
}) {
  const [slotText, setSlotText] = useState(() => draft.allowed_extension_slots_json.join(", "));
  const tokenMissingFromUsable =
    Boolean(editingId) && Boolean(draft.service_agent_token_id) && !tokens.some((token) => token.id === draft.service_agent_token_id);
  const selectedPersona = personas.find((persona) => persona.id === draft.persona_id);
  const selectedPersonaDisabled = Boolean(selectedPersona && isPersonaDisabled(selectedPersona));
  const personaOptions: Opt[] = [
    { value: "", label: personas.length === 0 ? "暂无组织角色，请先登记" : "请选择组织角色" },
    ...personas.map((persona) => {
      const disabled = isPersonaDisabled(persona);
      return { value: persona.id, label: `${persona.name}（${rolePresetLabel(persona.role_preset)}）${disabled ? " · 已停用，不可绑定" : ""}`, disabled };
    }),
  ];
  const tokenOptions: Opt[] = [
    { value: "", label: tokens.length === 0 ? "暂无可用凭证" : "请选择本人有效的助手凭证" },
    ...(tokenMissingFromUsable ? [{ value: draft.service_agent_token_id, label: "当前凭证已停用或过期，无法更换" }] : []),
    ...tokens.map((token) => ({ value: token.id, label: `${token.name}（${token.agent_type}）` })),
  ];
  return (
    <Modal label={editingId ? "编辑助手" : "添加助手"} className="max-h-[90vh] max-w-2xl overflow-y-auto p-6" onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4">
        <ModalHead title={editingId ? "编辑助手" : "添加助手"} busy={busy} onClose={onClose} desc="当前仅管理公司共用挂载；新增默认停用、不授予任何权限，需在网页显式确认后才生效。" />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="挂载名称">
            <Input aria-label="挂载名称" value={draft.name} onChange={(e) => onChange({ name: e.target.value })} placeholder="例如：核心客户群管家" maxLength={120} disabled={busy} />
          </Field>
          <SelectBox label="连接服务" ariaLabel="连接服务" value={draft.runtime_type} onChange={(v) => onChange({ runtime_type: v as MountDraft["runtime_type"] })} options={RUNTIME_OPTIONS} disabled={busy} />
        </div>
        <p className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          挂载范围：<Badge tone="blue">公司共用挂载</Badge>
          <span className="text-slate-500">个人托管 / 自备挂载不在本页开放。</span>
        </p>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="绑定组织角色">
            <Select aria-label="绑定组织角色" value={draft.persona_id} onChange={(e) => onChange({ persona_id: e.target.value })} disabled={busy || personas.length === 0}>
              {personaOptions.map((option) => <option key={option.value} value={option.value} disabled={option.disabled}>{option.label}</option>)}
            </Select>
            {selectedPersonaDisabled && (
              <p className="mt-1 text-xs text-red-600" role="alert">当前绑定角色已停用，挂载将 Fail-Closed 且无法保存；请改选启用中的组织共享角色。</p>
            )}
          </Field>
          <SelectBox label="助手授权凭证" ariaLabel="助手授权凭证" value={draft.service_agent_token_id} onChange={(v) => onChange({ service_agent_token_id: v })} options={tokenOptions} disabled={busy || Boolean(editingId)} />
        </div>
        {editingId && <p className="text-xs text-slate-500">PUT 全量替换时不会更换专用 Token，仅提交可写字段。</p>}
        {!editingId && tokens.length === 0 && (
          <div className={AMBER_CLS}>
            <span>尚未创建可用凭证，请先在授权设置中创建凭证并选择允许助手执行的操作。</span>
            {onOpenAuthorization && <Button variant="outline" size="xs" onClick={onOpenAuthorization}>前往 Web 授权台</Button>}
          </div>
        )}
        <div>
          <span className="ui-label">允许使用的能力范围（默认全部不勾选）</span>
          <p className="mt-0.5 text-xs text-slate-500">挂载范围只能收窄，最终是否允许 AI 代操作仍取决于 Web 授权台显式勾选确认。</p>
          <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {STEWARD_SCOPES.map((scopeKey) => {
              const scopeInfo = scopes.find((scope) => scope.scope_key === scopeKey);
              return (
                <CheckCard key={scopeKey} checked={draft.allowed_scopes_json.includes(scopeKey)} disabled={busy}
                  onChange={(checked) => onChange({ allowed_scopes_json: checked ? [...draft.allowed_scopes_json, scopeKey] : draft.allowed_scopes_json.filter((item) => item !== scopeKey) })}
                  trailing={<>
                    <code className="rounded bg-black/[0.05] px-1.5 py-0.5 text-[11px] text-slate-600">{scopeKey}</code>
                    {scopeInfo && <Badge tone={RISK_TONE[scopeInfo.risk] || "gray"}>{RISK_LABEL[scopeInfo.risk] || scopeInfo.risk}</Badge>}
                  </>}>
                  {scopeLabel(scopes, scopeKey)}
                </CheckCard>
              );
            })}
          </div>
        </div>
        <Field label="额外能力（默认关闭）">
          <Input aria-label="额外能力" value={slotText} placeholder="填写已配置的能力名称，多个用逗号分隔" disabled={busy} onChange={(e) => { setSlotText(e.target.value); onChange({ allowed_extension_slots_json: parseSlotList(e.target.value) }); }} />
        </Field>
        <CheckCard checked={draft.status === "active"} onChange={(checked) => onChange({ status: checked ? "active" : "disabled" })} disabled={busy}> 保存后启用该挂载（新增默认停用） </CheckCard>
        <ModalFooter busy={busy} onClose={onClose} submitLabel={editingId ? "保存挂载修改" : "保存管家挂载"} />
      </form>
    </Modal>
  );
}
export function BindingEditorModal({
  editingId, draft, drawers, mounts, busy, onChange, onSubmit, onClose,
}: {
  editingId: string | null; draft: BindingDraft; drawers: Drawer[]; mounts: StewardMount[]; busy: boolean;
  onChange: (patch: Partial<BindingDraft>) => void; onSubmit: (e: React.FormEvent) => void; onClose: () => void;
}) {
  const orgMounts = mounts.filter((m) => m.mount_scope === "org_group" && matchesOwner(draft.owner_mode, m.runtime_type));
  const broadcasterOptions: Opt[] = [
    { value: "", label: "未设置" },
    ...orgMounts.map((mount) => ({ value: mount.id, label: `${mount.name}（${runtimeLabel(mount.runtime_type)}${mount.status === "disabled" ? " · 已停用" : ""}）` })),
  ];
  const throttleOptions: Opt[] = THROTTLE_WINDOW_OPTIONS.map((minutes) => ({ value: String(minutes), label: minutes === 0 ? "0 分钟（即时发送）" : `${minutes} 分钟` }));
  const quiet = draft.quiet_hours_json;
  return (
    <Modal label={editingId ? "编辑群绑定" : "新增群绑定"} className="max-h-[90vh] max-w-3xl overflow-y-auto p-6" onClose={onClose}>
      <form onSubmit={onSubmit} className="space-y-4">
        <ModalHead title={editingId ? "编辑群绑定" : "新增群绑定"} busy={busy} onClose={onClose} desc="只允许读取勾选的公共/部门/协同抽屉，绝不读取任何人的个人抽屉；新增默认停用、关闭实时播报与文件归档。" />
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <SelectBox label="平台" ariaLabel="平台" value={draft.platform} onChange={(v) => onChange({ platform: v as BindingDraft["platform"] })} options={GROUP_PLATFORM_OPTIONS} disabled={busy} />
          <Field label="群名称">
            <Input aria-label="群名称" value={draft.display_name} onChange={(e) => onChange({ display_name: e.target.value })} placeholder="例如：核心客户群" maxLength={120} disabled={busy} />
          </Field>
          <Field label="群 ID（飞书里形如 oc_xxx）">
            <Input aria-label="群外部 ID" value={draft.external_chat_id} onChange={(e) => onChange({ external_chat_id: e.target.value })} placeholder="从飞书机器人弹窗直接复制群 ID" maxLength={255} disabled={busy} />
          </Field>
        </div>
        <div>
          <span className="ui-label">允许群里查阅的抽屉（白名单，仅列出公共/部门/协同抽屉）</span>
          {drawers.length === 0 ? (
            <p className="mt-1 text-sm text-slate-500">暂无可绑定抽屉（个人私有、仅可发现及他人协同抽屉不会显示）。</p>
          ) : (
            <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {drawers.map((drawer) => (
                <CheckCard key={drawer.id} checked={draft.bound_drawer_ids_json.includes(drawer.id)} disabled={busy}
                  onChange={(checked) => onChange({ bound_drawer_ids_json: checked ? [...draft.bound_drawer_ids_json, drawer.id] : draft.bound_drawer_ids_json.filter((id) => id !== drawer.id) })}
                  trailing={<Badge tone={drawer.drawer_type === "collab" ? "purple" : "blue"}>{drawerTypeLabel(drawer.drawer_type)}</Badge>}>
                  {drawer.name}
                </CheckCard>
              ))}
            </div>
          )}
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <SelectBox label="唯一主播报者（发主动通知的助手，单选）" ariaLabel="唯一主播报者" value={draft.primary_broadcaster_mount_id || ""} onChange={(v) => onChange({ primary_broadcaster_mount_id: v || null })} options={broadcasterOptions} disabled={busy} />
          <Field label="多助手接力次数上限（1–8，默认 2）">
            <Input aria-label="接力上限" type="number" min={1} max={8} step={1} disabled={busy} value={Number.isFinite(draft.max_agent_hops) ? String(draft.max_agent_hops) : ""} onChange={(e) => onChange({ max_agent_hops: e.target.value === "" ? Number.NaN : Number(e.target.value) })} />
          </Field>
        </div>
        <div>
          <span className="ui-label">允许在该群回复的助手（可多选，@ 谁谁答、不抢答）</span>
          {orgMounts.length === 0 ? (
            <p className="mt-1 text-sm text-slate-500">暂无可用的公司共用助手，请先在「组织角色与助手挂载」中登记。</p>
          ) : (
            <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {orgMounts.map((mount) => (
                <CheckCard key={mount.id} checked={draft.responder_mount_ids_json.includes(mount.id)} disabled={busy}
                  onChange={() => onChange({ responder_mount_ids_json: toggleId(draft.responder_mount_ids_json, mount.id) })}
                  trailing={<>
                    <Badge tone="indigo">{runtimeLabel(mount.runtime_type)}</Badge>
                    {mount.status === "disabled" && <Badge tone="gray">已停用</Badge>}
                  </>}>
                  {mount.name}
                </CheckCard>
              ))}
            </div>
          )}
        </div>
        <div className="space-y-3 border-t border-black/[0.06] pt-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <span className="ui-group-label">群播报节奏（防刷屏）</span>
              <p className="mt-0.5 text-xs text-slate-500">打开后 AI 才能在本群主动发消息；中枢出口按窗口合并成 1 条摘要，不会刷屏。</p>
            </div>
            <CheckCard checked={draft.allow_proactive_broadcast} disabled={busy} onChange={(checked) => onChange({ allow_proactive_broadcast: checked })}> 允许 AI 在本群主动播报 </CheckCard>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <SelectBox label="冷却合并窗口" ariaLabel="冷却合并窗口" value={String(draft.throttle_window_minutes)} onChange={(v) => onChange({ throttle_window_minutes: Number(v) })} options={throttleOptions} disabled={busy} />
            <SelectBox label="窗口内超出时的处理" ariaLabel="超出处理策略" value={draft.overflow_policy} onChange={(v) => onChange({ overflow_policy: v as BindingDraft["overflow_policy"] })} options={OVERFLOW_POLICY_OPTIONS} disabled={busy} />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <CheckCard checked={Boolean(quiet?.enabled)} disabled={busy} onChange={(checked) => onChange({ quiet_hours_json: checked ? { enabled: true, start: quiet?.start || "22:00", end: quiet?.end || "08:00" } : null })}>
                开启静音时段（非紧急攒到结束后合并发）
              </CheckCard>
              {quiet?.enabled && (
                <div className="mt-2 flex items-center gap-2">
                  <Input aria-label="静音开始时间" value={quiet.start} placeholder="22:00" maxLength={5} disabled={busy} onChange={(e) => onChange({ quiet_hours_json: { ...quiet, start: e.target.value } })} />
                  <span className="text-xs text-slate-500">至</span>
                  <Input aria-label="静音结束时间" value={quiet.end} placeholder="08:00" maxLength={5} disabled={busy} onChange={(e) => onChange({ quiet_hours_json: { ...quiet, end: e.target.value } })} />
                </div>
              )}
              <p className="mt-1 text-[11px] text-slate-500">按上海时间 UTC+8 计算，例如 22:00 至 08:00。</p>
            </div>
            <CheckCard checked={draft.urgent_bypass} disabled={busy} onChange={(checked) => onChange({ urgent_bypass: checked })}> 紧急告警直发（穿透节流与静音时段） </CheckCard>
          </div>
        </div>
        <SelectBox label="消息通道归属" ariaLabel="通道归属模式" value={draft.owner_mode} disabled={busy}
          onChange={(v) => onChange({ owner_mode: v as BindingDraft["owner_mode"], primary_broadcaster_mount_id: null, responder_mount_ids_json: [] })}
          options={[ { value: "external_steward", label: "外部接入（外部 Agent）" }, { value: "self_runtime", label: "公司内置助手（默认关闭独立通道服务）" }, ]} />
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <CheckCard checked={draft.allow_ingest_files} disabled={busy} onChange={(checked) => onChange({ allow_ingest_files: checked })}> 允许向白名单抽屉归档文件（新增默认关闭） </CheckCard>
          <CheckCard checked={draft.enabled} disabled={busy} onChange={(checked) => onChange({ enabled: checked })}> 启用该群绑定（新增默认停用） </CheckCard>
        </div>
        <ModalFooter busy={busy} onClose={onClose} submitLabel={editingId ? "保存群绑定修改" : "保存群绑定"} />
      </form>
    </Modal>
  );
}
