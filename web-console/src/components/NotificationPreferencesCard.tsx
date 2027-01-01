"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Bell, BellOff, ChevronDown, RefreshCw, ShieldAlert, Trash2 } from "lucide-react";
import { Button, Card, Field, InfoTip, Input, Select, Skeleton, Switch, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { Drawer, NotificationPreferences, NotificationSubscriptionItem } from "@/lib/types";
import {
  createDefaultNotificationPreferences, createDefaultSubscriptionDraft, createNotificationSubscription,
  loadNotificationPreferences, removeNotificationSubscription, saveNotificationPreferences,
  subscriptionChannelsLabel, subscriptionCronLabel, subscriptionKeywordsLabel, subscriptionScopeLabel, type SubscriptionDraft,
} from "./notificationCenterLogic";
import { THROTTLE_WINDOW_OPTIONS } from "./stewardCenterLogic";

export interface NotificationPreferencesPanelProps {
  subscriptions: NotificationSubscriptionItem[]; drawers: Drawer[]; loading: boolean; error: string | null; busy: string | null; forbidden?: boolean;
  draft: SubscriptionDraft; onDraftChange: (next: SubscriptionDraft) => void; onSubmit: () => void; onRefresh: () => void; onDelete: (id: string) => void;
  preferences?: NotificationPreferences; onPreferencesChange?: (next: NotificationPreferences) => void; onSavePreferences?: () => void;
  preferencesBusy?: boolean; preferencesError?: string | null;
  /** 统一保存：一次保存开关偏好和（填写了内容时的）订阅。 */
  onSaveAll?: () => void;
}
const DIGEST_PRESETS = [
  { value: "", label: "不定时（仅手动或实时提醒）" },
  { value: "0 9 * * *", label: "每天 9:00" },
  { value: "0 9 * * 1-5", label: "工作日 9:00" },
  { value: "0 9 * * 1", label: "每周一 9:00" },
  { value: "0 18 * * 1-5", label: "工作日 18:00" },
] as const;

function ToggleRow({ title, description, checked, disabled, onChange, children }: {
  title: string; description?: string; checked: boolean; disabled: boolean; onChange: (next: boolean) => void; children?: React.ReactNode;
}) {
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <div className="min-w-0">
        <div className="flex items-center gap-1.5">
          <p className="whitespace-nowrap text-[13px] font-medium text-[#1d1d1f]">{title}</p>
          {description && <InfoTip label={description}>{description}</InfoTip>}
        </div>
        {children}
      </div>
      <Switch checked={checked} onChange={onChange} disabled={disabled} label={title} />
    </div>
  );
}

export function NotificationPreferencesPanel({
  subscriptions, drawers, loading, error, busy, forbidden = false, draft, onDraftChange, onSubmit, onRefresh, onDelete,
  preferences, onPreferencesChange, onSavePreferences, preferencesBusy = false, preferencesError = null, onSaveAll,
}: NotificationPreferencesPanelProps) {
  const denied = Boolean(forbidden);
  const disabled = loading || busy !== null || denied;
  const prefs = preferences ?? createDefaultNotificationPreferences();
  const quiet = prefs.quiet_hours_json;
  const prefsDisabled = disabled || preferencesBusy;
  const updatePrefs = (patch: Partial<NotificationPreferences>) => onPreferencesChange?.({ ...prefs, ...patch });
  const toggleMute = (id: string, next: boolean) =>
    updatePrefs({ muted_drawer_ids_json: next ? [...prefs.muted_drawer_ids_json, id] : prefs.muted_drawer_ids_json.filter((item) => item !== id) });
  const digestValue = DIGEST_PRESETS.some((preset) => preset.value === draft.digestCron.trim()) ? draft.digestCron.trim() : "__custom__";
  const saving = busy === "create" || preferencesBusy;
  const save = () => {
    if (onSaveAll) onSaveAll();
    else {
      onSavePreferences?.();
      onSubmit();
    }
  };
  return (
    <Card className="border-black/[0.06] p-4 shadow-none" aria-busy={loading || undefined}>
      <div className="flex items-start justify-between gap-3">
        <div>
          <h3 className="flex items-center gap-2 text-[15px] font-semibold tracking-tight text-[#111112]">
            <Bell className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 通知方式与定时简报
            <InfoTip label="简报只发给你自己，内容按你的权限实时生成。">简报只发给你自己，内容按你的权限实时生成。</InfoTip>
          </h3>
        </div>
        <Button variant="ghost" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} strokeWidth={1.75} />} onClick={onRefresh} disabled={loading || busy !== null}>
          刷新
        </Button>
      </div>

      {error && (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-red-50 px-3.5 py-2.5 text-xs text-red-700">
          <span className="flex items-center gap-2"><ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /><span>{denied ? `权限不足：${error}（通知订阅仅允许本人在 Web 工作台会话配置，AI Agent 凭证无权管理。）` : error}</span></span>
          <Button variant="outline" size="xs" icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={onRefresh}>重试</Button>
        </div>
      )}

      <div className="mt-2 divide-y divide-black/[0.05]">
        <ToggleRow title="普通变更提醒" description="抽屉更新、审批等普通动态" checked={prefs.receive_normal_events} disabled={prefsDisabled}
          onChange={(next) => updatePrefs({ receive_normal_events: next })} />
        <ToggleRow title="转发到我的外部助手" description="通过 SSE 把提醒推给你自己的外部工具" checked={prefs.forward_to_agent} disabled={prefsDisabled}
          onChange={(next) => updatePrefs({ forward_to_agent: next })} />
        <ToggleRow title="推送到飞书私聊" description="只推送给你已配对的飞书私聊" checked={prefs.forward_to_feishu_dm} disabled={prefsDisabled}
          onChange={(next) => updatePrefs({ forward_to_feishu_dm: next })}>
          {prefs.feishu_dm_paired === false && (
            <p className="mt-1 text-[11.5px] text-[#8e8e93]">请先在「我的助手 → 飞书机器人」用 6 位配对码认领私聊</p>
          )}
        </ToggleRow>
      </div>

      {preferencesError && (
        <div role="alert" className="mt-2 flex items-center gap-2 rounded-xl bg-red-50 px-3.5 py-2.5 text-xs text-red-700">
          <ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /><span>{preferencesError}</span>
        </div>
      )}

      <details className="group border-t border-black/[0.05]">
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 py-3 text-[13px] font-medium text-[#1d1d1f]">
          <span>免打扰、合并与抽屉静音</span>
          <ChevronDown className="h-4 w-4 text-[#8e8e93] transition group-open:rotate-180" strokeWidth={1.75} />
        </summary>
        <div className="space-y-3 pb-3">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Field label="合并提醒">
              <Select aria-label="合并窗口" value={String(prefs.throttle_window_minutes)} disabled={prefsDisabled}
                onChange={(event) => updatePrefs({ throttle_window_minutes: Number(event.target.value) })} className="ui-input-sm">
                {THROTTLE_WINDOW_OPTIONS.map((minutes) => (
                  <option key={minutes} value={minutes}>{minutes === 0 ? "即时提醒" : `每 ${minutes} 分钟合并`}</option>
                ))}
              </Select>
            </Field>
            <div className="flex items-start justify-between gap-3 rounded-lg bg-[#f5f5f7] px-3 py-2.5">
              <div>
                <p className="text-[13px] font-medium text-[#1d1d1f]">夜间免打扰</p>
                <p className="text-[11.5px] text-[#8e8e93]">上海时间</p>
              </div>
              <Switch checked={Boolean(quiet?.enabled)} disabled={prefsDisabled} label="夜间免打扰"
                onChange={(next) => updatePrefs({ quiet_hours_json: next ? { enabled: true, start: quiet?.start || "22:00", end: quiet?.end || "08:00" } : null })} />
            </div>
          </div>
          {quiet?.enabled && (
            <div className="flex items-center gap-2">
              <Input aria-label="静音开始时间" value={quiet.start} onChange={(event) => updatePrefs({ quiet_hours_json: { ...quiet, start: event.target.value } })} placeholder="22:00" maxLength={5} disabled={prefsDisabled} className="ui-input-sm w-28" />
              <span className="text-xs text-[#8e8e93]">至</span>
              <Input aria-label="静音结束时间" value={quiet.end} onChange={(event) => updatePrefs({ quiet_hours_json: { ...quiet, end: event.target.value } })} placeholder="08:00" maxLength={5} disabled={prefsDisabled} className="ui-input-sm w-28" />
            </div>
          )}
          <div>
            <p className="mb-1.5 text-[12px] font-medium text-[#6e6e73]">按抽屉静音（已静音 {prefs.muted_drawer_ids_json.length} 个）</p>
            {drawers.length === 0 ? (
              <p className="text-xs text-[#8e8e93]">暂无可静音的抽屉。</p>
            ) : (
              <div className="max-h-36 space-y-0.5 overflow-auto pr-1">
                {drawers.map((drawer) => {
                  const checked = prefs.muted_drawer_ids_json.includes(drawer.id);
                  return (
                    <div key={drawer.id} className={cn("flex items-center justify-between gap-3 rounded-lg px-2.5 py-1.5 text-xs", checked ? "bg-[#0071e3]/[0.06] text-[#0062c4]" : "text-[#3a3a3c]")}>
                      <span className="truncate">{drawer.name}</span>
                      <Switch size="sm" checked={checked} disabled={prefsDisabled} label={`静音 ${drawer.name}`} onChange={(next) => toggleMute(drawer.id, next)} />
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      </details>

      <div className="border-t border-black/[0.05] pt-4">
        <h4 className="text-[13px] font-semibold text-[#1d1d1f]">定时简报与关注范围</h4>
        <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <Field label="订阅范围">
            <Select aria-label="订阅范围" value={draft.drawerId} disabled={disabled} onChange={(event) => onDraftChange({ ...draft, drawerId: event.target.value })} className="ui-input-sm">
              <option value="">全部我有权访问的抽屉</option>
              {drawers.map((drawer) => <option key={drawer.id} value={drawer.id}>{drawer.name}</option>)}
            </Select>
          </Field>
          <Field label="定时汇总">
            <div className="space-y-1.5">
              <Select aria-label="常用定时频率" value={digestValue} disabled={disabled}
                onChange={(event) => { if (event.target.value !== "__custom__") onDraftChange({ ...draft, digestCron: event.target.value }); }} className="ui-input-sm">
                {DIGEST_PRESETS.map((preset) => <option key={preset.label} value={preset.value}>{preset.label}</option>)}
                <option value="__custom__">自定义时间…</option>
              </Select>
              {digestValue === "__custom__" && (
                <div className="space-y-1">
                  <Input aria-label="定时简报 Cron" value={draft.digestCron} onChange={(event) => onDraftChange({ ...draft, digestCron: event.target.value })} disabled={disabled} placeholder="0 9 * * 1-5" maxLength={64} className="ui-input-sm" />
                  <p className="text-[11px] text-[#8e8e93]">Cron 为五段格式（分 时 日 月 周，上海时间），例如工作日早 9 点：0 9 * * 1-5</p>
                </div>
              )}
            </div>
          </Field>
          <Field label="关注关键字（可选，用逗号分隔）" className="sm:col-span-2">
            <Input aria-label="关注关键字" value={draft.keywordsText} onChange={(event) => onDraftChange({ ...draft, keywordsText: event.target.value })} disabled={disabled} placeholder="例如：合同, 报价, 制度（留空表示不限）" className="ui-input-sm" />
          </Field>
        </div>

        <div className="mt-3">
          {loading && subscriptions.length === 0 ? (
            <div className="space-y-2"><Skeleton className="h-10 w-full rounded-lg" /><Skeleton className="h-10 w-full rounded-lg" /></div>
          ) : subscriptions.length === 0 ? (
            error ? null : (
              <div className="flex items-center justify-between gap-2 rounded-lg bg-[#f5f5f7] px-3 py-2 text-xs text-[#6e6e73]">
                <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><BellOff className="h-3.5 w-3.5" strokeWidth={1.75} aria-hidden="true" />暂无订阅</span>
                <InfoTip label="尚未配置个人通知订阅。选好范围和频率后，点击「保存设置」即可创建。">尚未配置个人通知订阅。选好范围和频率后，点击「保存设置」即可创建。</InfoTip>
              </div>
            )
          ) : (
            <div className="divide-y divide-black/[0.05]">
              {subscriptions.map((sub) => (
                <div key={sub.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <span className="font-medium text-[#111112]">{subscriptionScopeLabel(sub)}</span>
                      <span className="text-[#8e8e93]">· {subscriptionKeywordsLabel(sub.keywords_json)}</span>
                      <span className="text-[#8e8e93]">· {subscriptionCronLabel(sub.digest_cron)}</span>
                    </div>
                    <p className="mt-0.5 text-[11px] text-[#8e8e93]">{subscriptionChannelsLabel(sub.channels_json)} · {sub.is_enabled ? "启用中" : "已停用"}</p>
                  </div>
                  <Button variant="ghost" size="xs" className="text-red-500 hover:bg-red-50 hover:text-red-700" icon={<Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={busy === `del-${sub.id}`} disabled={busy !== null || denied} onClick={() => onDelete(sub.id)}>删除</Button>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="sticky bottom-0 z-10 -mx-4 mt-3 flex flex-wrap items-center justify-end gap-2 border-t border-black/[0.05] bg-white px-4 pb-1 pt-3 sm:static sm:mx-0 sm:px-0 sm:pb-0">
          <InfoTip label="偏好仅对本人生效；AI 凭证无权修改。">偏好仅对本人生效；AI 凭证无权修改。</InfoTip>
          <Button type="button" variant="primary" size="sm" loading={saving} disabled={disabled}
            onClick={save} title={denied ? "当前登录会话无权管理通知订阅，请使用员工本人登录工作台" : undefined}>
            {saving ? "保存中…" : "保存设置"}
          </Button>
        </div>
      </div>
    </Card>
  );
}

export function NotificationPreferencesCard({ token }: { token: string }) {
  const toast = useToast();
  const [subscriptions, setSubscriptions] = useState<NotificationSubscriptionItem[]>([]);
  const [drawers, setDrawers] = useState<Drawer[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [draft, setDraft] = useState<SubscriptionDraft>(createDefaultSubscriptionDraft);
  const [preferences, setPreferences] = useState<NotificationPreferences>(createDefaultNotificationPreferences);
  const [preferencesError, setPreferencesError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    const outcome = await loadNotificationPreferences(api, token);
    if (outcome.ok) {
      setSubscriptions(outcome.subscriptions);
      setDrawers(outcome.drawers);
      setPreferences(outcome.preferences);
      setForbidden(false);
      setPreferencesError(null);
    } else {
      setError(outcome.error);
      setForbidden(outcome.forbidden);
      if (outcome.forbidden) {
        setSubscriptions([]);
        setDrawers([]);
      }
    }
    setLoading(false);
  }, [token]);
  useEffect(() => { void refresh(); }, [refresh]);
  const handleSubmit = async () => {
    if (busy || forbidden) return;
    setBusy("create");
    const outcome = await createNotificationSubscription(api, token, draft);
    if (outcome.ok) {
      toast.success("通知订阅已保存");
      setError(null);
      setForbidden(false);
      setDraft(createDefaultSubscriptionDraft());
      await refresh();
    } else {
      setError(outcome.error);
      if (outcome.forbidden) setForbidden(true);
      toast.error(outcome.error || "保存通知订阅失败");
    }
    setBusy(null);
  };
  const handleDelete = async (id: string) => {
    if (busy || forbidden) return;
    setBusy(`del-${id}`);
    const outcome = await removeNotificationSubscription(api, token, id);
    if (outcome.ok) {
      toast.success("已删除通知订阅");
      setError(null);
      setForbidden(false);
      await refresh();
    } else {
      setError(outcome.error);
      if (outcome.forbidden) setForbidden(true);
      toast.error(outcome.error || "删除通知订阅失败");
    }
    setBusy(null);
  };
  const handleSavePreferences = async () => {
    if (busy || forbidden) return;
    setBusy("prefs");
    setPreferencesError(null);
    const outcome = await saveNotificationPreferences(api, token, preferences);
    if (outcome.ok) {
      toast.success("通知偏好已保存");
      setError(null);
      setForbidden(false);
      await refresh();
    } else {
      setPreferencesError(outcome.error);
      if (outcome.forbidden) setForbidden(true);
      toast.error(outcome.error || "保存通知偏好失败");
    }
    setBusy(null);
  };
  const handleSaveAll = async () => {
    if (busy || forbidden) return;
    setBusy("all");
    setError(null);
    setPreferencesError(null);
    let failed = false;
    const prefOutcome = await saveNotificationPreferences(api, token, preferences);
    if (!prefOutcome.ok) {
      failed = true;
      setPreferencesError(prefOutcome.error);
      if (prefOutcome.forbidden) setForbidden(true);
      toast.error(prefOutcome.error || "保存通知偏好失败");
    }
    const hasSubscription = Boolean(draft.drawerId || draft.keywordsText.trim() || draft.digestCron.trim());
    if (!failed && hasSubscription) {
      const outcome = await createNotificationSubscription(api, token, draft);
      if (outcome.ok) {
        setError(null);
        setForbidden(false);
        setDraft(createDefaultSubscriptionDraft());
      } else {
        failed = true;
        setError(outcome.error);
        if (outcome.forbidden) setForbidden(true);
        toast.error(outcome.error || "保存通知订阅失败");
      }
    }
    if (!failed) {
      toast.success(hasSubscription ? "通知设置与订阅已保存" : "通知设置已保存");
      await refresh();
    }
    setBusy(null);
  };
  return (
    <NotificationPreferencesPanel
      subscriptions={subscriptions} drawers={drawers} loading={loading} error={error} busy={busy} forbidden={forbidden}
      draft={draft} onDraftChange={setDraft} onSubmit={() => void handleSubmit()} onRefresh={() => void refresh()} onDelete={(id) => void handleDelete(id)}
      preferences={preferences} onPreferencesChange={(next) => { setPreferences(next); setPreferencesError(null); }}
      onSavePreferences={() => void handleSavePreferences()} onSaveAll={() => void handleSaveAll()}
      preferencesBusy={busy === "prefs" || busy === "all"} preferencesError={preferencesError}
    />
  );
}
