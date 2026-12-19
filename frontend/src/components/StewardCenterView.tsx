"use client";
import React, {
  useRef,
} from "react";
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
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  Textarea,
  cn,
} from "@/components/ui";
import type {
  AgentPersona,
  ChannelBinding,
  Drawer,
  StewardMount,
} from "@/lib/types";
import {
  DEFAULT_MAX_AGENT_HOPS,
  DRAWER_AGENT_TOKEN_ENV,
  ROLE_PRESET_OPTIONS,
  drawerTypeLabel,
  formatHeartbeat,
  isExportableRuntime,
  isPersonaDisabled,
  mountDisplayName,
  mountPersonaWarning,
  mountScopeLabel,
  nextTabForKey,
  personaName,
  personaStatusLabel,
  platformLabel,
  responderNames,
  rolePresetLabel,
  runtimeLabel,
  scopeLabel,
  tokenName,
  type CenterTab,
  type ExportSummary,
  type PersonaDraft,
  type StewardData,
} from "./stewardCenterLogic";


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
  const tabRefs = useRef<Record<CenterTab, HTMLButtonElement | null>>({
    roles_mounts: null,
    bindings: null,
    runtime: null,
  });
  const tabs: Array<{ key: CenterTab; label: string }> = [
    { key: "roles_mounts", label: "组织角色与管家挂载" },
    { key: "bindings", label: "群 ↔ 抽屉白名单矩阵" },
    { key: "runtime", label: "运行与投递日志" },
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
  personaEditingId?: string | null;
  onEditPersona?: (persona: AgentPersona) => void;
  onCancelPersonaEdit?: () => void;
  onTogglePersona?: (persona: AgentPersona) => void;
  onRequestDeletePersona?: (persona: AgentPersona) => void;
  onOpenCreateMount: () => void;
  onOpenEditMount: (mount: StewardMount) => void;
  onFeishu: (mount: StewardMount) => void;
  onExportMount: (mount: StewardMount) => void;
  onRequestDisableMount: (mount: StewardMount) => void;
  onOpenCreateBinding: () => void;
  onOpenEditBinding: (binding: ChannelBinding) => void;
  onRequestDisableBinding: (binding: ChannelBinding) => void;
  lastExport?: ExportSummary | null;
  runtimePanel?: React.ReactNode;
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
  personaEditingId,
  onEditPersona,
  onCancelPersonaEdit,
  onTogglePersona,
  onRequestDeletePersona,
  onOpenCreateMount,
  onOpenEditMount,
  onFeishu,
  onExportMount,
  onRequestDisableMount,
  onOpenCreateBinding,
  onOpenEditBinding,
  onRequestDisableBinding,
  lastExport,
  runtimePanel,
}: StewardCenterViewProps) {
  const { personas, tokens, scopes, mounts, bindings, drawers } = data;
  const editingPersona = personaEditingId
    ? personas.find((persona) => persona.id === personaEditingId) || null
    : null;
  const personaSaving = busy === "persona" || Boolean(editingPersona && busy === `persona-${editingPersona.id}`);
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
                  <Users className="hx wx cb" /> Agent 角色工坊 · 组织角色库
                </h3>
                <p className="tx c5">仅展示 owner_scope=org_shared 的组织共享角色；支持预设/自定义角色登记、编辑、启停与软删除，停用或删除后绑定挂载立即 Fail-Closed。个人角色不在本页管理。</p>
              </div>
            </div>
            {personas.length === 0 ? (
              <EmptyState icon={Users}>
                <p className="tm">暂无组织角色，请在下方登记第一个组织共享角色。</p>
              </EmptyState>
            ) : (
              <div className="mt-3 grid grid-cols-1 gap-2 md:grid-cols-2">
                {personas.map((persona) => {
                  const disabled = isPersonaDisabled(persona);
                  const toggleBusy = busy === `persona-toggle-${persona.id}`;
                  return (
                    <div key={persona.id} className={cn("r2 b b2 p-3", disabled && "opacity-70")}>
                      <div className="f fw ic jb g2">
                        <div className="f fw ic g2">
                          <span className="fm c9">{persona.name}</span>
                          <Badge tone={disabled ? "gray" : "green"}>
                            {personaStatusLabel(persona.status)}
                          </Badge>
                          <Badge tone="indigo">{rolePresetLabel(persona.role_preset)}</Badge>
                          <Badge tone="gray">org_shared</Badge>
                        </div>
                        <div className="f fw ic g1">
                          <Button
                            variant="outline"
                            size="xs"
                            onClick={() => onEditPersona?.(persona)}
                            disabled={busy !== null}
                            title="编辑该组织角色"
                          >
                            编辑
                          </Button>
                          <Button
                            variant={disabled ? "primary-soft" : "outline"}
                            size="xs"
                            loading={toggleBusy}
                            onClick={() => onTogglePersona?.(persona)}
                            disabled={busy !== null && !toggleBusy}
                          >
                            {disabled ? "启用" : "停用"}
                          </Button>
                          <Button
                            variant="danger-outline"
                            size="xs"
                            icon={<Trash2 className="hy wy" />}
                            onClick={() => onRequestDeletePersona?.(persona)}
                            disabled={busy !== null}
                          >
                            删除
                          </Button>
                        </div>
                      </div>
                      <div className="m1 tx c5">
                        {persona.system_prompt ? persona.system_prompt : "未填写人设 Prompt"}
                      </div>
                      {disabled && (
                        <p className="m1 tx text-amber-700">
                          已停用：绑定该角色的挂载已 Fail-Closed；启用后恢复。可先启用再编辑。
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
            <form onSubmit={onCreatePersona} className="mt-4 border-t b1 pt-4 space-y-3">
              <div className="f fw ic jb g2">
                <div>
                  <h4 className="f6 c9">{editingPersona ? "编辑组织角色" : "登记组织角色"}</h4>
                  {editingPersona && (
                    <p className="tx c5">
                      正在编辑【{editingPersona.name}】：PUT 全量替换会保留未在本表单展示的模型、技能与抽屉等既有字段。
                    </p>
                  )}
                </div>
                {editingPersona && (
                  <Button
                    type="button"
                    variant="outline"
                    size="xs"
                    onClick={onCancelPersonaEdit}
                    disabled={busy !== null}
                  >
                    取消编辑
                  </Button>
                )}
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Field label="角色名称">
                  <Input
                    aria-label="组织角色名称"
                    value={personaDraft.name}
                    onChange={(e) => onPersonaDraftChange({ ...personaDraft, name: e.target.value })}
                    placeholder="例如：产品经理"
                    maxLength={120}
                    disabled={busy !== null}
                  />
                </Field>
                <Field label="角色预设 role_preset">
                  <Select
                    aria-label="角色预设"
                    value={personaDraft.role_preset}
                    onChange={(e) =>
                      onPersonaDraftChange({ ...personaDraft, role_preset: e.target.value as PersonaDraft["role_preset"] })
                    }
                    disabled={busy !== null}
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
                    disabled={busy !== null}
                  />
                </Field>
              </div>
              <Button
                type="submit"
                variant="dark"
                loading={personaSaving}
                disabled={busy !== null && !personaSaving}
              >
                {editingPersona ? "保存角色修改" : "登记组织角色"}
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
                  当前仅管理公司共用挂载；导出配置包通过环境变量 {DRAWER_AGENT_TOKEN_ENV} 引用专用密钥，不保存或展示密钥原文。
                </p>
              </div>
              <Button variant="primary" icon={<Plus className="h3 w3" />} onClick={onOpenCreateMount} disabled={busy !== null}>
                新增助手挂载
              </Button>
            </div>
            {mounts.length === 0 ? (
              <EmptyState icon={Bot}>
                <p className="tm">暂无助手挂载，点击右上角「新增助手挂载」创建（默认停用、无授权）。</p>
              </EmptyState>
            ) : (
              <div className="mt-3 space-y-3">
                {mounts.map((mount) => {
                  const exportable = isExportableRuntime(mount.runtime_type);
                  const exportBusy = busy === `export-${mount.id}`;
                  const personaWarning = mountPersonaWarning(personas, mount.persona_id);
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
                          {mount.runtime_type === "hermes" && (
                            <Button variant="primary-soft" size="xs" icon={<Plug className="hy wy" />}
                              onClick={() => onFeishu(mount)} disabled={busy !== null}>
                              飞书群机器人
                            </Button>
                          )}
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
                        {personaWarning === "disabled" && (
                          <Badge tone="red">角色已停用 · 挂载 Fail-Closed</Badge>
                        )}
                        {personaWarning === "unknown" && (
                          <Badge tone="red">未知角色 · 挂载 Fail-Closed</Badge>
                        )}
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
                      <span>
                        主动播报：
                        {binding.allow_proactive_broadcast
                          ? binding.throttle_window_minutes === 0
                            ? "开启（即时发送）"
                            : `开启（每 ${binding.throttle_window_minutes} 分钟合并摘要）`
                          : "关闭（仅被 @ 回复）"}
                      </span>
                      <span>实时播报：{binding.realtime_broadcast_enabled ? "开启" : "关闭"}</span>
                      <span>归档：{binding.allow_ingest_files ? "允许" : "关闭"}</span>
                      <span>归属：{binding.owner_mode === "external_steward" ? "外部接入（Hermes / Muse）" : "公司内置助手"}</span>
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      )}

      {tab === "runtime" && (
        <div
          id="steward-panel-runtime"
          role="tabpanel"
          aria-labelledby="steward-tab-runtime"
          className="v5"
        >
          {runtimePanel}
        </div>
      )}
    </>
  );
}
