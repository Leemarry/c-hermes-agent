"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Bell,
  CalendarClock,
  ChevronDown,
  ChevronUp,
  Clock,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Zap,
} from "lucide-react";
import { Badge, Button, Card, Field, Input, Modal, Progress, Select, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { ChannelBinding, Drawer, InsightRule, InsightRun } from "@/lib/types";

const STATUS_META: Record<string, { label: string; tone: string; hint: string }> = {
  silent: { label: "静默 · 无异常", tone: "gray", hint: "未命中关键词或 AI 判断无异常，未打扰你" },
  alerted: { label: "已提醒", tone: "red", hint: "发现需要关注的问题，已通过站内/飞书提醒" },
  budget_capped: { label: "预算已满", tone: "amber", hint: "今日洞察预算已满，已自动暂停防爆量" },
  acl_denied: { label: "无权限跳过", tone: "amber", hint: "规则主人已失去抽屉访问权限，已自动停止" },
  skipped_privacy: { label: "隐私跳过", tone: "gray", hint: "抽屉关闭 AI 调用且未命中关键词，未外发模型" },
  error: { label: "运行异常", tone: "amber", hint: "助手停用或模型异常" },
  never: { label: "尚未运行", tone: "gray", hint: "尚未执行过" },
};
const CRON_PRESETS: Array<{ id: string; label: string; expr: string }> = [
  { id: "daily9", label: "每天 09:00", expr: "0 9 * * *" },
  { id: "workday9", label: "工作日 09:00", expr: "0 9 * * 1-5" },
  { id: "fri17", label: "每周五 17:00", expr: "0 17 * * 5" },
  { id: "custom", label: "自定义 Cron", expr: "" },
];
const EVENT_TYPES: Array<{ id: string; label: string }> = [
  { id: "asset.uploaded", label: "文件上传" },
  { id: "asset.new_version", label: "文件改版" },
  { id: "drawer.file_published", label: "Wiki 更新/发布" },
  { id: "alert.conflict_detected", label: "冲突检测" },
];

interface InsightRulesPanelProps {
  token: string;
  mountId?: string | null;
  accessibleDrawers?: Drawer[];
  compact?: boolean;
  readOnly?: boolean;
  canManageGroupBroadcast?: boolean;
}

export function InsightRulesPanel({
  token,
  mountId,
  accessibleDrawers,
  compact,
  readOnly = false,
  canManageGroupBroadcast = false,
}: InsightRulesPanelProps) {
  const toast = useToast();
  const [rules, setRules] = useState<InsightRule[]>([]);
  const [drawers, setDrawers] = useState<Drawer[]>(accessibleDrawers || []);
  const [bindings, setBindings] = useState<ChannelBinding[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [todayUsed, setTodayUsed] = useState(0);
  const [todayCap, setTodayCap] = useState(200);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [runs, setRuns] = useState<Record<string, InsightRun[]>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [wizardOpen, setWizardOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [mounts, setMounts] = useState<Array<{ mount_id: string; name: string }>>([]);
  const [wizard, setWizard] = useState({
    name: "",
    triggerType: "event" as "event" | "cron",
    eventTypes: ["asset.uploaded", "asset.new_version"],
    cronPreset: "daily9",
    cronExpr: "0 9 * * *",
    drawerIds: [] as string[],
    keywords: "",
    prompt: "",
    threshold: "warning" as "info" | "warning" | "high",
    skipIfEmpty: true,
    channels: ["in_app"] as string[],
    groupBindingId: "",
    cooldown: 30,
    dailyMax: 20,
    mountId: mountId || "",
  });

  useEffect(() => {
    if (accessibleDrawers) setDrawers(accessibleDrawers);
  }, [accessibleDrawers]);

  useEffect(() => {
    if (!accessibleDrawers) {
      api
        .listDrawers(token)
        .then((res) => setDrawers(Array.isArray(res?.accessible) ? res.accessible : []))
        .catch(() => {});
    }
    if (canManageGroupBroadcast) {
      api
        .listChannelBindings(token)
        .then((rows) => setBindings(Array.isArray(rows) ? rows : []))
        .catch(() => setBindings([]));
    } else {
      setBindings([]);
      setWizard((prev) => ({ ...prev, groupBindingId: "", channels: prev.channels.filter((channel) => channel !== "group") }));
    }
    api
      .listAgentHub(token)
      .then((rows) => {
        const items = (Array.isArray(rows) ? rows : []).filter((a) => Boolean(a.mount_id));
        setMounts(items.map((a) => ({ mount_id: a.mount_id, name: a.name })));
      })
      .catch(() => {});
  }, [token, accessibleDrawers, canManageGroupBroadcast]);

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setRefreshing(true);
      try {
        const [ruleRows, runSummary] = await Promise.all([
          api.listInsightRules(token, mountId || undefined),
          api.listInsightRuns(token, mountId ? { mount_id: mountId, limit: 50 } : { limit: 50 }),
        ]);
        setRules(Array.isArray(ruleRows) ? ruleRows : []);
        setTodayUsed(runSummary?.today_used || 0);
        setTodayCap(runSummary?.today_cap || 200);
      } catch (err) {
        if (!silent) toast.error((err as Error).message || "加载洞察规则失败");
      } finally {
        if (!silent) setRefreshing(false);
      }
    },
    [token, mountId, toast],
  );

  useEffect(() => {
    setLoading(true);
    load().finally(() => setLoading(false));
  }, [load]);

  useEffect(() => {
    setWizard((prev) => ({ ...prev, mountId: mountId || prev.mountId }));
  }, [mountId]);

  const personalSelected = useMemo(
    () => wizard.drawerIds.some((id) => drawers.find((d) => d.id === id)?.drawer_type === "personal"),
    [wizard.drawerIds, drawers],
  );
  const groupCandidates = useMemo(
    () => bindings.filter((b) => b.platform === "feishu_group" && b.enabled && b.allow_proactive_broadcast),
    [bindings],
  );
  const effectiveMountId = mountId || wizard.mountId || mounts[0]?.mount_id || "";

  const toggleWizardValue = (key: "drawerIds" | "eventTypes" | "channels", value: string) => {
    setWizard((prev) => {
      const list = prev[key];
      const next = list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
      return {
        ...prev,
        [key]: next,
        ...(key === "drawerIds" && next.some((id) => drawers.find((d) => d.id === id)?.drawer_type === "personal")
          ? { groupBindingId: "", channels: prev.channels.filter((c) => c !== "group") }
          : {}),
      };
    });
  };

  const createRule = async () => {
    if (saving) return;
    if (!effectiveMountId) {
      toast.error("请先选择一个负责核查的助手");
      return;
    }
    if (!wizard.name.trim()) {
      toast.error("请给规则起个名字");
      return;
    }
    if (wizard.drawerIds.length === 0) {
      toast.error("请至少选择一个监控抽屉");
      return;
    }
    if (wizard.triggerType === "cron" && !wizard.cronExpr.trim()) {
      toast.error("请填写五段式 Cron 表达式");
      return;
    }
    if (wizard.groupBindingId && personalSelected) {
      toast.error("个人私有抽屉严禁绑定任何飞书群");
      return;
    }
    if (!wizard.prompt.trim()) {
      toast.error("请告诉助手要核查什么");
      return;
    }
    setSaving(true);
    try {
      await api.createInsightRule(token, {
        mount_id: effectiveMountId,
        name: wizard.name.trim(),
        trigger_type: wizard.triggerType,
        event_types_json: wizard.triggerType === "event" ? wizard.eventTypes : [],
        cron_expr: wizard.triggerType === "cron" ? wizard.cronExpr.trim() : null,
        drawer_ids_json: wizard.drawerIds,
        keywords_json: wizard.keywords
          .split(/[、,，\s]+/)
          .map((x) => x.trim())
          .filter(Boolean),
        prompt_instruction: wizard.prompt.trim(),
        severity_threshold: wizard.threshold,
        skip_if_empty: wizard.skipIfEmpty,
        notify_channels_json: wizard.channels.length ? wizard.channels : ["in_app"],
        target_group_binding_id: personalSelected ? null : wizard.groupBindingId || null,
        cooldown_minutes: Number(wizard.cooldown) || 30,
        daily_max_runs: Number(wizard.dailyMax) || 20,
        is_enabled: true,
      });
      toast.success("已创建洞察规则并启用");
      setWizardOpen(false);
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "创建规则失败");
    } finally {
      setSaving(false);
    }
  };

  const toggleRule = async (rule: InsightRule) => {
    if (busyId) return;
    setBusyId(rule.id);
    try {
      await api.toggleInsightRule(token, rule.id, !rule.is_enabled);
      toast.success(!rule.is_enabled ? "已启用规则" : "已停用规则");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "切换失败");
    } finally {
      setBusyId(null);
    }
  };

  const runNow = async (rule: InsightRule) => {
    if (busyId) return;
    setBusyId(rule.id);
    try {
      const run = await api.runInsightRuleNow(token, rule.id);
      const meta = STATUS_META[run.status] || { label: run.status, tone: "gray", hint: "" };
      toast.info(`试跑完成：${meta.label}${run.finding_summary ? ` — ${run.finding_summary}` : ""}`);
      await load(true);
      if (expandedId === rule.id) await loadRuns(rule.id);
    } catch (err) {
      toast.error((err as Error).message || "试跑失败");
    } finally {
      setBusyId(null);
    }
  };

  const loadRuns = async (ruleId: string) => {
    try {
      const res = await api.listInsightRuns(token, { rule_id: ruleId, limit: 20 });
      setRuns((prev) => ({ ...prev, [ruleId]: res.items || [] }));
    } catch {
      setRuns((prev) => ({ ...prev, [ruleId]: [] }));
    }
  };

  const toggleExpand = async (ruleId: string) => {
    if (expandedId === ruleId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(ruleId);
    if (!runs[ruleId]) await loadRuns(ruleId);
  };

  const deleteRule = async (rule: InsightRule) => {
    if (busyId) return;
    if (typeof window !== "undefined" && !window.confirm(`确认删除规则「${rule.name}」及其运行记录？`)) return;
    setBusyId(rule.id);
    try {
      await api.deleteInsightRule(token, rule.id);
      toast.success("规则已删除");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "删除失败");
    } finally {
      setBusyId(null);
    }
  };

  const budgetPct = todayCap > 0 ? Math.min(100, Math.round((todayUsed / todayCap) * 100)) : 0;

  return (
    <div className="space-y-3">
      <Card className="p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
              <Activity className="h-4 w-4 text-blue-600" /> 洞察与巡检规则
            </h3>
            <p className="mt-0.5 text-[11px] text-slate-500">
              AI 内容核查 + 异常才提醒（无事不吵）+ 每日预算熔断；个人私有抽屉永不推送任何群聊。
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <Button
              variant="outline"
              size="xs"
              icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />}
              onClick={() => void load()}
            >
              刷新
            </Button>
            {!readOnly && (
              <Button size="xs" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setWizardOpen(true)}>
                新建规则
              </Button>
            )}
          </div>
        </div>
        <div className="mt-2.5 rounded-xl border border-slate-200 bg-slate-50 p-2.5">
          <div className="flex items-center justify-between text-[11px] font-semibold text-slate-700">
            <span>
              今日已自动运行 {todayUsed} / {todayCap} 次
            </span>
            <span className="text-slate-500">超过上限自动熔断，防批量上传烧爆模型</span>
          </div>
          <Progress value={budgetPct} tone={budgetPct >= 90 ? "amber" : "blue"} className="mt-1.5" />
        </div>
      </Card>

      {readOnly && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-800">
          当前为只读视角：仅助手主人可创建、启停、试跑或删除巡检规则。
        </div>
      )}
      {loading ? (
        <p className="p-3 text-xs text-slate-500">加载规则中…</p>
      ) : rules.length === 0 ? (
        <Card className="p-5 text-center">
          <p className="text-sm font-semibold text-slate-700">还没有洞察规则</p>
          <p className="mt-1 text-xs text-slate-500">
            用 4 句大白话创建第一条：什么时候触发 → 盯哪个抽屉 → 查什么/阈值 → 怎么通知你。
          </p>
          {!readOnly && (
            <Button
              className="mt-2"
              size="xs"
              icon={<Plus className="h-3.5 w-3.5" />}
              onClick={() => setWizardOpen(true)}
            >
              新建洞察规则
            </Button>
          )}
        </Card>
      ) : (
        <div className={cn("grid gap-2.5", compact ? "grid-cols-1" : "xl:grid-cols-2")}>
          {rules.map((rule) => {
            const meta = STATUS_META[rule.last_run_status] || STATUS_META.never;
            const expanded = expandedId === rule.id;
            return (
              <Card key={rule.id} className="p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h4 className="flex items-center gap-1.5 truncate text-sm font-bold text-slate-900">
                      {rule.trigger_type === "cron" ? (
                        <CalendarClock className="h-3.5 w-3.5 text-indigo-500" />
                      ) : (
                        <Zap className="h-3.5 w-3.5 text-amber-500" />
                      )}
                      {rule.name}
                    </h4>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {rule.trigger_type === "cron"
                        ? `定时巡检：${rule.cron_expr || "未设置"}`
                        : "即时洞察：文件上传 / 改版 / 冲突时自动核查"}{" "}
                      · 阈值 {rule.severity_threshold} · 今日 {rule.today_runs}/{rule.today_cap}
                    </p>
                  </div>
                  <Badge tone={meta.tone}>{meta.label}</Badge>
                </div>
                {rule.prompt_instruction && (
                  <p className="mt-1 line-clamp-2 text-xs text-slate-600">{rule.prompt_instruction}</p>
                )}
                {rule.keywords_json?.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1">
                    {rule.keywords_json.slice(0, 6).map((kw) => (
                      <span key={kw} className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                        {kw}
                      </span>
                    ))}
                  </div>
                )}
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={rule.is_enabled}
                    disabled={readOnly || busyId === rule.id}
                    onClick={() => {
                      if (!readOnly) void toggleRule(rule);
                    }}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-semibold transition",
                      rule.is_enabled
                        ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                        : "border-slate-200 bg-white text-slate-500",
                      readOnly && "cursor-not-allowed opacity-70",
                    )}
                  >
                    <span className={cn("h-2 w-2 rounded-full", rule.is_enabled ? "bg-emerald-500" : "bg-slate-300")} />{" "}
                    {rule.is_enabled ? "已启用" : "已停用"}
                  </button>
                  {!readOnly && (
                    <Button
                      size="xs"
                      variant="outline"
                      icon={<Play className="h-3 w-3" />}
                      loading={busyId === rule.id}
                      onClick={() => void runNow(rule)}
                    >
                      立即试跑
                    </Button>
                  )}
                  <Button
                    size="xs"
                    variant="ghost"
                    icon={expanded ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />}
                    onClick={() => void toggleExpand(rule.id)}
                  >
                    运行记录
                  </Button>
                  {!readOnly && (
                    <Button
                      size="xs"
                      variant="ghost"
                      icon={<Trash2 className="h-3 w-3" />}
                      disabled={busyId === rule.id}
                      onClick={() => void deleteRule(rule)}
                    >
                      删除
                    </Button>
                  )}
                </div>
                {rule.last_run_at && (
                  <p className="mt-1.5 text-[10px] text-slate-400">
                    <Clock className="mr-1 inline h-3 w-3" /> 最近运行：{new Date(rule.last_run_at).toLocaleString()} ·{" "}
                    {meta.hint}
                  </p>
                )}
                {expanded && (
                  <div className="mt-2 space-y-1.5 rounded-xl border border-slate-200 bg-slate-50 p-2">
                    {(runs[rule.id] || []).length === 0 ? (
                      <p className="text-[11px] text-slate-500">暂无运行记录</p>
                    ) : (
                      (runs[rule.id] || []).map((run) => {
                        const rm = STATUS_META[run.status] || { label: run.status, tone: "gray" };
                        return (
                          <div key={run.id} className="rounded-lg bg-white p-2 text-[11px] text-slate-600 shadow-sm">
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-semibold text-slate-800">
                                {rm.label} · {run.severity} ·{" "}
                                {run.trigger_source === "manual_test"
                                  ? "手动试跑"
                                  : run.trigger_source === "cron"
                                    ? "定时巡检"
                                    : "即时触发"}
                              </span>
                              <span className="text-[10px] text-slate-400">
                                {new Date(run.created_at).toLocaleString()}
                              </span>
                            </div>
                            {run.finding_summary && <p className="mt-0.5">{run.finding_summary}</p>}
                            <p className="mt-0.5 text-[10px] text-slate-400">估算用量 {run.estimated_tokens}</p>
                          </div>
                        );
                      })
                    )}
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {!readOnly && wizardOpen && (
        <Modal
          onClose={() => {
            if (!saving) setWizardOpen(false);
          }}
          label="新建洞察规则"
          className="max-w-2xl"
        >
          <div className="space-y-3">
            <div>
              <h3 className="flex items-center gap-1.5 text-base font-bold text-slate-900">
                <Bell className="h-4 w-4 text-blue-600" /> 新建洞察规则（4 步白话向导）
              </h3>
              <p className="mt-0.5 text-[11px] text-slate-500">只有发现异常才提醒；无异常保持静默，不打扰你。</p>
            </div>
            {!mountId && (
              <Field label="负责核查的助手">
                <Select
                  className="ui-input-sm"
                  value={wizard.mountId}
                  onChange={(event) => setWizard((prev) => ({ ...prev, mountId: event.target.value }))}
                >
                  <option value="">请选择助手</option>
                  {mounts.map((m) => (
                    <option key={m.mount_id} value={m.mount_id}>
                      {m.name}
                    </option>
                  ))}
                </Select>
              </Field>
            )}
            <section className="space-y-2 rounded-xl border border-slate-200 p-3">
              <p className="text-xs font-bold text-slate-800">① 什么时候触发？</p>
              <Field label="规则名称">
                <Input
                  className="ui-input-sm"
                  value={wizard.name}
                  onChange={(event) => setWizard((prev) => ({ ...prev, name: event.target.value }))}
                  placeholder="例如：合同违约金即时核查"
                  maxLength={120}
                />
              </Field>
              <div className="flex flex-wrap gap-1.5">
                <button
                  type="button"
                  onClick={() => setWizard((prev) => ({ ...prev, triggerType: "event" }))}
                  className={cn(
                    "rounded-lg border px-2.5 py-1 text-xs font-semibold",
                    wizard.triggerType === "event" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200",
                  )}
                >
                  即时洞察
                </button>
                <button
                  type="button"
                  onClick={() => setWizard((prev) => ({ ...prev, triggerType: "cron" }))}
                  className={cn(
                    "rounded-lg border px-2.5 py-1 text-xs font-semibold",
                    wizard.triggerType === "cron" ? "border-blue-400 bg-blue-50 text-blue-700" : "border-slate-200",
                  )}
                >
                  定时巡检
                </button>
              </div>
              {wizard.triggerType === "event" ? (
                <div className="flex flex-wrap gap-2">
                  {EVENT_TYPES.map((item) => (
                    <label key={item.id} className="flex items-center gap-1 text-[11px] text-slate-600">
                      <input
                        type="checkbox"
                        checked={wizard.eventTypes.includes(item.id)}
                        onChange={() => toggleWizardValue("eventTypes", item.id)}
                      />{" "}
                      {item.label}
                    </label>
                  ))}
                </div>
              ) : (
                <div className="grid gap-2 sm:grid-cols-2">
                  <Select
                    className="ui-input-sm"
                    value={wizard.cronPreset}
                    onChange={(event) => {
                      const preset = CRON_PRESETS.find((p) => p.id === event.target.value);
                      setWizard((prev) => ({
                        ...prev,
                        cronPreset: event.target.value,
                        cronExpr: preset?.expr || prev.cronExpr,
                      }));
                    }}
                  >
                    {CRON_PRESETS.map((preset) => (
                      <option key={preset.id} value={preset.id}>
                        {preset.label}
                      </option>
                    ))}
                  </Select>
                  <Input
                    className="ui-input-sm"
                    value={wizard.cronExpr}
                    disabled={wizard.cronPreset !== "custom"}
                    onChange={(event) => setWizard((prev) => ({ ...prev, cronExpr: event.target.value }))}
                    placeholder="0 9 * * *"
                  />
                </div>
              )}
            </section>
            <section className="space-y-1.5 rounded-xl border border-slate-200 p-3">
              <p className="text-xs font-bold text-slate-800">② 盯着哪个抽屉？</p>
              <div className="grid max-h-32 gap-1 overflow-y-auto sm:grid-cols-2">
                {drawers.map((drawer) => (
                  <label
                    key={drawer.id}
                    className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-2 py-1 text-[11px] text-slate-700"
                  >
                    <input
                      type="checkbox"
                      checked={wizard.drawerIds.includes(drawer.id)}
                      onChange={() => toggleWizardValue("drawerIds", drawer.id)}
                    />
                    <span className="truncate">{drawer.name}</span>
                    {drawer.drawer_type === "personal" && (
                      <span className="ml-auto shrink-0 rounded bg-slate-100 px-1 text-[10px] text-slate-500">
                        个人
                      </span>
                    )}
                  </label>
                ))}
              </div>
              {personalSelected && (
                <p className="flex items-center gap-1 rounded-lg bg-amber-50 px-2 py-1 text-[11px] text-amber-800">
                  <ShieldAlert className="h-3 w-3 shrink-0" />{" "}
                  已选个人私有抽屉：仅支持站内铃铛/飞书私聊，严禁且不会开启任何群播报。
                </p>
              )}
            </section>
            <section className="space-y-2 rounded-xl border border-slate-200 p-3">
              <p className="text-xs font-bold text-slate-800">③ 让助手查什么？</p>
              <Field label="关键词预筛（可选，逗号分隔；不命中不调用模型，省用量）">
                <Input
                  className="ui-input-sm"
                  value={wizard.keywords}
                  onChange={(event) => setWizard((prev) => ({ ...prev, keywords: event.target.value }))}
                  placeholder="违约金、自动续约、逾期"
                />
              </Field>
              <Field label="核查要求（大白话写清楚即可）">
                <textarea
                  className="ui-input-sm min-h-[72px] w-full"
                  value={wizard.prompt}
                  onChange={(event) => setWizard((prev) => ({ ...prev, prompt: event.target.value }))}
                  maxLength={1000}
                  placeholder="例如：重点标注违约金超过 20% 或自动续约条款。"
                />
              </Field>
              <div className="grid gap-2 sm:grid-cols-3">
                <Field label="提醒阈值">
                  <Select
                    className="ui-input-sm"
                    value={wizard.threshold}
                    onChange={(event) =>
                      setWizard((prev) => ({ ...prev, threshold: event.target.value as "info" | "warning" | "high" }))
                    }
                  >
                    <option value="info">一般（info）</option>
                    <option value="warning">警告（warning）</option>
                    <option value="high">高危（high）</option>
                  </Select>
                </Field>
                <Field label="冷却去重（分钟）">
                  <Input
                    className="ui-input-sm"
                    type="number"
                    min={0}
                    max={1440}
                    value={wizard.cooldown}
                    onChange={(event) => setWizard((prev) => ({ ...prev, cooldown: Number(event.target.value) }))}
                  />
                </Field>
                <label className="mt-5 flex items-center gap-1.5 text-[11px] text-slate-700">
                  <input
                    type="checkbox"
                    checked={wizard.skipIfEmpty}
                    onChange={(event) => setWizard((prev) => ({ ...prev, skipIfEmpty: event.target.checked }))}
                  />{" "}
                  无事不吵（无发现不通知）
                </label>
              </div>
            </section>
            <section className="space-y-2 rounded-xl border border-slate-200 p-3">
              <p className="text-xs font-bold text-slate-800">④ 有异常怎么通知我？</p>
              <div className="flex flex-wrap gap-3 text-[11px] text-slate-700">
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={wizard.channels.includes("in_app")}
                    onChange={() => toggleWizardValue("channels", "in_app")}
                  />{" "}
                  站内铃铛（默认）
                </label>
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={wizard.channels.includes("feishu_dm")}
                    onChange={() => toggleWizardValue("channels", "feishu_dm")}
                  />{" "}
                  飞书私聊（需先在通知偏好开启）
                </label>
              </div>
              {canManageGroupBroadcast && !personalSelected && groupCandidates.length > 0 ? (
                <Field label="授权群播报（仅非个人抽屉可选）">
                  <Select
                    className="ui-input-sm"
                    value={wizard.groupBindingId}
                    onChange={(event) => {
                      const nextBinding = event.target.value;
                      setWizard((prev) => {
                        const base = prev.channels.filter((c) => c !== "group");
                        return {
                          ...prev,
                          groupBindingId: nextBinding,
                          channels: nextBinding ? [...base, "group"] : base,
                        };
                      });
                    }}
                  >
                    <option value="">不推送到群</option>
                    {groupCandidates.map((binding) => (
                      <option key={binding.id} value={binding.id}>
                        {binding.display_name}
                      </option>
                    ))}
                  </Select>
                </Field>
              ) : canManageGroupBroadcast ? (
                <p className="text-[11px] text-slate-500">
                  {personalSelected
                    ? "个人私有抽屉不能选择群播报。"
                    : "暂无可用的授权群（管理员可在「管理后台 → 通道配置」开启群主动播报白名单）。"}
                </p>
              ) : null}
              <Field label="单规则每日上限（次）">
                <Input
                  className="ui-input-sm"
                  type="number"
                  min={1}
                  max={500}
                  value={wizard.dailyMax}
                  onChange={(event) => setWizard((prev) => ({ ...prev, dailyMax: Number(event.target.value) }))}
                />
              </Field>
            </section>
            <div className="flex justify-end gap-2">
              <Button variant="outline" onClick={() => setWizardOpen(false)} disabled={saving}>
                取消
              </Button>
              <Button loading={saving} onClick={() => void createRule()}>
                保存并启用
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  );
}
