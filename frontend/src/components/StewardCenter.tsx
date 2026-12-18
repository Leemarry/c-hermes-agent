"use client";
import React, { useEffect, useRef, useState } from "react";
import {
  Activity,
  Bot,
  Download,
  KeyRound,
  Link2,
  Plug,
  Plus,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Users,
} from "lucide-react";
import {
  Badge,
  Button,
  Card,
  CloseButton,
  EmptyState,
  Field,
  Input,
  Modal,
  Select,
  Skeleton,
  Textarea,
  cn,
  useToast,
} from "@/components/ui";
import { api } from "@/lib/api";
import type {
  AgentPersona,
  AgentScope,
  AgentTokenInfo,
  ChannelBinding,
  Drawer,
  StewardMount,
} from "@/lib/types";
import {
  DEFAULT_MAX_AGENT_HOPS,
  DRAWER_AGENT_TOKEN_ENV,
  EXPORT_TOKEN_ENV_HINT,
  GROUP_PLATFORM_OPTIONS,
  ROLE_PRESET_OPTIONS,
  RUNTIME_OPTIONS,
  STEWARD_SCOPES,
  createDefaultBindingDraft,
  createDefaultMountDraft,
  createDefaultPersonaDraft,
  createPersonaAndReload,
  disableBindingAndReload,
  disableMountAndReload,
  draftFromBinding,
  draftFromMount,
  drawerTypeLabel,
  emptyStewardData,
  exportMountPackage,
  formatHeartbeat,
  isExportableRuntime,
  loadStewardData,
  mountDisplayName,
  mountScopeLabel,
  nextTabForKey,
  parseSlotList,
  personaName,
  platformLabel,
  responderNames,
  rolePresetLabel,
  runtimeLabel,
  saveBindingAndReload,
  saveMountAndReload,
  scopeLabel,
  toggleId,
  tokenName,
  triggerBrowserDownload,
  type BindingDraft,
  type CenterTab,
  type ExportSummary,
  type MountDraft,
  type MutationOutcome,
  type PersonaDraft,
  type StewardData,
} from "./stewardCenterLogic";

export interface StewardCenterProps {
  token: string;
  currentUserId: string;
  onOpenAuthorization?: () => void;
}

const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };

export function StewardStatusNotice({
  kind,
  message,
  onRetry,
}: {
  kind: "loading" | "forbidden" | "error";
  message?: string | null;
  onRetry?: () => void;
}) {
  if (kind === "loading") {
    return (
      <Card className="p-6" aria-busy="true" aria-label="正在加载管家挂载与通道中心">
        <Skeleton className="hx w-48" />
        <div className="m4 grid grid-cols-1 gap-3 md:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-24 wf r2" />
          ))}
        </div>
        <div className="mt-4 v2">
          <Skeleton className="h-12 wf r2" />
          <Skeleton className="h-12 wf r2" />
        </div>
      </Card>
    );
  }
  if (kind === "forbidden") {
    return (
      <Card className="p-8 text-center" role="alert">
        <div className="mx-auto f h-12 w-12 ic jc rf br50 text-red-600">
          <ShieldAlert className="h-6 w-6" />
        </div>
        <h2 className="m3 text-lg f7 text-red-700">无权访问管家挂载与通道中心</h2>
        <p className="m2 tm c6">仅总监管（super_admin）可以管理组织角色、org_group 管家挂载与群绑定配置。</p>
        {message && <p className="m2 tx c4">服务端返回：{message}</p>}
        {onRetry && (
          <div className="mt-4 f justify-center">
            <Button variant="outline" icon={<RefreshCw className="h3 w3" />} onClick={onRetry}>
              重新检查权限
            </Button>
          </div>
        )}
      </Card>
    );
  }
  return (
    <Card className="p-6" role="alert">
      <div className="f is g3">
        <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
          <ShieldAlert className="h-5 w-5" />
        </div>
        <div className="f1">
          <h2 className="f7 text-red-700">加载管家挂载与通道中心失败</h2>
          <p className="m1 tm c6">{message || "请求失败，请稍后重试。"}</p>
          {onRetry && (
            <div className="m3">
              <Button variant="outline" icon={<RefreshCw className="h3 w3" />} onClick={onRetry}>
                重试
              </Button>
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}

export function StewardTabs({
  tab,
  onTabChange,
}: {
  tab: CenterTab;
  onTabChange: (tab: CenterTab) => void;
}) {
  const tabRefs = useRef<Record<CenterTab, HTMLButtonElement | null>>({ roles_mounts: null, bindings: null });
  const tabs: Array<{ key: CenterTab; label: string }> = [
    { key: "roles_mounts", label: "组织角色与管家挂载" },
    { key: "bindings", label: "群 ↔ 抽屉白名单矩阵" },
  ];
  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, current: CenterTab) => {
    const next = nextTabForKey(current, event.key);
    if (!next) return;
    event.preventDefault();
    onTabChange(next);
    tabRefs.current[next]?.focus();
  };
  return (
    <div className="f r2 b b2 s50 p-1 tm" role="tablist" aria-label="管家挂载与通道中心分区">
      {tabs.map(({ key, label }) => {
        const active = tab === key;
        return (
          <button
            key={key}
            ref={(el) => {
              tabRefs.current[key] = el;
            }}
            id={`steward-tab-${key}`}
            type="button"
            role="tab"
            aria-selected={active}
            aria-controls={`steward-panel-${key}`}
            tabIndex={active ? 0 : -1}
            onClick={() => onTabChange(key)}
            onKeyDown={(e) => onKeyDown(e, key)}
            className={cn(
              "ui-press r1 px-4 pv fm ta d1",
              active ? "bw c9 ss ring-1 ring-slate-200/70" : "c6 ht9"
            )}
          >
            {label}
          </button>
        );
      })}
    </div>
  );
}

export function MountEditorModal({
  editingId,
  draft,
  personas,
  tokens,
  scopes,
  busy,
  onChange,
  onSubmit,
  onClose,
  onOpenAuthorization,
}: {
  editingId: string | null;
  draft: MountDraft;
  personas: AgentPersona[];
  tokens: AgentTokenInfo[];
  scopes: AgentScope[];
  busy: boolean;
  onChange: (patch: Partial<MountDraft>) => void;
  onSubmit: (e: React.FormEvent) => void;
  onClose: () => void;
  onOpenAuthorization?: () => void;
}) {
  const [slotText, setSlotText] = useState(() => draft.allowed_extension_slots_json.join(", "));
  const tokenMissingFromUsable =
    Boolean(editingId) &&
    Boolean(draft.service_agent_token_id) &&
    !tokens.some((token) => token.id === draft.service_agent_token_id);
  return (
    <Modal
      label={editingId ? "编辑管家挂载" : "登记管家挂载"}
      className="max-h-[90vh] max-w-2xl oa r4 bw p-6"
      onClose={onClose}
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <div className="f ic jb">
          <div>
            <h3 className="text-lg f7 c9">{editingId ? "编辑管家挂载" : "登记管家挂载"}</h3>
            <p className="tx c5">Phase 1 仅管理 org_group 组织群挂载；新增默认停用、不授予任何 Capability Scope、不开放扩展槽位。</p>
          </div>
          <CloseButton onClick={onClose} disabled={busy} />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="挂载名称">
            <Input
              aria-label="挂载名称"
              value={draft.name}
              onChange={(e) => onChange({ name: e.target.value })}
              placeholder="例如：核心客户群管家"
              maxLength={120}
              disabled={busy}
            />
          </Field>
          <Field label="运行类型 runtime_type">
            <Select
              aria-label="运行类型"
              value={draft.runtime_type}
              onChange={(e) => onChange({ runtime_type: e.target.value as MountDraft["runtime_type"] })}
              disabled={busy}
            >
              {RUNTIME_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        <div className="f fw ic g2 r2 b b2 s50 px-3 y2 tm c7">
          <span>挂载范围：</span>
          <Badge tone="blue">org_group · 组织群挂载</Badge>
          <span className="tx c5">个人托管 / 自备挂载不在本页开放。</span>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="绑定组织角色">
            <Select
              aria-label="绑定组织角色"
              value={draft.persona_id}
              onChange={(e) => onChange({ persona_id: e.target.value })}
              disabled={busy || personas.length === 0}
            >
              <option value="">{personas.length === 0 ? "暂无组织角色，请先登记" : "请选择组织角色"}</option>
              {personas.map((persona) => (
                <option key={persona.id} value={persona.id}>
                  {persona.name}（{rolePresetLabel(persona.role_preset)}）
                </option>
              ))}
            </Select>
          </Field>
          <Field label="本人专用 Agent Token">
            <Select
              aria-label="本人专用 Agent Token"
              value={draft.service_agent_token_id}
              onChange={(e) => onChange({ service_agent_token_id: e.target.value })}
              disabled={busy || Boolean(editingId)}
            >
              <option value="">{tokens.length === 0 ? "暂无可用的本人 Token" : "请选择本人有效专用 Token"}</option>
              {tokenMissingFromUsable && (
                <option value={draft.service_agent_token_id}>当前绑定的 Token（已停用或过期，不可更换）</option>
              )}
              {tokens.map((token) => (
                <option key={token.id} value={token.id}>
                  {token.name}（{token.agent_type}）
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {editingId && <p className="tx c5">PUT 全量替换时不会更换专用 Token，仅提交可写字段。</p>}
        {!editingId && tokens.length === 0 && (
          <div className="f fw ic jb g2 r2 b border-amber-200 ba50 px-3 y2 tx text-amber-800">
            <span>尚未创建可用的本人专用 Agent Token，请先在 Web 授权台生成并确认委派范围。</span>
            {onOpenAuthorization && (
              <Button variant="outline" size="xs" onClick={onOpenAuthorization}>
                前往 Web 授权台
              </Button>
            )}
          </div>
        )}
        <div>
          <span className="ui-label">授权范围 allowed_scopes_json（默认全部不勾选）</span>
          <p className="tx c5">挂载范围只能收窄，最终是否允许 AI 代操作仍取决于 Web 授权台显式勾选确认。</p>
          <div className="m2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
            {STEWARD_SCOPES.map((scopeKey) => {
              const scopeInfo = scopes.find((scope) => scope.scope_key === scopeKey);
              const checked = draft.allowed_scopes_json.includes(scopeKey);
              return (
                <label
                  key={scopeKey}
                  className={cn(
                    "f cp ic jb g2 r2 b px-3 y2 tx ta d1",
                    checked ? "border-blue-300 bb text-blue-800" : "b2 hover:bg-slate-50"
                  )}
                >
                  <span className="f ic g2">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) =>
                        onChange({
                          allowed_scopes_json: e.target.checked
                            ? [...draft.allowed_scopes_json, scopeKey]
                            : draft.allowed_scopes_json.filter((item) => item !== scopeKey),
                        })
                      }
                      disabled={busy}
                    />
                    <span>{scopeLabel(scopes, scopeKey)}</span>
                  </span>
                  <span className="f s0 ic g1">
                    <code className="rd s1 p1 t1 c6">{scopeKey}</code>
                    {scopeInfo && (
                      <Badge tone={RISK_TONE[scopeInfo.risk] || "gray"} className="text-[10px]">
                        {RISK_LABEL[scopeInfo.risk] || scopeInfo.risk}
                      </Badge>
                    )}
                  </span>
                </label>
              );
            })}
          </div>
        </div>
        <Field label="扩展槽位 allowed_extension_slots_json（Phase 1 默认留空关闭）">
          <Input
            aria-label="扩展槽位"
            value={slotText}
            onChange={(e) => {
              setSlotText(e.target.value);
              onChange({ allowed_extension_slots_json: parseSlotList(e.target.value) });
            }}
            placeholder="多个以逗号分隔，默认留空"
            disabled={busy}
          />
        </Field>
        <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tm c7">
          <input
            type="checkbox"
            checked={draft.status === "active"}
            onChange={(e) => onChange({ status: e.target.checked ? "active" : "disabled" })}
            disabled={busy}
          />
          保存后启用该挂载（新增默认停用）
        </label>
        <div className="f justify-end g2">
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            {editingId ? "保存挂载修改" : "保存管家挂载"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function BindingEditorModal({
  editingId,
  draft,
  drawers,
  mounts,
  busy,
  onChange,
  onSubmit,
  onClose,
}: {
  editingId: string | null;
  draft: BindingDraft;
  drawers: Drawer[];
  mounts: StewardMount[];
  busy: boolean;
  onChange: (patch: Partial<BindingDraft>) => void;
  onSubmit: (e: React.FormEvent) => void;
  onClose: () => void;
}) {
  const orgMounts = mounts.filter((mount) => mount.mount_scope === "org_group");
  return (
    <Modal
      label={editingId ? "编辑群绑定" : "新增群绑定"}
      className="max-h-[90vh] max-w-3xl oa r4 bw p-6"
      onClose={onClose}
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <div className="f ic jb">
          <div>
            <h3 className="text-lg f7 c9">{editingId ? "编辑群绑定" : "新增群绑定"}</h3>
            <p className="tx c5">群绑定严格限定白名单抽屉；新增默认停用、不允许归档、不开启实时播报；主动播报只由唯一主播报者发送。</p>
          </div>
          <CloseButton onClick={onClose} disabled={busy} />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="平台 platform">
            <Select
              aria-label="平台"
              value={draft.platform}
              onChange={(e) => onChange({ platform: e.target.value as BindingDraft["platform"] })}
              disabled={busy}
            >
              {GROUP_PLATFORM_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="群名称 display_name">
            <Input
              aria-label="群名称"
              value={draft.display_name}
              onChange={(e) => onChange({ display_name: e.target.value })}
              placeholder="例如：核心客户群"
              maxLength={120}
              disabled={busy}
            />
          </Field>
          <Field label="群外部 ID external_chat_id">
            <Input
              aria-label="群外部 ID"
              value={draft.external_chat_id}
              onChange={(e) => onChange({ external_chat_id: e.target.value })}
              placeholder="oc_xxx / chat_id"
              maxLength={255}
              disabled={busy}
            />
          </Field>
        </div>
        <div>
          <span className="ui-label">绑定抽屉白名单 bound_drawer_ids_json（仅列出可绑定公共/部门与本人有权授权的协同抽屉）</span>
          {drawers.length === 0 ? (
            <p className="m1 tm c5">暂无可绑定抽屉（个人私有、仅可发现及他人协同抽屉不会显示）。</p>
          ) : (
            <div className="m2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {drawers.map((drawer) => {
                const checked = draft.bound_drawer_ids_json.includes(drawer.id);
                return (
                  <label
                    key={drawer.id}
                    className={cn(
                      "f cp ic jb g2 r2 b px-3 y2 tx ta d1",
                      checked ? "border-blue-300 bb text-blue-800" : "b2 hover:bg-slate-50"
                    )}
                  >
                    <span className="f ic g2 tr">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) =>
                          onChange({
                            bound_drawer_ids_json: e.target.checked
                              ? [...draft.bound_drawer_ids_json, drawer.id]
                              : draft.bound_drawer_ids_json.filter((id) => id !== drawer.id),
                          })
                        }
                        disabled={busy}
                      />
                      <span className="tr">{drawer.name}</span>
                    </span>
                    <Badge tone={drawer.drawer_type === "collab" ? "purple" : "blue"} className="s0 text-[10px]">
                      {drawerTypeLabel(drawer.drawer_type)}
                    </Badge>
                  </label>
                );
              })}
            </div>
          )}
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="唯一主播报者 primary_broadcaster_mount_id（单选）">
            <Select
              aria-label="唯一主播报者"
              value={draft.primary_broadcaster_mount_id || ""}
              onChange={(e) => onChange({ primary_broadcaster_mount_id: e.target.value || null })}
              disabled={busy}
            >
              <option value="">未设置</option>
              {orgMounts.map((mount) => (
                <option key={mount.id} value={mount.id}>
                  {mount.name}（{runtimeLabel(mount.runtime_type)}
                  {mount.status === "disabled" ? " · 已停用" : ""}）
                </option>
              ))}
            </Select>
          </Field>
          <Field label="接力上限 max_agent_hops（1–8，默认 2）">
            <Input
              aria-label="接力上限"
              type="number"
              min={1}
              max={8}
              step={1}
              value={Number.isFinite(draft.max_agent_hops) ? String(draft.max_agent_hops) : ""}
              onChange={(e) =>
                onChange({ max_agent_hops: e.target.value === "" ? Number.NaN : Number(e.target.value) })
              }
              disabled={busy}
            />
          </Field>
        </div>
        <div>
          <span className="ui-label">响应角色 responder_mount_ids_json（可多选，同群多角色共存且不抢答）</span>
          {orgMounts.length === 0 ? (
            <p className="m1 tm c5">暂无 org_group 管家挂载，请先在「组织角色与管家挂载」中登记。</p>
          ) : (
            <div className="m2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {orgMounts.map((mount) => {
                const checked = draft.responder_mount_ids_json.includes(mount.id);
                return (
                  <label
                    key={mount.id}
                    className={cn(
                      "f cp ic jb g2 r2 b px-3 y2 tx ta d1",
                      checked ? "border-indigo-300 bi50 ci8" : "b2 hover:bg-slate-50"
                    )}
                  >
                    <span className="f ic g2 tr">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={(e) =>
                          onChange({
                            responder_mount_ids_json: toggleId(draft.responder_mount_ids_json, mount.id),
                          })
                        }
                        disabled={busy}
                      />
                      <span className="tr">{mount.name}</span>
                    </span>
                    <span className="f s0 ic g1">
                      <Badge tone="indigo" className="text-[10px]">
                        {runtimeLabel(mount.runtime_type)}
                      </Badge>
                      {mount.status === "disabled" && <Badge tone="gray" className="text-[10px]">已停用</Badge>}
                    </span>
                  </label>
                );
              })}
            </div>
          )}
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="定时简报 Cron 表达式 cron_digest_expr（留空关闭）">
            <Input
              aria-label="定时简报 Cron 表达式"
              value={draft.cron_digest_expr ?? ""}
              onChange={(e) => onChange({ cron_digest_expr: e.target.value === "" ? null : e.target.value })}
              placeholder="例如：0 9 * * 1-5"
              maxLength={120}
              disabled={busy}
            />
          </Field>
          <Field label="通道归属模式 owner_mode">
            <Select
              aria-label="通道归属模式"
              value={draft.owner_mode}
              onChange={(e) => onChange({ owner_mode: e.target.value as BindingDraft["owner_mode"] })}
              disabled={busy}
            >
              <option value="external_steward">外部管家 (external_steward)</option>
              <option value="self_runtime">自研运行时 (self_runtime)</option>
            </Select>
          </Field>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tx c7">
            <input
              type="checkbox"
              checked={draft.realtime_broadcast_enabled}
              onChange={(e) => onChange({ realtime_broadcast_enabled: e.target.checked })}
              disabled={busy}
            />
            开启实时变更播报（仅唯一主播报者发送）
          </label>
          <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tx c7">
            <input
              type="checkbox"
              checked={draft.allow_ingest_files}
              onChange={(e) => onChange({ allow_ingest_files: e.target.checked })}
              disabled={busy}
            />
            允许向白名单抽屉归档文件（新增默认关闭）
          </label>
          <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tx c7 sm:col-span-2">
            <input
              type="checkbox"
              checked={draft.enabled}
              onChange={(e) => onChange({ enabled: e.target.checked })}
              disabled={busy}
            />
            启用该群绑定（新增默认停用）
          </label>
        </div>
        <div className="f justify-end g2">
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" variant="primary" loading={busy}>
            {editingId ? "保存群绑定修改" : "保存群绑定"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

export function BindingMatrix({
  bindings,
  drawers,
  mounts,
}: {
  bindings: ChannelBinding[];
  drawers: Drawer[];
  mounts: StewardMount[];
}) {
  if (bindings.length === 0) {
    return (
      <EmptyState icon={Link2}>
        <p className="tm">暂无群绑定，新增后在此查看群 ↔ 抽屉白名单矩阵。</p>
      </EmptyState>
    );
  }
  return (
    <div className="mt-3 overflow-auto r2 b b2">
      <table className="wf text-left tx">
        <caption className="sr-only">群与抽屉白名单矩阵</caption>
        <thead className="bg-slate-50 c6">
          <tr>
            <th className="px-3 y2 fm">群 / 通道</th>
            {drawers.map((drawer) => (
              <th key={drawer.id} className="px-3 y2 fm">
                <span className="block">{drawer.name}</span>
                <span className="t0 c5">{drawerTypeLabel(drawer.drawer_type)}</span>
              </th>
            ))}
            <th className="px-3 y2 fm">唯一主播报者</th>
            <th className="px-3 y2 fm">响应角色</th>
            <th className="px-3 y2 fm">接力上限</th>
            <th className="px-3 y2 fm">状态</th>
          </tr>
        </thead>
        <tbody className="dv ds1">
          {bindings.map((binding) => (
            <tr key={binding.id}>
              <td className="px-3 y2">
                <div className="fm c9">{binding.display_name}</div>
                <div className="t1 c5">
                  {platformLabel(binding.platform)} · {binding.external_chat_id}
                </div>
              </td>
              {drawers.map((drawer) => {
                const bound = binding.bound_drawer_ids_json.includes(drawer.id);
                return (
                  <td
                    key={drawer.id}
                    className={cn("px-3 y2 tcc f6", bound ? "text-emerald-700" : "c4")}
                    aria-label={`${binding.display_name} / ${drawer.name}：${bound ? "已绑定" : "未绑定"}`}
                  >
                    {bound ? "✓" : "—"}
                  </td>
                );
              })}
              <td className="px-3 y2">{mountDisplayName(mounts, binding.primary_broadcaster_mount_id)}</td>
              <td className="px-3 y2">{responderNames(mounts, binding.responder_mount_ids_json)}</td>
              <td className="px-3 y2 tabular-nums">{binding.max_agent_hops}</td>
              <td className="px-3 y2">
                <Badge tone={binding.enabled ? "green" : "gray"}>{binding.enabled ? "启用中" : "已停用"}</Badge>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export interface StewardCenterViewProps {
  data: StewardData;
  tab: CenterTab;
  onTabChange: (tab: CenterTab) => void;
  busy: string | null;
  onOpenAuthorization?: () => void;
  onRefresh: () => void;
  refreshing?: boolean;
  personaDraft: PersonaDraft;
  onPersonaDraftChange: (draft: PersonaDraft) => void;
  onCreatePersona: (e: React.FormEvent) => void;
  onOpenCreateMount: () => void;
  onOpenEditMount: (mount: StewardMount) => void;
  onExportMount: (mount: StewardMount) => void;
  onRequestDisableMount: (mount: StewardMount) => void;
  onOpenCreateBinding: () => void;
  onOpenEditBinding: (binding: ChannelBinding) => void;
  onRequestDisableBinding: (binding: ChannelBinding) => void;
  lastExport?: ExportSummary | null;
}

export function StewardCenterView({
  data,
  tab,
  onTabChange,
  busy,
  onOpenAuthorization,
  onRefresh,
  refreshing,
  personaDraft,
  onPersonaDraftChange,
  onCreatePersona,
  onOpenCreateMount,
  onOpenEditMount,
  onExportMount,
  onRequestDisableMount,
  onOpenCreateBinding,
  onOpenEditBinding,
  onRequestDisableBinding,
  lastExport,
}: StewardCenterViewProps) {
  const { personas, tokens, scopes, mounts, bindings, drawers } = data;
  return (
    <>
      <Card className="p-5">
        <div className="f fw is jb gap-4">
          <div>
            <h2 className="f ic g2 text-lg f7 c9">
              <Plug className="h-5 w-5 cb" /> 管家挂载与通道中心
            </h2>
            <p className="m1 tm c6">
              统一登记组织角色、Hermes / Muse 等 org_group 外部管家挂载，并配置群 ↔ 抽屉白名单矩阵。挂载默认停用、不授予任何能力范围、不允许归档；实际权限还须在
              Web 授权台逐项勾选确认。
            </p>
          </div>
          <div className="f fw ic g2">
            {onOpenAuthorization && (
              <Button
                variant="primary"
                size="md"
                icon={<KeyRound className="h3 w3" />}
                onClick={onOpenAuthorization}
              >
                前往 Web 授权台
              </Button>
            )}
            <Button
              variant="outline"
              size="md"
              icon={<RefreshCw className={cn("h3 w3", refreshing && "animate-spin")} />}
              onClick={onRefresh}
              disabled={refreshing}
            >
              刷新
            </Button>
          </div>
        </div>
      </Card>

      <StewardTabs tab={tab} onTabChange={onTabChange} />

      {tab === "roles_mounts" && (
        <div
          id="steward-panel-roles_mounts"
          role="tabpanel"
          aria-labelledby="steward-tab-roles_mounts"
          className="v5"
        >
          <Card className="p-5">
            <div className="f ic jb g2">
              <div>
                <h3 className="f ic g2 f7 c9">
                  <Users className="hx wx cb" /> 组织角色库
                </h3>
                <p className="tx c5">仅展示 owner_scope=org_shared 的组织共享角色；个人角色不在本页管理。</p>
              </div>
            </div>
            {personas.length === 0 ? (
              <EmptyState icon={Users}>
                <p className="tm">暂无组织角色，请在下方登记第一个组织共享角色。</p>
              </EmptyState>
            ) : (
              <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
                {personas.map((persona) => (
                  <div key={persona.id} className="r2 b b2 p-3">
                    <div className="f fw ic g2">
                      <span className="fm c9">{persona.name}</span>
                      <Badge tone="indigo">{rolePresetLabel(persona.role_preset)}</Badge>
                      <Badge tone="gray">org_shared</Badge>
                    </div>
                    <div className="m1 tx c5">
                      {persona.system_prompt ? persona.system_prompt : "未填写人设 Prompt"}
                    </div>
                  </div>
                ))}
              </div>
            )}
            <form onSubmit={onCreatePersona} className="mt-4 border-t b1 pt-4 space-y-3">
              <h4 className="f6 c9">登记组织角色</h4>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Field label="角色名称">
                  <Input
                    aria-label="组织角色名称"
                    value={personaDraft.name}
                    onChange={(e) => onPersonaDraftChange({ ...personaDraft, name: e.target.value })}
                    placeholder="例如：产品经理"
                    maxLength={120}
                    disabled={busy === "persona"}
                  />
                </Field>
                <Field label="角色预设 role_preset">
                  <Select
                    aria-label="角色预设"
                    value={personaDraft.role_preset}
                    onChange={(e) =>
                      onPersonaDraftChange({ ...personaDraft, role_preset: e.target.value as PersonaDraft["role_preset"] })
                    }
                    disabled={busy === "persona"}
                  >
                    {ROLE_PRESET_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </Select>
                </Field>
                <Field label="人设 Prompt（可选）">
                  <Textarea
                    aria-label="人设 Prompt"
                    rows={2}
                    value={personaDraft.system_prompt}
                    onChange={(e) => onPersonaDraftChange({ ...personaDraft, system_prompt: e.target.value })}
                    placeholder="描述该角色的职责与人设"
                    disabled={busy === "persona"}
                  />
                </Field>
              </div>
              <Button type="submit" variant="dark" loading={busy === "persona"}>
                登记组织角色
              </Button>
            </form>
          </Card>

          <Card className="p-5">
            <div className="f fw ic jb g2">
              <div>
                <h3 className="f ic g2 f7 c9">
                  <Bot className="hx wx cb" /> 管家挂载
                </h3>
                <p className="tx c5">
                  Phase 1 仅管理 org_group 挂载与本人专用 Token；导出配置包通过环境变量 {DRAWER_AGENT_TOKEN_ENV} 引用 Token，不保存或展示原始 Token。
                </p>
              </div>
              <Button variant="primary" icon={<Plus className="h3 w3" />} onClick={onOpenCreateMount} disabled={busy !== null}>
                登记管家挂载
              </Button>
            </div>
            {mounts.length === 0 ? (
              <EmptyState icon={Bot}>
                <p className="tm">暂无管家挂载，点击右上角「登记管家挂载」创建（默认停用、无授权）。</p>
              </EmptyState>
            ) : (
              <div className="mt-3 space-y-3">
                {mounts.map((mount) => {
                  const exportable = isExportableRuntime(mount.runtime_type);
                  const exportBusy = busy === `export-${mount.id}`;
                  return (
                    <div key={mount.id} className="r3 b b2 p-4">
                      <div className="f fw ic jb g2">
                        <div className="f fw ic g2">
                          <span className="f6 c9">{mount.name}</span>
                          <Badge tone={mount.status === "active" ? "green" : "gray"}>
                            {mount.status === "active" ? "启用中" : "已停用"}
                          </Badge>
                          <Badge tone="indigo">{runtimeLabel(mount.runtime_type)}</Badge>
                          <Badge tone="blue">{mountScopeLabel(mount.mount_scope)}</Badge>
                        </div>
                        <div className="f fw ic g2">
                          <Button
                            variant="outline"
                            size="xs"
                            onClick={() => onOpenEditMount(mount)}
                            disabled={busy !== null}
                          >
                            编辑
                          </Button>
                          <Button
                            variant="outline"
                            size="xs"
                            icon={<Download className="hy wy" />}
                            loading={exportBusy}
                            disabled={!exportable || (busy !== null && !exportBusy)}
                            title={exportable ? "导出该挂载的 Hermes / Muse 配置包 JSON" : "仅 Hermes / Muse 管家支持导出配置包"}
                            onClick={() => onExportMount(mount)}
                          >
                            {exportBusy ? "导出中…" : "导出配置包"}
                          </Button>
                          {mount.status === "active" && (
                            <Button
                              variant="danger-outline"
                              size="xs"
                              icon={<Trash2 className="hy wy" />}
                              onClick={() => onRequestDisableMount(mount)}
                              disabled={busy !== null}
                            >
                              停用
                            </Button>
                          )}
                        </div>
                      </div>
                      <div className="m2 f fw ic gap-x-2 gap-y-1 tx c6">
                        <span>绑定角色：{personaName(personas, mount.persona_id)}</span>
                        <span>·</span>
                        <span>专用 Token：{tokenName(tokens, mount.service_agent_token_id)}（不展示密钥）</span>
                        <span>·</span>
                        <span className="f ic g1">
                          <Activity className="hy wy c5" /> 最近心跳：{formatHeartbeat(mount.last_heartbeat_at)}
                        </span>
                      </div>
                      <div className="m1 f fw ic gap-1 tx">
                        <span className="c5">授权范围：</span>
                        {mount.allowed_scopes_json.length === 0 ? (
                          <Badge tone="gray">未授权任何 Capability Scope</Badge>
                        ) : (
                          mount.allowed_scopes_json.map((scopeKey) => (
                            <Badge key={scopeKey} tone="blue">
                              {scopeLabel(scopes, scopeKey)}
                            </Badge>
                          ))
                        )}
                      </div>
                      <div className="m1 f fw ic gap-1 tx">
                        <span className="c5">扩展槽位：</span>
                        {mount.allowed_extension_slots_json.length === 0 ? (
                          <Badge tone="gray">无高阶槽位</Badge>
                        ) : (
                          mount.allowed_extension_slots_json.map((slot) => (
                            <Badge key={slot} tone="purple">
                              {slot}
                            </Badge>
                          ))
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            <div className="mt-3 r2 b border-amber-200 ba50 px-3 y2 tx text-amber-800">
              环境变量提示：导出后在运行环境中设置 <code className="fm">{DRAWER_AGENT_TOKEN_ENV}</code>（取自该挂载的专用 Agent Token，仅在签发时由 Web 授权台展示一次）。
            </div>
          </Card>

          {lastExport && (
            <Card className="ui-fade-in p-4" role="status">
              <div className="f fw ic g2 tm c9">
                <ShieldCheck className="hx wx text-emerald-600" />
                已导出配置包：<span className="fm">{lastExport.filename}</span>
                <span className="c5">（文件：{lastExport.fileNames.join("、") || "无"}）</span>
              </div>
              <p className="m1 tx c5">{lastExport.envHint}</p>
            </Card>
          )}
        </div>
      )}

      {tab === "bindings" && (
        <div id="steward-panel-bindings" role="tabpanel" aria-labelledby="steward-tab-bindings" className="v5">
          <Card className="p-5">
            <div className="f fw ic jb g2">
              <div>
                <h3 className="f ic g2 f7 c9">
                  <Link2 className="hx wx cb" /> 群 ↔ 抽屉白名单矩阵
                </h3>
                <p className="tx c5">
                  每个群严格限定可访问抽屉白名单；主动播报只由唯一主播报者发送，响应角色可多个，接力上限 {DEFAULT_MAX_AGENT_HOPS}（1–8 可调）。
                </p>
              </div>
              <Button
                variant="primary"
                icon={<Plus className="h3 w3" />}
                onClick={onOpenCreateBinding}
                disabled={busy !== null}
              >
                新增群绑定
              </Button>
            </div>
            {drawers.length === 0 && bindings.length > 0 && (
              <p className="m2 tx c5">当前没有可绑定抽屉（个人、仅可发现及无权授权的协同抽屉已排除）。</p>
            )}
            <BindingMatrix bindings={bindings} drawers={drawers} mounts={mounts} />
          </Card>

          {bindings.length > 0 && (
            <Card className="p-5">
              <h3 className="f7 c9">群绑定配置明细</h3>
              <div className="mt-3 space-y-3">
                {bindings.map((binding) => (
                  <div key={binding.id} className="r3 b b2 p-4">
                    <div className="f fw ic jb g2">
                      <div className="f fw ic g2">
                        <span className="f6 c9">{binding.display_name}</span>
                        <Badge tone="sky">{platformLabel(binding.platform)}</Badge>
                        <Badge tone={binding.enabled ? "green" : "gray"}>
                          {binding.enabled ? "启用中" : "已停用"}
                        </Badge>
                        <code className="rd s1 p1 t1 c6">{binding.external_chat_id}</code>
                      </div>
                      <div className="f fw ic g2">
                        <Button
                          variant="outline"
                          size="xs"
                          onClick={() => onOpenEditBinding(binding)}
                          disabled={busy !== null}
                        >
                          编辑
                        </Button>
                        {binding.enabled && (
                          <Button
                            variant="danger-outline"
                            size="xs"
                            icon={<Trash2 className="hy wy" />}
                            onClick={() => onRequestDisableBinding(binding)}
                            disabled={busy !== null}
                          >
                            停用
                          </Button>
                        )}
                      </div>
                    </div>
                    <div className="m2 f fw ic gap-1 tx">
                      <span className="c5">抽屉白名单：</span>
                      {binding.bound_drawer_ids_json.length === 0 ? (
                        <Badge tone="gray">未绑定抽屉</Badge>
                      ) : (
                        binding.bound_drawer_ids_json.map((drawerId) => {
                          const drawer = drawers.find((item) => item.id === drawerId);
                          return (
                            <Badge key={drawerId} tone={drawer?.drawer_type === "collab" ? "purple" : "blue"}>
                              {drawer ? drawer.name : "未知/不可绑定抽屉"}
                            </Badge>
                          );
                        })
                      )}
                    </div>
                    <div className="m1 f fw ic gap-x-3 gap-y-1 tx c6">
                      <span>唯一主播报者：{mountDisplayName(mounts, binding.primary_broadcaster_mount_id)}</span>
                      <span>响应角色：{responderNames(mounts, binding.responder_mount_ids_json)}</span>
                      <span>接力上限：{binding.max_agent_hops}</span>
                      <span>实时播报：{binding.realtime_broadcast_enabled ? "开启" : "关闭"}</span>
                      <span>定时简报：{binding.cron_digest_expr || "未设置"}</span>
                      <span>归档：{binding.allow_ingest_files ? "允许" : "关闭"}</span>
                      <span>归属：{binding.owner_mode === "external_steward" ? "外部管家" : "自研运行时"}</span>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      )}
    </>
  );
}

export function StewardCenter({ token, currentUserId, onOpenAuthorization }: StewardCenterProps) {
  const toast = useToast();
  const [status, setStatus] = useState<"loading" | "ready" | "forbidden" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<StewardData>(() => emptyStewardData());
  const [refreshing, setRefreshing] = useState(false);
  const [tab, setTab] = useState<CenterTab>("roles_mounts");
  const [busy, setBusy] = useState<string | null>(null);
  const [personaDraft, setPersonaDraft] = useState<PersonaDraft>(() => createDefaultPersonaDraft());
  const [mountEditor, setMountEditor] = useState<{ editingId: string | null; draft: MountDraft } | null>(null);
  const [bindingEditor, setBindingEditor] = useState<{ editingId: string | null; draft: BindingDraft } | null>(null);
  const [confirmDisable, setConfirmDisable] = useState<{
    kind: "mount" | "binding";
    id: string;
    name: string;
  } | null>(null);
  const [lastExport, setLastExport] = useState<ExportSummary | null>(null);

  const applyLoadOutcome = (
    outcome: Awaited<ReturnType<typeof loadStewardData>>,
    initial: boolean
  ) => {
    if (outcome.ok) {
      setData(outcome.data);
      setError(null);
      setStatus("ready");
      return;
    }
    if (outcome.forbidden) {
      setData(emptyStewardData());
      setError(outcome.error);
      setStatus("forbidden");
      return;
    }
    if (initial) {
      setError(outcome.error);
      setStatus("error");
    } else {
      toast.error(outcome.error || "刷新管家挂载与通道中心失败");
    }
  };

  useEffect(() => {
    let active = true;
    (async () => {
      setStatus("loading");
      const outcome = await loadStewardData(api, token, currentUserId);
      if (!active) return;
      applyLoadOutcome(outcome, true);
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, currentUserId]);

  const handleRefresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      const outcome = await loadStewardData(api, token, currentUserId);
      applyLoadOutcome(outcome, status !== "ready");
    } finally {
      setRefreshing(false);
    }
  };

  const runMutation = async (
    key: string,
    action: () => Promise<MutationOutcome>,
    onSuccess: () => void
  ) => {
    if (busy) return;
    setBusy(key);
    try {
      const outcome = await action();
      if (outcome.ok) {
        if (outcome.data) setData(outcome.data);
        setError(null);
        setStatus("ready");
        onSuccess();
      } else {
        if (outcome.forbidden) {
          setError(outcome.error);
          setStatus("forbidden");
        }
        toast.error(outcome.error || "操作失败，请稍后重试");
      }
    } catch (err) {
      toast.error((err as Error)?.message || "操作失败，请稍后重试");
    } finally {
      setBusy(null);
    }
  };

  const handleCreatePersona = (e: React.FormEvent) => {
    e.preventDefault();
    void runMutation(
      "persona",
      () => createPersonaAndReload(api, token, personaDraft, currentUserId),
      () => {
        setPersonaDraft(createDefaultPersonaDraft());
        toast.success("已登记组织共享角色");
      }
    );
  };

  const openCreateMount = () => {
    setMountEditor({ editingId: null, draft: createDefaultMountDraft() });
  };

  const openEditMount = (mount: StewardMount) => {
    setMountEditor({ editingId: mount.id, draft: draftFromMount(mount) });
  };

  const closeMountEditor = () => {
    if (busy) return;
    setMountEditor(null);
  };

  const updateMountDraft = (patch: Partial<MountDraft>) => {
    setMountEditor((prev) => (prev ? { ...prev, draft: { ...prev.draft, ...patch } } : prev));
  };

  const handleSaveMount = (e: React.FormEvent) => {
    e.preventDefault();
    if (!mountEditor) return;
    const { editingId, draft } = mountEditor;
    void runMutation(
      editingId ? `mount-${editingId}` : "mount-create",
      () =>
        saveMountAndReload(api, token, draft, editingId, currentUserId, {
          personas: data.personas,
          tokens: data.tokens,
          allowExistingToken: Boolean(editingId),
        }),
      () => {
        setMountEditor(null);
        toast.success(editingId ? "已保存管家挂载修改" : "已登记管家挂载（默认按所选状态保存）");
      }
    );
  };

  const handleExportMount = async (mount: StewardMount) => {
    if (busy) return;
    const key = `export-${mount.id}`;
    setBusy(key);
    try {
      const result = await exportMountPackage(api, token, mount);
      triggerBrowserDownload(result.filename, result.jsonText);
      setLastExport({ filename: result.filename, fileNames: result.fileNames, envHint: result.envHint });
      toast.success(`已导出配置包 ${result.filename}，请在环境中设置 ${DRAWER_AGENT_TOKEN_ENV}`);
    } catch (err) {
      toast.error((err as Error)?.message || "导出配置包失败");
    } finally {
      setBusy(null);
    }
  };

  const openCreateBinding = () => {
    setBindingEditor({ editingId: null, draft: createDefaultBindingDraft() });
  };

  const openEditBinding = (binding: ChannelBinding) => {
    setBindingEditor({ editingId: binding.id, draft: draftFromBinding(binding) });
  };

  const closeBindingEditor = () => {
    if (busy) return;
    setBindingEditor(null);
  };

  const updateBindingDraft = (patch: Partial<BindingDraft>) => {
    setBindingEditor((prev) => (prev ? { ...prev, draft: { ...prev.draft, ...patch } } : prev));
  };

  const handleSaveBinding = (e: React.FormEvent) => {
    e.preventDefault();
    if (!bindingEditor) return;
    const { editingId, draft } = bindingEditor;
    void runMutation(
      editingId ? `binding-${editingId}` : "binding-create",
      () =>
        saveBindingAndReload(api, token, draft, editingId, currentUserId, {
          drawers: data.drawers,
          mounts: data.mounts.filter((mount) => mount.mount_scope === "org_group"),
        }),
      () => {
        setBindingEditor(null);
        toast.success(editingId ? "已保存群绑定修改" : "已新增群绑定（默认按所选状态保存）");
      }
    );
  };

  const requestDisableMount = (mount: StewardMount) => {
    setConfirmDisable({ kind: "mount", id: mount.id, name: mount.name });
  };

  const requestDisableBinding = (binding: ChannelBinding) => {
    setConfirmDisable({ kind: "binding", id: binding.id, name: binding.display_name });
  };

  const confirmDisableAction = () => {
    if (!confirmDisable) return;
    const target = confirmDisable;
    const key = `disable-${target.kind}-${target.id}`;
    void runMutation(
      key,
      () =>
        target.kind === "mount"
          ? disableMountAndReload(api, token, target.id, currentUserId)
          : disableBindingAndReload(api, token, target.id, currentUserId),
      () => {
        setConfirmDisable(null);
        toast.success(
          target.kind === "mount" ? `已停用管家挂载【${target.name}】` : `已停用群绑定【${target.name}】`
        );
      }
    );
  };

  if (status === "loading") return <StewardStatusNotice kind="loading" />;
  if (status === "forbidden") {
    return <StewardStatusNotice kind="forbidden" message={error} onRetry={() => void handleRefresh()} />;
  }
  if (status === "error") {
    return <StewardStatusNotice kind="error" message={error} onRetry={() => void handleRefresh()} />;
  }

  return (
    <div className="ui-fade-in v5">
      <StewardCenterView
        data={data}
        tab={tab}
        onTabChange={setTab}
        busy={busy}
        onOpenAuthorization={onOpenAuthorization}
        onRefresh={() => void handleRefresh()}
        refreshing={refreshing}
        personaDraft={personaDraft}
        onPersonaDraftChange={setPersonaDraft}
        onCreatePersona={handleCreatePersona}
        onOpenCreateMount={openCreateMount}
        onOpenEditMount={openEditMount}
        onExportMount={(mount) => void handleExportMount(mount)}
        onRequestDisableMount={requestDisableMount}
        onOpenCreateBinding={openCreateBinding}
        onOpenEditBinding={openEditBinding}
        onRequestDisableBinding={requestDisableBinding}
        lastExport={lastExport}
      />
      {mountEditor && (
        <MountEditorModal
          key={mountEditor.editingId || "new-mount"}
          editingId={mountEditor.editingId}
          draft={mountEditor.draft}
          personas={data.personas}
          tokens={data.tokens}
          scopes={data.scopes}
          busy={busy !== null}
          onChange={updateMountDraft}
          onSubmit={handleSaveMount}
          onClose={closeMountEditor}
          onOpenAuthorization={onOpenAuthorization}
        />
      )}
      {bindingEditor && (
        <BindingEditorModal
          key={bindingEditor.editingId || "new-binding"}
          editingId={bindingEditor.editingId}
          draft={bindingEditor.draft}
          drawers={data.drawers}
          mounts={data.mounts}
          busy={busy !== null}
          onChange={updateBindingDraft}
          onSubmit={handleSaveBinding}
          onClose={closeBindingEditor}
        />
      )}
      {confirmDisable && (
        <Modal
          label="确认停用"
          className="max-w-sm r4 bw p-6"
          onClose={() => {
            if (!busy) setConfirmDisable(null);
          }}
        >
          <div className="f is g3">
            <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div>
              <h4 className="f7 c9">停用【{confirmDisable.name}】？</h4>
              <p className="m1 tx lr c5">
                {confirmDisable.kind === "mount"
                  ? "停用后该管家挂载立即失效，其专用 Token 的挂载调用会被拒绝；群绑定关系保留。"
                  : "停用后该群通道立即停止响应与播报；白名单与角色配置保留，可稍后编辑重新启用。"}
              </p>
            </div>
          </div>
          <div className="mt-5 f justify-end g2">
            <Button variant="outline" disabled={busy !== null} onClick={() => setConfirmDisable(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={busy === `disable-${confirmDisable.kind}-${confirmDisable.id}`}
              onClick={() => void confirmDisableAction()}
            >
              确认停用
            </Button>
          </div>
        </Modal>
      )}
    </div>
  );
}

