"use client";
import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft, Brain, CalendarClock, ClipboardList, Copy, IdCard, RefreshCw, ShieldCheck, Sparkles, Trash2, Wrench,
} from "lucide-react";
import { InsightRulesPanel } from "@/components/InsightRulesPanel";
import { Badge, Button, Card, EmptyState, Input, Skeleton, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { Drawer, User, WorkstationData } from "@/lib/types";

type WorkstationTab = "identity" | "skills" | "schedules" | "memories" | "duty_logs";

const TABS: Array<{ key: WorkstationTab; label: string }> = [
  { key: "identity", label: "身份与范围" },
  { key: "skills", label: "技能栏" },
  { key: "schedules", label: "日程与巡检" },
  { key: "memories", label: "记忆本" },
  { key: "duty_logs", label: "值班日志" },
];

const SOURCE_LABEL: Record<string, string> = { builtin: "内置", cloned: "克隆", custom: "自定义" };
const SOURCE_TONE: Record<string, string> = { builtin: "sky", cloned: "purple", custom: "gray" };

interface AgentWorkstationPanelProps {
  token: string;
  mountId: string;
  currentUser?: User;
  accessibleDrawers?: Drawer[];
  onBack?: () => void;
  onDistill?: () => void;
}

export function AgentWorkstationPanel({ token, mountId, accessibleDrawers, onBack, onDistill }: AgentWorkstationPanelProps) {
  const toast = useToast();
  const [data, setData] = useState<WorkstationData | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [tab, setTab] = useState<WorkstationTab>("identity");
  const [skillText, setSkillText] = useState("");
  const [savingSkills, setSavingSkills] = useState(false);
  const [memoryText, setMemoryText] = useState("");
  const [addingMemory, setAddingMemory] = useState(false);
  const [forgettingId, setForgettingId] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    if (!silent) setRefreshing(true);
    try {
      const res = await api.getWorkstation(token, mountId);
      setData(res);
      setSkillText((res.skills || []).map((item) => item.id).join(", "));
      setLoadError("");
    } catch (err) {
      const msg = (err as Error).message || "加载白盒工位失败";
      setLoadError(msg);
      if (!silent) toast.error(msg);
    } finally {
      if (!silent) setRefreshing(false);
      setLoading(false);
    }
  }, [token, mountId, toast]);

  useEffect(() => { setLoading(true); setData(null); void load(); }, [load]);

  const saveSkills = async () => {
    if (!data || savingSkills) return;
    const ids = Array.from(new Set(skillText.split(/[,，\s]+/).map((x) => x.trim()).filter(Boolean)));
    setSavingSkills(true);
    try {
      const res = await api.updateWorkstationSkills(token, mountId, ids);
      setData({ ...data, skills: res.skills });
      toast.success("技能栏已更新");
    } catch (err) { toast.error((err as Error).message || "更新技能栏失败"); }
    finally { setSavingSkills(false); }
  };

  const addMemory = async () => {
    if (!data || addingMemory) return;
    const text = memoryText.trim();
    if (!text) { toast.error("请输入要记住的内容"); return; }
    setAddingMemory(true);
    try {
      await api.addWorkstationMemory(token, mountId, text, "user");
      setMemoryText("");
      toast.success("已写入记忆本（仅你本人可见）");
      await load(true);
    } catch (err) { toast.error((err as Error).message || "写入记忆本失败"); }
    finally { setAddingMemory(false); }
  };

  const forgetMemory = async (noteId: string) => {
    if (!data || forgettingId) return;
    setForgettingId(noteId);
    try {
      await api.forgetWorkstationMemory(token, mountId, noteId);
      toast.success("已精准遗忘该条记忆并写入审计");
      await load(true);
    } catch (err) { toast.error((err as Error).message || "遗忘记忆失败"); }
    finally { setForgettingId(null); }
  };

  if (loading) {
    return <Card className="space-y-3 p-4"><Skeleton className="h-10 w-1/3" /><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" /></Card>;
  }
  if (loadError && !data) {
    return (
      <Card className="space-y-3 p-4">
        <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{loadError}</p>
        <Button onClick={() => void load()}>重试加载</Button>
      </Card>
    );
  }
  if (!data) return null;

  const { identity, skills, schedules, memories, duty_logs } = data;
  const online = identity.status === "active" || identity.feishu_status.status === "connected";

  return (
    <div className="space-y-3">
      <Card className="p-3.5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-blue-600 to-indigo-600 text-base font-bold text-white shadow-sm">
              {(identity.avatar || identity.name || "助").slice(0, 1)}
              <span className={cn("absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-white", online ? "bg-emerald-500" : "bg-slate-400")} />
            </span>
            <div className="min-w-0">
              <h2 className="flex flex-wrap items-center gap-1.5 text-base font-bold text-slate-900">
                {identity.name}
                <Badge tone={online ? "green" : "gray"}>{online ? "在线" : "离线"}</Badge>
                <Badge tone="indigo">{identity.isolation_level === "shared_hub" ? "共享中枢隔离" : "逻辑挂载目录隔离"}</Badge>
                {data.is_owner ? <Badge tone="blue">主人视角</Badge> : <Badge tone="amber">只读查看</Badge>}
              </h2>
              <p className="mt-0.5 text-[11px] text-slate-500">
                白盒工位 · 当前模型：{identity.model_label}
                {identity.model_source !== "none" ? `（${identity.model_source === "pool" ? "租户模型池" : "助手私有模型"}）` : ""} · 记忆本仅主人本人可见
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button variant="outline" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />} onClick={() => void load()}>刷新</Button>
            {onDistill && <Button variant="outline" size="xs" icon={<Copy className="h-3.5 w-3.5" />} onClick={onDistill}>蒸馏为模板</Button>}
            {onBack && <Button variant="ghost" size="xs" icon={<ArrowLeft className="h-3.5 w-3.5" />} onClick={onBack}>返回助手列表</Button>}
          </div>
        </div>
        <div role="tablist" aria-label="白盒工位分区" className="mt-3 flex flex-wrap gap-1 rounded-xl border border-slate-200 bg-slate-100/80 p-1">
          {TABS.map((item) => (
            <button key={item.key} type="button" role="tab" aria-selected={tab === item.key} onClick={() => setTab(item.key)}
              className={cn("rounded-lg px-3 py-1.5 text-xs font-semibold transition", tab === item.key ? "bg-white text-blue-700 shadow-sm" : "text-slate-600 hover:bg-white/60")}>
              {item.label}
            </button>
          ))}
        </div>
      </Card>

      {tab === "identity" && (
        <div className="grid gap-3 xl:grid-cols-2">
          <Card className="space-y-2.5 p-4">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><IdCard className="h-4 w-4 text-blue-600" /> 工牌与运行配置</h3>
            <dl className="grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">助手名称</dt><dd className="mt-0.5 font-semibold text-slate-900">{identity.name}</dd></div>
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">挂载范围</dt><dd className="mt-0.5 font-semibold text-slate-900">{identity.mount_scope === "org_group" ? "公司/群组共用" : "个人专属托管"}</dd></div>
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">运行类型</dt><dd className="mt-0.5 font-semibold text-slate-900">{identity.runtime_type}</dd></div>
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">角色预设</dt><dd className="mt-0.5 font-semibold text-slate-900">{identity.role_preset}</dd></div>
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">模型</dt><dd className="mt-0.5 truncate font-semibold text-slate-900">{identity.model_label}</dd></div>
              <div className="rounded-lg bg-slate-50 p-2"><dt className="text-[10px] text-slate-500">飞书机器人</dt><dd className="mt-0.5 font-semibold text-slate-900">{identity.feishu_status.status === "connected" ? `已接入 ${identity.feishu_status.app_id_masked || ""}` : "未接入"}</dd></div>
            </dl>
            {identity.role_md_summary && <p className="rounded-lg border border-slate-200 bg-white p-2 text-[11px] leading-5 text-slate-600">{identity.role_md_summary}</p>}
            <p className="flex items-center gap-1.5 text-[11px] text-slate-500"><ShieldCheck className="h-3.5 w-3.5 text-emerald-600" /> Harness 适配器：{identity.harness_adapter.adapter_status === "v1_ready" ? "V1 接缝已就绪" : "V1 接缝待外部 Hermes 接入"}（当前 v{identity.harness_adapter.version}）</p>
          </Card>
          <Card className="space-y-2 p-4">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><ShieldCheck className="h-4 w-4 text-emerald-600" /> 授权抽屉范围（按你的实时权限过滤）</h3>
            <p className="text-[11px] text-slate-500">仅展示<strong>你本人当前也有权查看</strong>的抽屉；别人的个人私有抽屉不会出现。</p>
            {identity.authorized_drawers.length === 0 ? <EmptyState icon={ShieldCheck}><p className="text-xs text-slate-500">当前没有可见的授权抽屉</p></EmptyState> : (
              <ul className="space-y-1.5">
                {identity.authorized_drawers.map((drawer) => (
                  <li key={drawer.id} className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs">
                    <span className="truncate font-medium text-slate-800">{drawer.name}</span>
                    <span className="flex shrink-0 items-center gap-1.5">
                      <Badge tone="gray">{drawer.drawer_type}</Badge>
                      {drawer.role && <Badge tone="blue">{drawer.role}</Badge>}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}

      {tab === "skills" && (
        <Card className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><Wrench className="h-4 w-4 text-blue-600" /> 技能栏</h3>
              <p className="mt-0.5 text-[11px] text-slate-500">外部 Hermes 技能由 Harness 适配器 P1 接入；当前内置/克隆技能在站内可用。</p>
            </div>
            <div className="flex flex-wrap gap-1">
              {data.is_owner ? <Badge tone="blue">可编辑</Badge> : <Badge tone="gray">只读</Badge>}
              <Badge tone="gray">外部 Harness 适配器待接</Badge>
            </div>
          </div>
          {skills.length === 0 ? <p className="text-xs text-slate-500">尚未配置任何技能</p> : (
            <div className="grid gap-2 sm:grid-cols-2">
              {skills.map((skill) => (
                <div key={skill.id} className="rounded-xl border border-slate-200 bg-white p-2.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-slate-900">{skill.title}</span>
                    <Badge tone={SOURCE_TONE[skill.source] || "gray"}>{SOURCE_LABEL[skill.source] || skill.source}</Badge>
                  </div>
                  <p className="mt-1 font-mono text-[10px] text-slate-400">{skill.id}</p>
                  <p className="mt-1 inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] text-slate-500">待 P1 适配器接入</p>
                </div>
              ))}
            </div>
          )}
          {data.is_owner && (
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <label className="text-xs font-semibold text-slate-700">编辑技能列表（逗号分隔的技能 ID）</label>
              <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
                <Input className="ui-input-sm flex-1" value={skillText} onChange={(event) => setSkillText(event.target.value)} placeholder="kb.search, contract_check, wiki.cite" />
                <Button size="sm" loading={savingSkills} icon={<Sparkles className="h-3.5 w-3.5" />} onClick={() => void saveSkills()}>保存技能栏</Button>
              </div>
            </div>
          )}
          {!data.is_owner && <p className="text-[11px] text-amber-700">技能栏仅助手主人可编辑。</p>}
        </Card>
      )}

      {tab === "schedules" && (
        <div className="space-y-3">
          <Card className="space-y-2 p-4">
            <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><CalendarClock className="h-4 w-4 text-indigo-600" /> 日程与巡检</h3>
            <p className="text-[11px] text-slate-500">复用洞察规则引擎：即时洞察 + 定时巡检；个人私有抽屉永不推送群聊，超额自动熔断。</p>
            {schedules.rules.length > 0 && (
              <div className="grid gap-2 sm:grid-cols-2">
                {schedules.rules.map((rule) => (
                  <div key={rule.id} className="rounded-xl border border-slate-200 bg-slate-50 p-2.5 text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-semibold text-slate-900">{rule.name}</span>
                      <Badge tone={rule.is_enabled ? "green" : "gray"}>{rule.is_enabled ? "已启用" : "已停用"}</Badge>
                    </div>
                    <p className="mt-1 text-slate-500">{rule.trigger_type === "cron" ? `定时：${rule.cron_expr || "-"}` : "即时触发"} · 今日 {rule.today_runs}/{rule.today_cap} · 状态 {rule.last_run_status || "never"}</p>
                    {rule.next_run_estimate && <p className="mt-0.5 text-slate-400">预计下次：{rule.next_run_estimate}</p>}
                    {data.is_owner && rule.last_finding_summary && <p className="mt-1 rounded bg-white px-1.5 py-1 text-slate-600">最近发现：{rule.last_finding_summary}</p>}
                  </div>
                ))}
              </div>
            )}
            {schedules.channel_cron_digests.length > 0 && (
              <div className="rounded-xl border border-slate-200 p-2.5">
                <p className="text-xs font-semibold text-slate-800">通道定时摘要</p>
                <ul className="mt-1.5 space-y-1">
                  {schedules.channel_cron_digests.map((item) => (
                    <li key={item.id} className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-600">
                      <span>{item.platform} · {item.display_name}</span>
                      <span className="font-mono text-[10px] text-slate-400">{item.cron_digest_expr || "未设置"} · {item.enabled ? "启用" : "停用"}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>
          <InsightRulesPanel token={token} mountId={mountId} accessibleDrawers={accessibleDrawers} compact readOnly={!data.is_owner} />
        </div>
      )}

      {tab === "memories" && (
        <Card className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><Brain className="h-4 w-4 text-purple-600" /> 记忆本</h3>
              <p className="mt-0.5 text-[11px] text-slate-500">仅助手主人本人可见可增删，超级管理员也无法查看；遗忘操作写入不可篡改审计。</p>
            </div>
            <Badge tone={memories.external_memory_status === "not_connected" ? "gray" : "green"}>
              {memories.external_memory_status === "not_connected" ? "外部 Hermes 记忆待 P1 接入" : "已连接"}
            </Badge>
          </div>
          {memories.restricted ? (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
              {memories.note || "记忆本仅助手主人本人可见"}（当前为受限只读态，无法查看或修改任何记忆条目）
            </div>
          ) : (
            <>
              {memories.items.length === 0 ? <p className="text-xs text-slate-500">记忆本还是空的，告诉助手你的偏好与长期约定。</p> : (
                <ul className="space-y-1.5">
                  {memories.items.map((memory) => (
                    <li key={memory.id} className="flex items-start justify-between gap-2 rounded-xl border border-slate-200 bg-white p-2.5">
                      <div className="min-w-0">
                        <p className="text-xs text-slate-800">{memory.text}</p>
                        <p className="mt-1 text-[10px] text-slate-400">{memory.source === "assistant" ? "助手记录" : "主人记录"} · {memory.created_at ? new Date(memory.created_at).toLocaleString() : "-"}</p>
                      </div>
                      {data.is_owner && (
                        <Button size="xs" variant="danger-outline" icon={<Trash2 className="h-3 w-3" />} loading={forgettingId === memory.id} onClick={() => void forgetMemory(memory.id)}>遗忘</Button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
              {data.is_owner ? (
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
                  <label className="text-xs font-semibold text-slate-700">新增记忆</label>
                  <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
                    <Input className="ui-input-sm flex-1" value={memoryText} maxLength={1000} onChange={(event) => setMemoryText(event.target.value)} placeholder="例如：汇报请用三点式，先结论后依据" />
                    <Button size="sm" loading={addingMemory} onClick={() => void addMemory()}>写入记忆本</Button>
                  </div>
                </div>
              ) : <p className="text-[11px] text-amber-700">仅助手主人本人可以写入或遗忘记忆。</p>}
              {memories.note && <p className="text-[11px] text-slate-500">{memories.note}</p>}
            </>
          )}
        </Card>
      )}

      {tab === "duty_logs" && (
        <Card className="space-y-3 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900"><ClipboardList className="h-4 w-4 text-blue-600" /> 值班日志</h3>
              <p className="mt-0.5 text-[11px] text-slate-500">来自不可篡改审计账本，按你本人可见抽屉脱敏展示。</p>
            </div>
            <div className="flex flex-wrap gap-1.5">
              <Badge tone="blue">今日洞察运行 {duty_logs.today_insight_runs} 次</Badge>
              <Badge tone="gray">今日估算用量 {duty_logs.today_estimated_usage}</Badge>
            </div>
          </div>
          {duty_logs.logs.length === 0 ? <EmptyState icon={ClipboardList}><p className="text-xs text-slate-500">暂无值班记录</p></EmptyState> : (
            <ul className="space-y-1.5">
              {duty_logs.logs.map((log) => (
                <li key={log.id} className={cn("rounded-xl border p-2.5 text-[11px]", log.result_level === "denied" ? "border-red-200 bg-red-50" : "border-slate-200 bg-white")}>
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-slate-900">{log.action_label || log.action}</span>
                    <span className="flex items-center gap-1.5">
                      <Badge tone={log.result_level === "denied" ? "red" : "green"}>{log.result_level === "denied" ? "已拦截/失败" : "成功"}</Badge>
                      <span className="text-[10px] text-slate-400">{log.occurred_at ? new Date(log.occurred_at).toLocaleString() : "-"}</span>
                    </span>
                  </div>
                  <p className="mt-1 text-slate-500">
                    {log.drawer_name ? `抽屉：${log.drawer_name} · ` : ""}方式：{log.auth_mode === "assistant_delegate" || log.auth_mode === "agent_token" ? "AI 代理" : "网页本人"}
                    {log.result && log.result_level === "denied" ? ` · 原因：${log.result}` : ""}
                  </p>
                  {data.is_owner && log.detail && Object.keys(log.detail).length > 0 && (
                    <div className="mt-1 flex flex-wrap gap-1">
                      {Object.entries(log.detail).map(([key, value]) => (
                        <span key={key} className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">{key}: {String(value)}</span>
                      ))}
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Card>
      )}
    </div>
  );
}
