"use client";
import React, { useRef } from "react";
import { Activity, Download, KeyRound, Link2, Plug, Plus, RefreshCw, ShieldAlert, ShieldCheck, Trash2, Users } from "lucide-react";
import { AiMark, Badge, Button, Card, EmptyState, Field, InfoTip, Input, PageHeader, Select, Skeleton, Textarea, cn, type IconType } from "@/components/ui";
import type { AgentPersona, ChannelBinding, Drawer, StewardMount } from "@/lib/types";
import {
  DEFAULT_MAX_AGENT_HOPS, ROLE_PRESET_OPTIONS, drawerTypeLabel, formatHeartbeat, isExportableRuntime, isPersonaDisabled,
  mountDisplayName, mountPersonaWarning, mountScopeLabel, nextTabForKey, personaName, personaStatusLabel, platformLabel,
  responderNames, rolePresetLabel, runtimeLabel, scopeLabel, tokenName, type CenterTab, type ExportSummary, type PersonaDraft,
  type StewardData,
} from "./stewardCenterLogic";
const TABS: Array<{ key: CenterTab; label: string }> = [ { key: "roles_mounts", label: "组织角色与助手挂载" }, { key: "bindings", label: "群 ↔ 抽屉白名单矩阵" } ];
const REFRESH_ICON = <RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />;
const TRASH_ICON = <Trash2 className="h-3 w-3" strokeWidth={1.75} />;
export function StewardStatusNotice({ kind, message, onRetry }: {
  kind: "loading" | "forbidden" | "error"; message?: string | null; onRetry?: () => void;
}) {
  if (kind === "loading") {
    return (
      <Card className="space-y-3 p-6" aria-busy="true" aria-label="正在加载管家挂载与通道中心">
        <Skeleton className="h-5 w-48" />
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-24 w-full rounded-2xl" />)}</div>
        <Skeleton className="h-12 w-full rounded-2xl" />
      </Card>
    );
  }
  if (kind === "forbidden") {
    return (
      <Card className="p-8 text-center" role="alert">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-red-50 text-red-600"><ShieldAlert className="h-6 w-6" strokeWidth={1.75} /></div>
        <h2 className="mt-3 text-lg font-bold text-red-700">无权访问管家挂载与通道中心</h2>
        <p className="mt-2 text-sm text-slate-600">当前账号没有管理组织角色、助手挂载或群绑定的权限。请联系组织管理员为你开通对应权限。</p>
        {message && <p className="mt-2 text-xs text-slate-500">服务端返回：{message}</p>}
        {onRetry && <div className="mt-4 flex justify-center"><Button variant="outline" icon={REFRESH_ICON} onClick={onRetry}>重新检查权限</Button></div>}
      </Card>
    );
  }
  return (
    <Card className="p-6" role="alert">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><ShieldAlert className="h-5 w-5" strokeWidth={1.75} /></div>
        <div className="flex-1">
          <h2 className="font-bold text-red-700">加载管家挂载与通道中心失败</h2>
          <p className="mt-1 text-sm text-slate-600">{message || "请求失败，请稍后重试。"}</p>
          {onRetry && <div className="mt-3"><Button variant="outline" icon={REFRESH_ICON} onClick={onRetry}>重试</Button></div>}
        </div>
      </div>
    </Card>
  );
}
export function StewardTabs({ tab, onTabChange }: { tab: CenterTab; onTabChange: (tab: CenterTab) => void }) {
  const tabRefs = useRef<Record<CenterTab, HTMLButtonElement | null>>({ roles_mounts: null, bindings: null, runtime: null });
  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, current: CenterTab) => {
    const next = nextTabForKey(current, event.key);
    if (!next) return;
    event.preventDefault();
    onTabChange(next);
    tabRefs.current[next]?.focus();
  };
  return (
    <div className="ui-tabs" role="tablist" aria-label="管家挂载与通道中心分区">
      {TABS.map(({ key, label }) => {
        const active = tab === key;
        return (
          <button key={key} ref={(el) => { tabRefs.current[key] = el; }} id={`steward-tab-${key}`} type="button" role="tab"
            aria-selected={active} aria-controls={`steward-panel-${key}`} tabIndex={active ? 0 : -1}
            onClick={() => onTabChange(key)} onKeyDown={(e) => onKeyDown(e, key)}
            className={cn("ui-tab ui-press", active && "ui-tab-active")}>
            {label}
          </button>
        );
      })}
    </div>
  );
}
export function BindingMatrix({ bindings, drawers, mounts }: { bindings: ChannelBinding[]; drawers: Drawer[]; mounts: StewardMount[] }) {
  if (bindings.length === 0) {
    return <EmptyState icon={Link2}><p className="text-sm">暂无群绑定，新增后在此查看群 ↔ 抽屉白名单矩阵。</p></EmptyState>;
  }
  return (
    <div className="mt-3 overflow-auto">
      <table className="ui-table">
        <caption className="sr-only">群与抽屉白名单矩阵</caption>
        <thead>
          <tr>
            <th>群 / 通道</th>
            {drawers.map((drawer) => (
              <th key={drawer.id}><span className="block">{drawer.name}</span><span className="text-[11px] font-normal">{drawerTypeLabel(drawer.drawer_type)}</span></th>
            ))}
            <th>唯一主播报者</th><th>响应角色</th><th>接力上限</th><th>状态</th>
          </tr>
        </thead>
        <tbody>
          {bindings.map((binding) => (
            <tr key={binding.id}>
              <td>
                <div className="font-medium text-slate-900">{binding.display_name}</div>
                <div className="text-[11px] text-slate-500">{platformLabel(binding.platform)} · {binding.external_chat_id}</div>
              </td>
              {drawers.map((drawer) => {
                const bound = binding.bound_drawer_ids_json.includes(drawer.id);
                return (
                  <td key={drawer.id} className={cn("text-center font-semibold", bound ? "text-emerald-700" : "text-slate-400")}
                    aria-label={`${binding.display_name} / ${drawer.name}：${bound ? "已绑定" : "未绑定"}`}>
                    {bound ? "✓" : "—"}
                  </td>
                );
              })}
              <td>{mountDisplayName(mounts, binding.primary_broadcaster_mount_id)}</td>
              <td>{responderNames(mounts, binding.responder_mount_ids_json)}</td>
              <td className="tabular-nums">{binding.max_agent_hops}</td>
              <td><Badge tone={binding.enabled ? "green" : "gray"}>{binding.enabled ? "启用中" : "已停用"}</Badge></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function SectionHead({ icon: Icon, title, desc, children }: { icon: IconType; title: string; desc: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 items-center gap-1.5">
        <h3 className="ui-title flex items-center gap-2 whitespace-nowrap"><Icon className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />{title}</h3>
        {desc && <InfoTip label={String(desc)}>{desc}</InfoTip>}
      </div>
      {children}
    </div>
  );
}
function PersonaItem({ persona, busy, onEditPersona, onTogglePersona, onRequestDeletePersona }: {
  persona: AgentPersona; busy: string | null;
  onEditPersona?: (persona: AgentPersona) => void; onTogglePersona?: (persona: AgentPersona) => void; onRequestDeletePersona?: (persona: AgentPersona) => void;
}) {
  const disabled = isPersonaDisabled(persona);
  const toggleBusy = busy === `persona-toggle-${persona.id}`;
  return (
    <div className={cn("ui-row px-3 py-2.5", disabled && "opacity-70")}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-slate-900">{persona.name}</span>
          <Badge tone={disabled ? "gray" : "green"}>{personaStatusLabel(persona.status)}</Badge>
          <Badge tone="indigo">{rolePresetLabel(persona.role_preset)}</Badge>
          <Badge tone="gray">org_shared</Badge>
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <Button variant="outline" size="xs" onClick={() => onEditPersona?.(persona)} disabled={busy !== null} title="编辑该组织角色">编辑</Button>
          <Button variant={disabled ? "primary-soft" : "outline"} size="xs" loading={toggleBusy} onClick={() => onTogglePersona?.(persona)} disabled={busy !== null && !toggleBusy}>{disabled ? "启用" : "停用"}</Button>
          <Button variant="danger-outline" size="xs" icon={TRASH_ICON} onClick={() => onRequestDeletePersona?.(persona)} disabled={busy !== null}>删除</Button>
        </div>
      </div>
      <div className="mt-1 text-xs text-slate-500">{persona.system_prompt ? persona.system_prompt : "未填写人设 Prompt"}</div>
      {disabled && <p className="mt-1 text-xs text-amber-700">已停用：绑定该角色的挂载已 Fail-Closed；启用后恢复。可先启用再编辑。</p>}
    </div>
  );
}
function MountItem({ mount, personas, tokens, scopes, busy, onFeishu, onEdit, onExport, onDisable }: {
  mount: StewardMount; personas: AgentPersona[]; tokens: StewardData["tokens"]; scopes: StewardData["scopes"]; busy: string | null;
  onFeishu: (mount: StewardMount) => void; onEdit: (mount: StewardMount) => void; onExport: (mount: StewardMount) => void; onDisable: (mount: StewardMount) => void;
}) {
  const exportable = isExportableRuntime(mount.runtime_type);
  const exportBusy = busy === `export-${mount.id}`;
  const personaWarning = mountPersonaWarning(personas, mount.persona_id);
  return (
    <div className="ui-row px-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[15px] font-semibold text-slate-900">{mount.name}</span>
          <Badge tone={mount.status === "active" ? "green" : "gray"}>{mount.status === "active" ? "启用中" : "已停用"}</Badge>
          <Badge tone="indigo">{runtimeLabel(mount.runtime_type)}</Badge>
          <Badge tone="blue">{mountScopeLabel(mount.mount_scope)}</Badge>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {mount.runtime_type === "hermes" && (
            <Button variant="primary-soft" size="xs" icon={<Plug className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => onFeishu(mount)} disabled={busy !== null}>飞书群机器人</Button>
          )}
          <Button variant="outline" size="xs" onClick={() => onEdit(mount)} disabled={busy !== null}>编辑</Button>
          <Button variant="outline" size="xs" icon={<Download className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={exportBusy} disabled={!exportable || (busy !== null && !exportBusy)} onClick={() => onExport(mount)} title={exportable ? "导出该挂载的外部 Agent 配置包 JSON" : "仅外部 Agent 管家支持导出配置包"}>
            {exportBusy ? "导出中…" : "导出配置包"}
          </Button>
          {mount.status === "active" && (
            <Button variant="danger-outline" size="xs" icon={TRASH_ICON} onClick={() => onDisable(mount)} disabled={busy !== null}>停用</Button>
          )}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-slate-600">
        <span>绑定角色：{personaName(personas, mount.persona_id)}</span>
        {personaWarning === "disabled" && <Badge tone="red">角色已停用 · 挂载 Fail-Closed</Badge>}
        {personaWarning === "unknown" && <Badge tone="red">未知角色 · 挂载 Fail-Closed</Badge>}
        <span>·</span>
        <span>授权凭证：{tokenName(tokens, mount.service_agent_token_id)}（密钥已隐藏）</span>
        <span>·</span>
        <span className="flex items-center gap-1"><Activity className="h-3 w-3 text-slate-500" strokeWidth={1.75} /> 最近心跳：{formatHeartbeat(mount.last_heartbeat_at)}</span>
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1 text-xs">
        <span className="text-slate-500">授权范围：</span>
        {mount.allowed_scopes_json.length === 0
          ? <Badge tone="gray">尚未允许任何操作</Badge>
          : mount.allowed_scopes_json.map((scopeKey) => <Badge key={scopeKey} tone="blue">{scopeLabel(scopes, scopeKey)}</Badge>)}
        <span className="ml-2 text-slate-500">额外能力：</span>
        {mount.allowed_extension_slots_json.length === 0
          ? <Badge tone="gray">未开启额外能力</Badge>
          : mount.allowed_extension_slots_json.map((slot) => <Badge key={slot} tone="purple">{slot}</Badge>)}
      </div>
    </div>
  );
}
function BindingItem({ binding, drawers, mounts, busy, onEdit, onDisable }: {
  binding: ChannelBinding; drawers: Drawer[]; mounts: StewardMount[]; busy: string | null;
  onEdit: (binding: ChannelBinding) => void; onDisable: (binding: ChannelBinding) => void;
}) {
  return (
    <div className="ui-row px-3 py-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[15px] font-semibold text-slate-900">{binding.display_name}</span>
          <Badge tone="sky">{platformLabel(binding.platform)}</Badge>
          <Badge tone={binding.enabled ? "green" : "gray"}>{binding.enabled ? "启用中" : "已停用"}</Badge>
          <code className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600">{binding.external_chat_id}</code>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant="outline" size="xs" onClick={() => onEdit(binding)} disabled={busy !== null}>编辑</Button>
          {binding.enabled && <Button variant="danger-outline" size="xs" icon={TRASH_ICON} onClick={() => onDisable(binding)} disabled={busy !== null}>停用</Button>}
        </div>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-1 text-xs">
        <span className="text-slate-500">抽屉白名单：</span>
        {binding.bound_drawer_ids_json.length === 0 ? <Badge tone="gray">未绑定抽屉</Badge> : binding.bound_drawer_ids_json.map((drawerId) => {
          const drawer = drawers.find((item) => item.id === drawerId);
          return <Badge key={drawerId} tone={drawer?.drawer_type === "collab" ? "purple" : "blue"}>{drawer ? drawer.name : "未知/不可绑定抽屉"}</Badge>;
        })}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-600">
        <span>唯一主播报者：{mountDisplayName(mounts, binding.primary_broadcaster_mount_id)}</span>
        <span>响应角色：{responderNames(mounts, binding.responder_mount_ids_json)}</span>
        <span>接力上限：{binding.max_agent_hops}</span>
        <span>主动播报：{binding.allow_proactive_broadcast ? (binding.throttle_window_minutes === 0 ? "开启（即时发送）" : `开启（每 ${binding.throttle_window_minutes} 分钟合并摘要）`) : "关闭（仅被 @ 回复）"}</span>
        <span>实时播报：{binding.realtime_broadcast_enabled ? "开启" : "关闭"}</span>
        <span>归档：{binding.allow_ingest_files ? "允许" : "关闭"}</span>
        <span>归属：{binding.owner_mode === "external_steward" ? "外部接入（外部 Agent）" : "公司内置助手"}</span>
      </div>
    </div>
  );
}
export interface StewardCenterViewProps {
  data: StewardData; tab: CenterTab; onTabChange: (tab: CenterTab) => void; busy: string | null;
  feishuBotQrEnabled?: boolean | null; onOpenAuthorization?: () => void; onOpenAssistants?: () => void; onRefresh: () => void; refreshing?: boolean;
  personaDraft: PersonaDraft; onPersonaDraftChange: (draft: PersonaDraft) => void; onCreatePersona: (e: React.FormEvent) => void;
  personaEditingId?: string | null; onEditPersona?: (persona: AgentPersona) => void; onCancelPersonaEdit?: () => void;
  onTogglePersona?: (persona: AgentPersona) => void; onRequestDeletePersona?: (persona: AgentPersona) => void;
  onOpenCreateMount: () => void; onOpenEditMount: (mount: StewardMount) => void; onFeishu: (mount: StewardMount) => void;
  onExportMount: (mount: StewardMount) => void; onRequestDisableMount: (mount: StewardMount) => void;
  onOpenCreateBinding: () => void; onOpenEditBinding: (binding: ChannelBinding) => void; onRequestDisableBinding: (binding: ChannelBinding) => void;
  lastExport?: ExportSummary | null; runtimePanel?: React.ReactNode; runtimeOnly?: boolean;
}
export function StewardCenterView({
  data, tab, onTabChange, busy, feishuBotQrEnabled = null, onOpenAuthorization, onOpenAssistants, onRefresh, refreshing,
  personaDraft, onPersonaDraftChange, onCreatePersona, personaEditingId, onEditPersona, onCancelPersonaEdit, onTogglePersona,
  onRequestDeletePersona, onOpenCreateMount, onOpenEditMount, onFeishu, onExportMount, onRequestDisableMount, onOpenCreateBinding,
  onOpenEditBinding, onRequestDisableBinding, lastExport, runtimePanel, runtimeOnly,
}: StewardCenterViewProps) {
  if (runtimeOnly) return <>{runtimePanel}</>;
  const { personas, tokens, scopes, mounts, bindings, drawers } = data;
  const editingPersona = personaEditingId ? personas.find((persona) => persona.id === personaEditingId) || null : null;
  const personaSaving = busy === "persona" || Boolean(editingPersona && busy === `persona-${editingPersona.id}`);
  return (
    <>
      <PageHeader icon={Plug} title="管家挂载与通道中心" description="这里只管理公司公用机器人 / 群机器人（非个人助手）；个人助手请在左侧「我的助手」里配置。新增挂载默认停用，实际权限需在授权台逐项勾选确认后才生效。">
        <div className="flex flex-wrap items-center gap-2">
          {onOpenAuthorization && (
            <Button variant="primary" size="md" icon={<KeyRound className="h-4 w-4" strokeWidth={1.75} />} onClick={onOpenAuthorization}>前往 Web 授权台</Button>
          )}
          <Button variant="outline" size="md" icon={<RefreshCw className={cn("h-4 w-4", refreshing && "animate-spin")} strokeWidth={1.75} />} onClick={onRefresh} disabled={refreshing}>刷新</Button>
        </div>
      </PageHeader>
      {feishuBotQrEnabled !== null && (
        <div className={cn("rounded-xl border px-3.5 py-2.5 text-xs", feishuBotQrEnabled ? "border-emerald-200/70 bg-emerald-50/50 text-emerald-900" : "border-amber-200/70 bg-amber-50/60 text-amber-900")}>
          {feishuBotQrEnabled ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-medium"><ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} /> 飞书机器人已就绪 <InfoTip label="飞书机器人接入服务已就绪，可在「我的助手 → 通道」为各助手扫码新建或关联已有机器人。">飞书机器人接入服务已就绪，可在「我的助手 → 通道」为各助手扫码新建或关联已有机器人。</InfoTip></span>
              {onOpenAssistants && <Button variant="outline" size="xs" onClick={onOpenAssistants}>去绑定</Button>}
            </div>
          ) : (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-semibold"><ShieldAlert className="h-3.5 w-3.5" strokeWidth={1.75} /> 飞书机器人通道待开通 <InfoTip label="请在部署目录 .env 配置 32 位以上 HERMES_FEISHU_KEY 并启动 docker compose --profile hermes-feishu up -d，刷新后即可在「我的助手」扫码或关联机器人。">请在部署目录 .env 配置 32 位以上 HERMES_FEISHU_KEY 并启动 docker compose --profile hermes-feishu up -d，刷新后即可在「我的助手」扫码或关联机器人。</InfoTip></span>
              {onOpenAssistants && <Button variant="outline" size="xs" onClick={onOpenAssistants}>返回我的助手</Button>}
            </div>
          )}
        </div>
      )}
      <StewardTabs tab={tab} onTabChange={onTabChange} />
      {tab === "roles_mounts" && (
        <div id="steward-panel-roles_mounts" role="tabpanel" aria-labelledby="steward-tab-roles_mounts" className="space-y-5">
          <Card className="p-5">
            <details open={Boolean(personaEditingId)}>
              <summary className="flex cursor-pointer list-none items-start justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <h3 className="ui-title flex items-center gap-2 whitespace-nowrap"><Users className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 公司共享角色模板（可选）</h3>
                  <InfoTip label="给多个公司公用助手复用同一份名称与人设提示词；停用或删除后绑定挂载立即失效。">给多个公司公用助手复用同一份名称与人设提示词；停用或删除后绑定挂载立即失效。</InfoTip>
                </div>
                <span className="shrink-0 text-xs text-slate-500">{personas.length} 个</span>
              </summary>
              <div className="mt-3">
                {personas.length === 0 ? (
                  <EmptyState icon={Users}><p className="text-sm">暂无组织角色</p></EmptyState>
                ) : (
                  <div className="grid grid-cols-1 gap-2 md:grid-cols-2">
                    {personas.map((persona) => (
                      <PersonaItem key={persona.id} persona={persona} busy={busy} onEditPersona={onEditPersona} onTogglePersona={onTogglePersona} onRequestDeletePersona={onRequestDeletePersona} />
                    ))}
                  </div>
                )}
                <form onSubmit={onCreatePersona} className="mt-4 space-y-3 border-t border-black/[0.06] pt-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5">
                      <h4 className="text-sm font-semibold text-slate-900">{editingPersona ? "编辑组织角色" : "登记组织角色"}</h4>
                      {editingPersona && <InfoTip label={`正在编辑【${editingPersona.name}】：PUT 全量替换会保留未在本表单展示的模型、技能与抽屉等既有字段。`}>{`正在编辑【${editingPersona.name}】：PUT 全量替换会保留未在本表单展示的模型、技能与抽屉等既有字段。`}</InfoTip>}
                    </div>
                    {editingPersona && <Button type="button" variant="outline" size="xs" onClick={onCancelPersonaEdit} disabled={busy !== null}>取消编辑</Button>}
                  </div>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                    <Field label="角色名称">
                      <Input aria-label="组织角色名称" value={personaDraft.name} onChange={(e) => onPersonaDraftChange({ ...personaDraft, name: e.target.value })} placeholder="例如：产品经理" maxLength={120} disabled={busy !== null} />
                    </Field>
                    <Field label="角色预设 role_preset">
                      <Select aria-label="角色预设" value={personaDraft.role_preset} onChange={(e) => onPersonaDraftChange({ ...personaDraft, role_preset: e.target.value as PersonaDraft["role_preset"] })} disabled={busy !== null}>
                        {ROLE_PRESET_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
                      </Select>
                    </Field>
                    <Field label="人设 Prompt（可选）">
                      <Textarea aria-label="人设 Prompt" rows={2} value={personaDraft.system_prompt} onChange={(e) => onPersonaDraftChange({ ...personaDraft, system_prompt: e.target.value })} placeholder="描述该角色的职责与人设" disabled={busy !== null} />
                    </Field>
                  </div>
                  <Button type="submit" variant="dark" loading={personaSaving} disabled={busy !== null && !personaSaving}>{editingPersona ? "保存角色修改" : "登记组织角色"}</Button>
                </form>
              </div>
            </details>
          </Card>
          <Card className="p-5">
            <SectionHead icon={AiMark} title="已添加的助手" desc="当前管理公司共用助手。导出包会引用对应的授权凭证，密钥原文不会保存在此页面。">
              <Button variant="primary" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={onOpenCreateMount} disabled={busy !== null}>新增助手挂载</Button>
            </SectionHead>
            {mounts.length === 0 ? (
              <EmptyState icon={AiMark}><p className="text-sm">还没有添加助手</p></EmptyState>
            ) : (
              <div className="mt-3 divide-y divide-black/[0.05]">
                {mounts.map((mount) => (
                  <MountItem key={mount.id} mount={mount} personas={personas} tokens={tokens} scopes={scopes} busy={busy} onFeishu={onFeishu} onEdit={onOpenEditMount} onExport={onExportMount} onDisable={onRequestDisableMount} />
                ))}
              </div>
            )}
            <div className="mt-3 flex items-center gap-1.5 text-xs text-amber-800"><ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /><span>谨防凭证泄露</span><InfoTip label="请仅在你控制的安全环境中使用导出的连接配置。凭证可随时撤销，撤销后助手访问立即失效。">请仅在你控制的安全环境中使用导出的连接配置。凭证可随时撤销，撤销后助手访问立即失效。</InfoTip></div>
          </Card>
          {lastExport && (
            <Card className="ui-fade-in p-4" role="status">
              <div className="flex flex-wrap items-center gap-2 text-sm text-slate-900">
                <ShieldCheck className="h-4 w-4 text-emerald-600" strokeWidth={1.75} />
                已导出配置包：<span className="font-medium">{lastExport.filename}</span>
                <span className="text-slate-500">（文件：{lastExport.fileNames.join("、") || "无"}）</span>
              </div>
              <p className="mt-1 text-xs text-slate-500">{lastExport.envHint}</p>
            </Card>
          )}
        </div>
      )}
      {tab === "bindings" && (
        <div id="steward-panel-bindings" role="tabpanel" aria-labelledby="steward-tab-bindings" className="space-y-5">
          <Card className="p-5">
            <SectionHead icon={Link2} title="群 ↔ 抽屉白名单矩阵"
              desc={`每个群严格限定可访问抽屉白名单；主动播报只由唯一主播报者发送，响应角色可多个，接力上限 ${DEFAULT_MAX_AGENT_HOPS}（1–8 可调）。`}>
              <Button variant="primary" icon={<Plus className="h-4 w-4" strokeWidth={1.75} />} onClick={onOpenCreateBinding} disabled={busy !== null}>新增群绑定</Button>
            </SectionHead>
            {drawers.length === 0 && bindings.length > 0 && (
              <p className="mt-2 text-xs text-slate-500">当前没有可绑定抽屉（个人、仅可发现及无权授权的协同抽屉已排除）。</p>
            )}
            <BindingMatrix bindings={bindings} drawers={drawers} mounts={mounts} />
          </Card>
          {bindings.length > 0 && (
            <Card className="p-5">
              <h3 className="ui-title">群绑定配置明细</h3>
              <div className="mt-2 divide-y divide-black/[0.05]">
                {bindings.map((binding) => (
                  <BindingItem key={binding.id} binding={binding} drawers={drawers} mounts={mounts} busy={busy} onEdit={onOpenEditBinding} onDisable={onRequestDisableBinding} />
                ))}
              </div>
            </Card>
          )}
        </div>
      )}
      {tab === "runtime" && (
        <div id="steward-panel-runtime" role="tabpanel" aria-labelledby="steward-tab-runtime" className="space-y-5"> {runtimePanel} </div>
      )}
    </>
  );
}
