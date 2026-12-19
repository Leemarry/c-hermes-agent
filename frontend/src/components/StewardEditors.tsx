"use client";
import React, {
  useState,
} from "react";
import {
  Badge,
  Button,
  CloseButton,
  Field,
  Input,
  Modal,
  Select,
  cn,
} from "@/components/ui";
import type {
  AgentPersona,
  AgentScope,
  AgentTokenInfo,
  Drawer,
  StewardMount,
} from "@/lib/types";
import {
  GROUP_PLATFORM_OPTIONS,
  OVERFLOW_POLICY_OPTIONS,
  RUNTIME_OPTIONS,
  STEWARD_SCOPES,
  THROTTLE_WINDOW_OPTIONS,
  drawerTypeLabel,
  isPersonaDisabled,
  matchesOwner,
  parseSlotList,
  rolePresetLabel,
  runtimeLabel,
  scopeLabel,
  toggleId,
  type BindingDraft,
  type MountDraft,
} from "./stewardCenterLogic";


const RISK_LABEL: Record<string, string> = { low: "低风险", medium: "中风险", high: "高风险", critical: "极高危" };
const RISK_TONE: Record<string, string> = { low: "green", medium: "blue", high: "amber", critical: "red" };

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
  const selectedPersona = personas.find((persona) => persona.id === draft.persona_id);
  const selectedPersonaDisabled = Boolean(selectedPersona && isPersonaDisabled(selectedPersona));
  return (
    <Modal
      label={editingId ? "编辑助手挂载" : "新增助手挂载"}
      className="max-h-[90vh] max-w-2xl oa r4 bw p-6"
      onClose={onClose}
    >
      <form onSubmit={onSubmit} className="space-y-4">
        <div className="f ic jb">
          <div>
            <h3 className="text-lg f7 c9">{editingId ? "编辑助手挂载" : "新增助手挂载"}</h3>
            <p className="tx c5">当前仅管理公司共用挂载；新增默认停用、不授予任何权限，需在网页显式确认后才生效。</p>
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
          <Field label="运行类型">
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
          <Badge tone="blue">公司共用挂载</Badge>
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
              {personas.map((persona) => {
                const disabled = isPersonaDisabled(persona);
                return (
                  <option key={persona.id} value={persona.id} disabled={disabled}>
                    {persona.name}（{rolePresetLabel(persona.role_preset)}）
                    {disabled ? " · 已停用，不可绑定" : ""}
                  </option>
                );
              })}
            </Select>
            {selectedPersonaDisabled && (
              <p className="m1 tx text-red-600" role="alert">
                当前绑定角色已停用，挂载将 Fail-Closed 且无法保存；请改选启用中的组织共享角色。
              </p>
            )}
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
          <span className="ui-label">允许使用的能力范围（默认全部不勾选）</span>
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
        <Field label="扩展能力槽位（默认留空关闭）">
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
  const orgMounts = mounts.filter((m) => m.mount_scope === "org_group" && matchesOwner(draft.owner_mode, m.runtime_type));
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
            <p className="tx c5">只允许读取勾选的公共/部门/协同抽屉，绝不读取任何人的个人抽屉；新增默认停用、关闭实时播报与文件归档。</p>
          </div>
          <CloseButton onClick={onClose} disabled={busy} />
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Field label="平台">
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
          <Field label="群名称">
            <Input
              aria-label="群名称"
              value={draft.display_name}
              onChange={(e) => onChange({ display_name: e.target.value })}
              placeholder="例如：核心客户群"
              maxLength={120}
              disabled={busy}
            />
          </Field>
          <Field label="群 ID（飞书里形如 oc_xxx）">
            <Input
              aria-label="群外部 ID"
              value={draft.external_chat_id}
              onChange={(e) => onChange({ external_chat_id: e.target.value })}
              placeholder="从飞书机器人弹窗直接复制群 ID"
              maxLength={255}
              disabled={busy}
            />
          </Field>
        </div>
        <div>
          <span className="ui-label">允许群里查阅的抽屉（白名单，仅列出公共/部门/协同抽屉）</span>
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
          <Field label="唯一主播报者（发主动通知的助手，单选）">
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
          <Field label="多助手接力次数上限（1–8，默认 2）">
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
          <span className="ui-label">允许在该群回复的助手（可多选，@ 谁谁答、不抢答）</span>
          {orgMounts.length === 0 ? (
            <p className="m1 tm c5">暂无可用的公司共用助手，请先在「组织角色与助手挂载」中登记。</p>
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
        <div className="r2 b b2 p-3 space-y-3">
          <div className="f fw ic jb g2">
            <div>
              <span className="ui-label">群播报节奏（防刷屏）</span>
              <p className="tx c5">打开后 AI 才能在本群主动发消息；中枢出口按窗口合并成 1 条摘要，不会刷屏。</p>
            </div>
            <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tm c7">
              <input
                type="checkbox"
                checked={draft.allow_proactive_broadcast}
                onChange={(e) => onChange({ allow_proactive_broadcast: e.target.checked })}
                disabled={busy}
              />
              允许 AI 在本群主动播报
            </label>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label="冷却合并窗口">
              <Select
                aria-label="冷却合并窗口"
                value={String(draft.throttle_window_minutes)}
                onChange={(e) => onChange({ throttle_window_minutes: Number(e.target.value) })}
                disabled={busy}
              >
                {THROTTLE_WINDOW_OPTIONS.map((minutes) => (
                  <option key={minutes} value={minutes}>
                    {minutes === 0 ? "0 分钟（即时发送）" : `${minutes} 分钟`}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="窗口内超出时的处理">
              <Select
                aria-label="超出处理策略"
                value={draft.overflow_policy}
                onChange={(e) => onChange({ overflow_policy: e.target.value as BindingDraft["overflow_policy"] })}
                disabled={busy}
              >
                {OVERFLOW_POLICY_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="f cp ic g2 tm c7">
                <input
                  type="checkbox"
                  checked={Boolean(draft.quiet_hours_json?.enabled)}
                  onChange={(e) =>
                    onChange({
                      quiet_hours_json: e.target.checked
                        ? {
                            enabled: true,
                            start: draft.quiet_hours_json?.start || "22:00",
                            end: draft.quiet_hours_json?.end || "08:00",
                          }
                        : null,
                    })
                  }
                  disabled={busy}
                />
                开启静音时段（非紧急攒到结束后合并发）
              </label>
              {draft.quiet_hours_json?.enabled && (
                <div className="m2 f ic g2">
                  <Input
                    aria-label="静音开始时间"
                    value={draft.quiet_hours_json.start}
                    onChange={(e) =>
                      onChange({
                        quiet_hours_json: {
                          ...draft.quiet_hours_json!,
                          start: e.target.value,
                        },
                      })
                    }
                    placeholder="22:00"
                    maxLength={5}
                    disabled={busy}
                  />
                  <span className="tx c5">至</span>
                  <Input
                    aria-label="静音结束时间"
                    value={draft.quiet_hours_json.end}
                    onChange={(e) =>
                      onChange({
                        quiet_hours_json: {
                          ...draft.quiet_hours_json!,
                          end: e.target.value,
                        },
                      })
                    }
                    placeholder="08:00"
                    maxLength={5}
                    disabled={busy}
                  />
                </div>
              )}
              <p className="m1 t1 c5">按上海时间 UTC+8 计算，例如 22:00 至 08:00。</p>
            </div>
            <label className="f cp ic g2 r2 b b2 s50 px-3 y2 tm c7">
              <input
                type="checkbox"
                checked={draft.urgent_bypass}
                onChange={(e) => onChange({ urgent_bypass: e.target.checked })}
                disabled={busy}
              />
              紧急告警直发（穿透节流与静音时段）
            </label>
          </div>
        </div>
        <details className="r2 b b2 px-3 y2 tx c6">
          <summary className="cp fm c7">旧版兼容设置（一般无需填写）</summary>
          <div className="m2">
            <Field label="旧版定时简报 Cron 表达式">
              <Input
                aria-label="定时简报 Cron 表达式"
                value={draft.cron_digest_expr ?? ""}
                onChange={(e) => onChange({ cron_digest_expr: e.target.value === "" ? null : e.target.value })}
                placeholder="例如：0 9 * * 1-5（工作日早 9 点）"
                maxLength={120}
                disabled={busy}
              />
            </Field>
            <p className="m1 t1 c5">保留历史配置不丢失；新的群播报请使用上方主动播报与节流设置。</p>
          </div>
        </details>
        <Field label="消息通道归属">
          <Select
            aria-label="通道归属模式"
            value={draft.owner_mode}
            onChange={(e) => onChange({
              owner_mode: e.target.value as BindingDraft["owner_mode"],
              primary_broadcaster_mount_id: null,
              responder_mount_ids_json: [],
            })}
            disabled={busy}
          >
            <option value="external_steward">外部接入（Hermes / Muse）</option>
            <option value="self_runtime">公司内置助手（默认关闭独立通道服务）</option>
          </Select>
        </Field>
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
