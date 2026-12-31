"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Bell, RefreshCw, ShieldAlert, Trash2 } from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, Input, Select, Skeleton, cn, useToast } from "@/components/ui";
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
}
const DIGEST_PRESETS = [
  { value: "", label: "不设定时（仅手动或实时提醒）" },
  { value: "0 9 * * *", label: "每天早 9:00（上海时间）" },
  { value: "0 9 * * 1-5", label: "工作日早 9:00（周一至周五）" },
  { value: "0 9 * * 1", label: "每周一早 9:00（周报汇总）" },
  { value: "0 18 * * 1-5", label: "工作日晚 18:00（下班前汇总）" },
] as const;
function PrefCheck({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled: boolean; onChange: (next: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-center gap-2 text-xs text-[#3a3a3c]"><input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />{label}</label>
  );
}
export function NotificationPreferencesPanel({
  subscriptions, drawers, loading, error, busy, forbidden = false, draft, onDraftChange, onSubmit, onRefresh, onDelete,
  preferences, onPreferencesChange, onSavePreferences, preferencesBusy = false, preferencesError = null,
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
  return (
    <Card className="p-5" aria-busy={loading || undefined}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h3 className="flex items-center gap-2 text-base font-bold tracking-tight text-[#111112]"><Bell className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 我的通知订阅与定时简报</h3>
          <p className="mt-1 text-xs leading-relaxed text-[#666668]">按抽屉范围与关键字订阅动态，并可设置五段 Cron 定时简报；个人定时简报仅发给我自己，不进群。简报在后台按 ACL 实时重算，只汇总您有权查看的内容。通知端点与订阅仅允许本人在 Web 工作台管理，AI Agent 凭证无权修改。</p>
        </div>
        <Button variant="outline" size="sm" icon={<RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} strokeWidth={1.75} />} onClick={onRefresh} disabled={loading || busy !== null}>刷新</Button>
      </div>
      {error && (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl bg-red-50 px-3.5 py-2.5 text-xs text-red-700">
          <span className="flex items-center gap-2"><ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /><span>{denied ? `权限不足：${error}（通知订阅仅允许本人在 Web 工作台会话配置，AI Agent 凭证无权管理。）` : error}</span></span>
          <Button variant="outline" size="xs" icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={onRefresh}>重试</Button>
        </div>
      )}
      <form className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2" onSubmit={(event) => { event.preventDefault(); onSubmit(); }}>
        <Field label="订阅范围">
          <Select aria-label="订阅范围" value={draft.drawerId} disabled={disabled} onChange={(event) => onDraftChange({ ...draft, drawerId: event.target.value })} className="ui-input-sm">
            <option value="">全部我有权访问的抽屉</option>
            {drawers.map((drawer) => <option key={drawer.id} value={drawer.id}>{drawer.name}</option>)}
          </Select>
        </Field>
        <Field label="定时简报频率（可选）">
          <div className="space-y-1.5">
            <Select aria-label="常用定时频率" value={digestValue} disabled={disabled} onChange={(event) => { if (event.target.value !== "__custom__") onDraftChange({ ...draft, digestCron: event.target.value }); }} className="ui-input-sm" >
              {DIGEST_PRESETS.map((preset) => <option key={preset.label} value={preset.value}>{preset.label}</option>)}
              <option value="__custom__">自定义高级表达式（Cron）</option>
            </Select>
            <Input aria-label="定时简报 Cron" value={draft.digestCron} onChange={(event) => onDraftChange({ ...draft, digestCron: event.target.value })} disabled={disabled} placeholder="高级用户可直接填写五段 Cron，如 0 9 * * 1-5" maxLength={64} className="ui-input-sm" />
          </div>
        </Field>
        <Field label="关注关键字（可选，用逗号分隔）" className="sm:col-span-2">
          <Input aria-label="关注关键字" value={draft.keywordsText} onChange={(event) => onDraftChange({ ...draft, keywordsText: event.target.value })} disabled={disabled} placeholder="例如：合同, 报价, 制度（留空表示不限关键字，最多 20 个）" className="ui-input-sm" />
        </Field>
        <div className="flex flex-wrap items-center justify-between gap-3 sm:col-span-2">
          <p className="text-xs text-[#666668]">Cron 为五段格式（分 时 日 月 周，上海时间 UTC+8，如 <code className="font-mono">0 9 * * 1-5</code>）；当前通过站内 SSE 与已绑定通道送达。</p>
          <Button type="submit" variant="dark" size="md" loading={busy === "create"} disabled={disabled} title={denied ? "当前登录会话无权管理通知订阅，请使用员工本人登录工作台" : undefined}>
            {busy === "create" ? "保存中…" : "保存订阅"}
          </Button>
        </div>
      </form>
      <div className="mt-3">
        {loading && subscriptions.length === 0 ? (
          <div className="space-y-2"><Skeleton className="h-12 w-full rounded-xl" /><Skeleton className="h-12 w-full rounded-xl" /></div>
        ) : subscriptions.length === 0 ? (
          error ? null : (
            <EmptyState icon={Bell}>
              <p className="text-sm">尚未配置个人通知订阅；可在上方选择抽屉范围、关键字与定时 Cron 创建。</p>
            </EmptyState>
          )
        ) : (
          <div className="divide-y divide-black/[0.05]">
            {subscriptions.map((sub) => (
              <div key={sub.id} className="flex flex-wrap items-center justify-between gap-2 px-1 py-3">
                <div className="min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-[#111112]">{subscriptionScopeLabel(sub)}</span>
                    <Badge tone="blue">{subscriptionKeywordsLabel(sub.keywords_json)}</Badge>
                    <Badge tone={sub.digest_cron ? "indigo" : "gray"}>{subscriptionCronLabel(sub.digest_cron)}</Badge>
                  </div>
                  <p className="mt-1 text-xs text-[#8e8e93]">推送通道：{subscriptionChannelsLabel(sub.channels_json)} · 状态：{sub.is_enabled ? "启用中" : "已停用"}</p>
                </div>
                <Button variant="danger-outline" size="xs" icon={<Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={busy === `del-${sub.id}`} disabled={busy !== null || denied} onClick={() => onDelete(sub.id)}>删除</Button>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="mt-4 border-t border-black/[0.06] pt-4">
        <h4 className="text-base font-bold tracking-tight text-[#111112]">接收与转推偏好</h4>
        <p className="mt-1 text-xs leading-relaxed text-[#666668]">控制普通变更是否提醒你、是否转推给你的外部助手或已配对飞书私聊；按抽屉可单独静音。个人定时简报仅发给我自己，不进群。</p>
        {preferencesError && (
          <div role="alert" className="mt-2 flex items-center gap-2 rounded-xl bg-red-50 px-3.5 py-2.5 text-xs text-red-700">
            <ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /><span>{preferencesError}</span>
          </div>
        )}
        <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div className="space-y-2.5">
            <PrefCheck label="允许接收普通变更提醒" checked={prefs.receive_normal_events} disabled={prefsDisabled} onChange={(next) => updatePrefs({ receive_normal_events: next })} />
            <PrefCheck label="允许转推给我的外部助手（SSE）" checked={prefs.forward_to_agent} disabled={prefsDisabled} onChange={(next) => updatePrefs({ forward_to_agent: next })} />
            <PrefCheck label="允许主动推送到我已配对的飞书私聊" checked={prefs.forward_to_feishu_dm} disabled={prefsDisabled} onChange={(next) => updatePrefs({ forward_to_feishu_dm: next })} />
            {prefs.feishu_dm_paired === false && <p className="text-xs text-[#8e8e93]">请先在「我的助手 → 飞书机器人」用 6 位配对码认领私聊</p>}
          </div>
          <div className="space-y-3">
            <Field label="合并窗口">
              <Select aria-label="合并窗口" value={String(prefs.throttle_window_minutes)} disabled={prefsDisabled} onChange={(event) => updatePrefs({ throttle_window_minutes: Number(event.target.value) })} className="ui-input-sm">
                {THROTTLE_WINDOW_OPTIONS.map((minutes) => (
                  <option key={minutes} value={minutes}>{minutes === 0 ? "0 分钟（即时）" : `${minutes} 分钟`}</option>
                ))}
              </Select>
            </Field>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[#3a3a3c]">
              <input type="checkbox" checked={Boolean(quiet?.enabled)} onChange={(event) => updatePrefs({ quiet_hours_json: event.target.checked ? { enabled: true, start: quiet?.start || "22:00", end: quiet?.end || "08:00" } : null })} disabled={prefsDisabled} />
              开启静音时段（上海时间 UTC+8）
            </label>
            {quiet && quiet.enabled && (
              <div className="flex items-center gap-2">
                <Input aria-label="静音开始时间" value={quiet.start} onChange={(event) => updatePrefs({ quiet_hours_json: { ...quiet, start: event.target.value } })} placeholder="22:00" maxLength={5} disabled={prefsDisabled} className="ui-input-sm" />
                <span className="text-xs text-[#8e8e93]">至</span>
                <Input aria-label="静音结束时间" value={quiet.end} onChange={(event) => updatePrefs({ quiet_hours_json: { ...quiet, end: event.target.value } })} placeholder="08:00" maxLength={5} disabled={prefsDisabled} className="ui-input-sm" />
              </div>
            )}
          </div>
        </div>
        <div className="mt-3">
          <span className="ui-group-label">按抽屉静音（勾选后这些抽屉的普通变更不再提醒）</span>
          {drawers.length === 0 ? (
            <p className="mt-1 text-sm text-[#666668]">暂无可静音的抽屉。</p>
          ) : (
            <div className="mt-2 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {drawers.map((drawer) => {
                const checked = prefs.muted_drawer_ids_json.includes(drawer.id);
                return (
                  <label key={drawer.id} className={cn("flex cursor-pointer items-center gap-2 rounded-xl px-3 py-2 text-xs transition", checked ? "bg-[#0071e3]/10 text-[#0062c4]" : "text-[#3a3a3c] hover:bg-black/[0.03]")}>
                    <input type="checkbox" checked={checked} onChange={(event) => toggleMute(drawer.id, event.target.checked)} disabled={prefsDisabled} />
                    <span className="truncate">{drawer.name}</span>
                  </label>
                );
              })}
            </div>
          )}
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-[#666668]">偏好仅对本人生效，不改变群播报设置；AI 凭证无权修改。</p>
          <Button type="button" variant="dark" size="md" loading={preferencesBusy} disabled={prefsDisabled} onClick={() => onSavePreferences?.()} title={denied ? "当前登录会话无权管理通知偏好，请使用员工本人登录工作台" : undefined}>
            {preferencesBusy ? "保存中…" : "保存偏好"}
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
  return (
    <NotificationPreferencesPanel
      subscriptions={subscriptions} drawers={drawers} loading={loading} error={error} busy={busy} forbidden={forbidden}
      draft={draft} onDraftChange={setDraft} onSubmit={() => void handleSubmit()} onRefresh={() => void refresh()} onDelete={(id) => void handleDelete(id)}
      preferences={preferences} onPreferencesChange={(next) => { setPreferences(next); setPreferencesError(null); }}
      onSavePreferences={() => void handleSavePreferences()} preferencesBusy={busy === "prefs"} preferencesError={preferencesError}
    />
  );
}
