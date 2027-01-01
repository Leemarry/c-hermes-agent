"use client";
import React, { useCallback, useEffect, useState } from "react";
import { ArrowLeft, Brain, CalendarClock, ClipboardList, IdCard, RefreshCw, ShieldCheck, Sparkles, Trash2, Wrench } from "lucide-react";
import { InsightRulesPanel } from "@/components/InsightRulesPanel";
import { Badge, Button, Card, EmptyState, InfoTip, Input, Skeleton, cn, useToast, type IconType } from "@/components/ui";
import { api } from "@/lib/api";
import { accessRoleLabel } from "@/lib/displayLabels";
import type { Drawer, User, WorkstationData } from "@/lib/types";
import { drawerTypeLabel, mountScopeLabel, rolePresetLabel, runtimeLabel } from "@/components/stewardCenterLogic";
type WorkstationTab = "identity" | "skills" | "schedules" | "memories" | "duty_logs";
const TABS: Array<{ key: WorkstationTab; label: string }> = [
  { key: "memories", label: "记忆本" },
  { key: "schedules", label: "日程与巡检" },
  { key: "duty_logs", label: "值班日志" },
];
const SOURCE_LABEL: Record<string, string> = { builtin: "内置", cloned: "克隆", custom: "自定义" };
const SOURCE_TONE: Record<string, string> = { builtin: "sky", cloned: "purple", custom: "gray" };
interface AgentWorkstationPanelProps {
  token: string; mountId: string; currentUser?: User; accessibleDrawers?: Drawer[]; onBack?: () => void; onDistill?: () => void;
}
function SectionHeader({ icon: Icon, title, desc, children }: { icon: IconType; title: string; desc: string; children?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <h3 className="ui-title flex items-center gap-2 whitespace-nowrap">
          <Icon className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />{title}
          {desc && <InfoTip label={desc}>{desc}</InfoTip>}
        </h3>
      </div>
      {children && <div className="flex flex-wrap items-center gap-1.5">{children}</div>}
    </div>
  );
}
function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-2 text-xs">
      <dt className="shrink-0 text-slate-500">{label}</dt><dd className="min-w-0 truncate text-right font-medium text-slate-900">{children}</dd>
    </div>
  );
}
export function AgentWorkstationPanel({ token, mountId, accessibleDrawers, onBack }: AgentWorkstationPanelProps) {
  const toast = useToast();
  const [data, setData] = useState<WorkstationData | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [tab, setTab] = useState<WorkstationTab>("memories");
  const [logFilter, setLogFilter] = useState<"all" | "web" | "agent" | "denied">("all");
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
      const msg = (err as Error).message || "加载助手记忆与自动化失败";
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
    } catch (err) {
      toast.error((err as Error).message || "更新技能栏失败");
    } finally {
      setSavingSkills(false);
    }
  };
  const addMemory = async () => {
    if (!data || addingMemory) return;
    const text = memoryText.trim();
    if (!text) {
      toast.error("请输入要记住的内容");
      return;
    }
    setAddingMemory(true);
    try {
      await api.addWorkstationMemory(token, mountId, text);
      setMemoryText("");
      toast.success("已写入记忆本（仅你本人可见）");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "写入记忆本失败");
    } finally {
      setAddingMemory(false);
    }
  };
  const forgetMemory = async (noteId: string) => {
    if (!data || forgettingId) return;
    setForgettingId(noteId);
    try {
      await api.forgetWorkstationMemory(token, mountId, noteId);
      toast.success("已精准遗忘该条记忆并写入审计");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "遗忘记忆失败");
    } finally {
      setForgettingId(null);
    }
  };
  const removeEntry = async (type: "schedule" | "skill", id: string) => {
    if (!window.confirm(type === "skill" ? `卸载技能「${id}」？` : "确认取消这条提醒？")) return;
    try {
      if (type === "skill") await api.uninstallSkill(token, mountId, id);
      else await api.deleteAssistantSchedule(token, mountId, id);
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "操作失败");
    }
  };
  if (loading) return (
    <Card className="space-y-3 p-4">
      <Skeleton className="h-10 w-1/3" /><Skeleton className="h-24 w-full" /><Skeleton className="h-24 w-full" />
    </Card>
  );
  if (loadError && !data) return (
    <Card className="space-y-3 p-4">
      <p role="alert" className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700">{loadError}</p>
      <Button onClick={() => void load()}>重试加载</Button>
    </Card>
  );
  if (!data) return null;
  const { identity, skills, schedules, memories, duty_logs } = data;
  const online = identity.status === "active" || identity.feishu_status.status === "connected";
  const visibleTabs = TABS.filter(({ key }) =>
    key === "duty_logs" ||
    (key === "memories" && data.features.memory_write) || (key === "schedules" && data.features.feishu_schedule));
  const activeTab = visibleTabs.some(({ key }) => key === tab) ? tab : (visibleTabs[0]?.key ?? "duty_logs");
  return (
    <div className="space-y-3">
      <Card className="p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-3">
            <span className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[#1d1d1f] text-base font-bold text-white">{(identity.avatar || identity.name || "助").slice(0, 1)}
              <span className={cn("absolute -bottom-0.5 -right-0.5 h-3 w-3 rounded-full border-2 border-white", online ? "bg-emerald-500" : "bg-slate-400")} />
            </span>
            <div className="min-w-0">
              <h2 className="flex flex-wrap items-center gap-1.5 text-base font-bold text-slate-900">
                {identity.name}<Badge tone={online ? "green" : "gray"}>{online ? "在线" : "离线"}</Badge>
                <Badge tone="indigo">{identity.isolation_level === "shared_hub" ? "共享助手" : "个人助手"}</Badge>
                {data.is_owner ? <Badge tone="blue">主人视角</Badge> : <Badge tone="amber">只读查看</Badge>}
              </h2>
              <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-[11px] text-slate-500">
                <span className="truncate">模型：{identity.model_label}</span>
                <InfoTip label={`助手信息 · 当前模型：${identity.model_label}${identity.model_source !== "none" ? `（${identity.model_source === "pool" ? "组织提供" : "助手专用"}）` : ""} · 记忆本仅主人本人可见`}>
                  助手信息 · 当前模型：{identity.model_label}{identity.model_source !== "none" ? `（${identity.model_source === "pool" ? "组织提供" : "助手专用"}）` : ""} · 记忆本仅主人本人可见
                </InfoTip>
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button variant="outline" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} strokeWidth={1.75} />} onClick={() => void load()}>刷新</Button>
            {onBack && <Button variant="ghost" size="xs" icon={<ArrowLeft className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={onBack}>返回助手列表</Button>}
          </div>
        </div>
        <div role="tablist" aria-label="助手管理分区" className="ui-tabs mt-3">
          {visibleTabs.map((item) => (
            <button key={item.key} type="button" role="tab" aria-selected={activeTab === item.key} onClick={() => setTab(item.key)} className={cn("ui-tab", activeTab === item.key && "ui-tab-active")}>{item.label}</button>
          ))}
        </div>
      </Card>
      {activeTab === "identity" && (
        <div className="grid gap-3 xl:grid-cols-2">
          <Card className="p-4">
            <h3 className="ui-title flex items-center gap-2 whitespace-nowrap"><IdCard className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 助手资料{identity.role_md_summary && <InfoTip label={identity.role_md_summary}>{identity.role_md_summary}</InfoTip>}</h3>
            <dl className="mt-1 divide-y divide-black/[0.05]">
              <Meta label="助手名称">{identity.name}</Meta>
              <Meta label="可访问范围">{mountScopeLabel(identity.mount_scope)}</Meta>
              <Meta label="运行类型">{runtimeLabel(identity.runtime_type)}</Meta>
              <Meta label="角色预设">{rolePresetLabel(identity.role_preset)}</Meta>
              <Meta label="模型">{identity.model_label}</Meta>
              <Meta label="飞书机器人">{identity.feishu_status.status === "connected" ? `已接入 ${identity.feishu_status.app_id_masked || ""}` : "未接入"}</Meta>
            </dl>
            <p className="mt-2 flex items-center gap-1.5 text-[11px] text-slate-500"><ShieldCheck className="h-3.5 w-3.5 text-emerald-600" strokeWidth={1.75} />{Object.values(data.features).some(Boolean) ? "助手已连接" : "助手未连接"}</p>
          </Card>
          <Card className="p-4">
            <h3 className="ui-title flex flex-wrap items-center gap-2 whitespace-nowrap"><ShieldCheck className="h-4 w-4 text-emerald-600" strokeWidth={1.75} /> 授权空间范围
              <InfoTip label={identity.drawers_constrained ? "仅展示已勾选授权给该助手、且你本人当前也有权查看的空间。" : "尚未单独勾选空间约束，因此按你本人当前有权查看的空间实时生效。"}>
                {identity.drawers_constrained ? "仅展示已勾选授权给该助手、且你本人当前也有权查看的空间。" : "尚未单独勾选空间约束，因此按你本人当前有权查看的空间实时生效。"}
              </InfoTip>
              <Badge tone={identity.drawers_constrained ? "blue" : "amber"}>{identity.drawers_constrained ? `已限定 ${identity.authorized_drawers.length} 个` : "未限定（按本人权限）"}</Badge></h3>
            {identity.authorized_drawers.length === 0 ? (
              <EmptyState icon={ShieldCheck}><p className="text-xs text-slate-500">当前没有可见的授权空间</p></EmptyState>
            ) : (
              <ul className="mt-2 divide-y divide-black/[0.05]">
                {identity.authorized_drawers.map((drawer) => (
                  <li key={drawer.id} className="ui-row flex items-center justify-between gap-2 px-2 py-2 text-xs">
                    <span className="truncate font-medium text-slate-800">{drawer.name}</span>
                    <span className="flex shrink-0 items-center gap-1.5">
                      <Badge tone="gray">{drawerTypeLabel(drawer.drawer_type)}</Badge>
                      {drawer.role && <Badge tone="blue">{accessRoleLabel(drawer.role)}</Badge>}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>
      )}
      {activeTab === "skills" && data.features.skill_install && (
        <Card className="space-y-3 p-4">
          <SectionHeader icon={Wrench} title="技能栏" desc="通过已连接的助手安装和管理技能，技能文件按助手分别保存。">
            {data.is_owner ? <Badge tone="blue">可编辑</Badge> : <Badge tone="gray">只读</Badge>}<Badge tone="green">助手已连接</Badge>
          </SectionHeader>
          {data.installed_skills.length > 0 && (
            <div className="divide-y divide-black/[0.05]">
              {data.installed_skills.map((name) => (
                <div key={name} className="ui-row flex items-center justify-between gap-2 px-2 py-1.5 text-sm">
                  <span>{name}</span>
                  <Button size="xs" variant="danger-outline" onClick={() => void removeEntry("skill", name)}>卸载</Button>
                </div>
              ))}
            </div>
          )}
          {skills.length === 0 ? (
            <p className="text-xs text-slate-500">尚未配置任何技能</p>
          ) : (
            <div className="grid gap-2 sm:grid-cols-2">
              {skills.map((skill) => (
                <div key={skill.id} className="rounded-xl border border-black/[0.06] px-3 py-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-slate-900">{skill.title}</span>
                    <Badge tone={SOURCE_TONE[skill.source] || "gray"}>{SOURCE_LABEL[skill.source] || skill.source}</Badge>
                  </div>
                  <p className="mt-0.5 font-mono text-[11px] text-slate-500">{skill.id}</p>
                </div>
              ))}
            </div>
          )}
          {data.is_owner && (
            <div className="border-t border-black/[0.06] pt-3">
              <label className="ui-label">编辑技能列表（逗号分隔的技能 ID）</label>
              <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
                <Input className="ui-input-sm flex-1" value={skillText} onChange={(event) => setSkillText(event.target.value)} placeholder="kb.search, contract_check, wiki.cite" />
                <Button size="sm" loading={savingSkills} icon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void saveSkills()}>保存技能栏</Button>
              </div>
            </div>
          )}
          {!data.is_owner && <p className="text-[11px] text-amber-700">技能栏仅助手主人可编辑。</p>}
        </Card>
      )}
      {activeTab === "schedules" && data.features.feishu_schedule && (
        <div className="space-y-3">
          <Card className="space-y-3 p-4">
            <SectionHeader icon={CalendarClock} title="日程与巡检" desc="复用洞察规则：即时洞察 + 定时巡检；个人私有空间永不推送群聊，超出每日额度会自动停止。" />
            {schedules.rules.length > 0 && (
              <div className="grid gap-2 sm:grid-cols-2">
                {schedules.rules.map((rule) => (
                  <div key={rule.id} className="rounded-xl border border-black/[0.06] px-3 py-2 text-[11px]">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-xs font-semibold text-slate-900">{rule.name}</span>
                      <Badge tone={rule.is_enabled ? "green" : "gray"}>{rule.is_enabled ? "已启用" : "已停用"}</Badge>
                    </div>
                    <p className="mt-1 text-slate-500" title={rule.trigger_type === "cron" ? `定时：${rule.cron_expr || "-"}` : undefined}>{rule.trigger_type === "cron" ? "定时任务" : "即时触发"} · 今日 {rule.today_runs}/{rule.today_cap} · 状态 {({ never: "尚未运行", success: "正常", ok: "正常", running: "运行中", failed: "失败", error: "异常", skipped: "已跳过", silent: "无新发现" } as Record<string, string>)[rule.last_run_status || ""] || "尚未运行"}</p>
                    {rule.next_run_estimate && <p className="mt-0.5 text-slate-500">预计下次：{rule.next_run_estimate}</p>}
                    {data.is_owner && rule.last_finding_summary && <p className="mt-1 text-slate-600">最近发现：{rule.last_finding_summary}</p>}
                  </div>
                ))}
              </div>
            )}
            {schedules.schedules.length > 0 && (
              <div className="border-t border-black/[0.06] pt-3">
                <p className="text-xs font-semibold text-slate-800">助手提醒</p>
                <ul className="mt-1 divide-y divide-black/[0.05]">
                  {schedules.schedules.map((item) => (
                    <li key={item.id} className="ui-row flex flex-wrap items-center justify-between gap-2 px-2 py-2 text-[11px] text-slate-600">
                      <span>{item.next_run_at ? new Date(item.next_run_at).toLocaleString() : "已结束"} · {item.timezone_name}</span>
                      <Button size="xs" variant="danger-outline" onClick={() => void removeEntry("schedule", item.id)}>取消提醒</Button>
                      <span className="text-slate-500">{item.status === "active" ? "启用" : "停用"}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </Card>
          <InsightRulesPanel token={token} mountId={mountId} accessibleDrawers={accessibleDrawers} compact readOnly={!data.is_owner} />
        </div>
      )}
      {activeTab === "memories" && data.features.memory_write && (
        <Card className="space-y-3 p-4">
          <SectionHeader icon={Brain} title="记忆本" desc="仅助手主人本人可见可增删，超级管理员也无法查看；遗忘操作会记入操作记录。">
            <Badge tone={memories.external_memory_status === "not_connected" ? "gray" : "green"}>{memories.external_memory_status === "not_connected" ? "未连接" : "已连接"}</Badge>
          </SectionHeader>
          {memories.restricted ? (
            <div className="flex items-center gap-2 rounded-xl border border-amber-200/70 bg-amber-50/50 px-3 py-2.5 text-xs text-amber-900">
              <InfoTip label="当前为受限只读态，无法查看或修改任何记忆条目">受限只读</InfoTip>
              <span className="min-w-0 truncate">{memories.note || "记忆本仅助手主人本人可见"}</span>
            </div>
          ) : (
            <>
              {memories.items.length === 0 ? (
                <p className="text-xs text-slate-500">暂无记忆</p>
              ) : (
                <ul className="divide-y divide-black/[0.05]">
                  {memories.items.map((memory) => (
                    <li key={memory.id} className="ui-row flex items-start justify-between gap-2 px-2 py-2.5">
                      <div className="min-w-0">
                        <p className="text-xs text-slate-800">{memory.text}</p>
                        <p className="mt-1 text-[11px] text-slate-500">{memory.target === "user" ? "个人偏好" : "助手记录"}</p>
                      </div>
                      {data.is_owner && <Button size="xs" variant="danger-outline" icon={<Trash2 className="h-3 w-3" strokeWidth={1.75} />} loading={forgettingId === memory.id} onClick={() => void forgetMemory(memory.id)}>遗忘</Button>}
                    </li>
                  ))}
                </ul>
              )}
              {data.is_owner ? (
                <div className="border-t border-black/[0.06] pt-3">
                  <label className="ui-label">新增记忆</label>
                  <div className="mt-1.5 flex flex-col gap-2 sm:flex-row">
                    <Input className="ui-input-sm flex-1" value={memoryText} maxLength={1000} onChange={(event) => setMemoryText(event.target.value)} placeholder="例如：汇报请用三点式，先结论后依据" />
                    <Button size="sm" loading={addingMemory} onClick={() => void addMemory()}>写入记忆本</Button>
                  </div>
                </div>
              ) : (
                <p className="text-[11px] text-amber-700">仅助手主人本人可以写入或遗忘记忆。</p>
              )}
              {memories.note && <p className="text-[11px] text-slate-500">{memories.note}</p>}
            </>
          )}
        </Card>
      )}
      {activeTab === "duty_logs" && (() => {
        const filteredLogs = duty_logs.logs.filter((log) => {
          const isAgent = log.auth_mode === "assistant_delegate" || log.auth_mode === "agent_token";
          if (logFilter === "web") return !isAgent;
          if (logFilter === "agent") return isAgent;
          if (logFilter === "denied") return log.result_level === "denied";
          return true;
        });
        return (
          <Card className="space-y-3 p-4">
            <SectionHeader icon={ClipboardList} title="值班日志" desc="记录你在网页上调整本助手的操作，以及本助手代你执行或被拦截的操作（已按可见范围脱敏）；完整记录请在管理后台查看。">
              <Badge tone="blue">今日洞察运行 {duty_logs.today_insight_runs} 次</Badge><Badge tone="gray">今日估算用量 {duty_logs.today_estimated_usage}</Badge>
            </SectionHeader>
            <div className="flex flex-wrap gap-1">
              {([["all", "全部"], ["web", "网页本人操作"], ["agent", "AI 代理执行"], ["denied", "仅看拦截/失败"]] as const).map(([k, label]) => (
                <button key={k} type="button" onClick={() => setLogFilter(k)} className={cn("ui-press rounded-full px-2.5 py-1 text-[11px] font-medium", logFilter === k ? "bg-[#0071e3]/10 text-[#0062c4]" : "text-slate-600 hover:bg-black/[0.04]")}>{label}</button>
              ))}
            </div>
            {filteredLogs.length === 0 ? (
              <EmptyState icon={ClipboardList}><p className="text-xs text-slate-500">{duty_logs.logs.length === 0 ? "暂无值班记录" : "当前筛选条件下暂无记录"}</p></EmptyState>
            ) : (
              <ul className="divide-y divide-black/[0.05]">
                {filteredLogs.map((log) => (
                  <li key={log.id} className={cn("ui-row px-2 py-2.5 text-[11px]", log.result_level === "denied" ? "text-red-700" : "text-slate-600")}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-xs font-semibold text-slate-900">{log.action_label || log.action}</span>
                      <span className="flex items-center gap-1.5">
                        <Badge tone={log.result_level === "denied" ? "red" : "green"}>{log.result_level === "denied" ? "已拦截/失败" : "成功"}</Badge>
                        <span className="text-[11px] text-slate-500">{log.occurred_at ? new Date(log.occurred_at).toLocaleString() : "-"}</span>
                      </span>
                    </div>
                    <p className="mt-1">
                      {log.drawer_name ? `空间：${log.drawer_name} · ` : ""}方式：{log.auth_mode === "assistant_delegate" || log.auth_mode === "agent_token" ? "AI 代理" : "网页本人"}
                      {log.result && log.result_level === "denied" ? ` · 原因：${log.result}` : ""}
                    </p>
                    {data.is_owner && log.detail && Object.keys(log.detail).length > 0 && (
                      <div className="mt-1 flex flex-wrap gap-1">
                        {Object.entries(log.detail).map(([key, value]) => (
                          <span key={key} className="rounded bg-black/[0.05] px-1.5 py-0.5 text-[11px] text-slate-600">{key}: {String(value)}</span>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Card>
        );
      })()}
    </div>
  );
}
