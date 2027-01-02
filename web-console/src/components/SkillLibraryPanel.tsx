"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle, CheckCircle2, CopyPlus, FlaskConical, Library, Play, RefreshCw, Search, ShieldCheck, Sparkles, Trash2, Upload,
} from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, InfoTip, Input, MenuSelect, Modal, Select, Skeleton, Textarea, cn, useToast } from "@/components/ui";
import { ChatSkillWorkshopModal } from "@/components/chat/ChatSkillWorkshopModal";
import { can } from "@/components/rbacLogic";
import { api } from "@/lib/api";
import type { AgentHubItem, DistillDraft, DistillPreviewResult, SkillCloneResult, SkillFinding, SkillPackage, User } from "@/lib/types";
const CATEGORY_LABELS: Record<string, string> = { all: "全部", legal: "法务", sales: "销售", rd: "研发", design: "设计", ops: "运营", general: "通用", };
const STATUS_LABELS: Record<string, string> = { draft: "草稿", pending_review: "待审核", published: "已上架", rejected: "已驳回", archived: "已归档", };
const STATUS_TONES: Record<string, string> = { draft: "gray", pending_review: "amber", published: "green", rejected: "red", archived: "gray", };
interface SkillLibraryPanelProps {
  token: string; currentUser: User; agents?: AgentHubItem[]; initialDistillMountId?: string | null; onCloned?: (result: SkillCloneResult) => void;
}
export function SkillLibraryPanel({ token, currentUser, agents, initialDistillMountId, onCloned }: SkillLibraryPanelProps) {
  const toast = useToast();
  const canReview = can(currentUser, "skill.library.review");
  const canSubmit = can(currentUser, "skill.library.submit");
  const [packages, setPackages] = useState<SkillPackage[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const [category, setCategory] = useState("all");
  const [mine, setMine] = useState(false);
  const [viewMode, setViewMode] = useState<"published" | "pending_review" | "all">("published");
  const [myAgents, setMyAgents] = useState<AgentHubItem[]>(agents || []);
  const [distillOpen, setDistillOpen] = useState(false);
  const [distillMountId, setDistillMountId] = useState("");
  const [preview, setPreview] = useState<DistillPreviewResult | null>(null);
  const [draft, setDraft] = useState<DistillDraft | null>(null);
  const [distillBusy, setDistillBusy] = useState(false);
  const [redactedApplied, setRedactedApplied] = useState(false);
  const [confirmRedacted, setConfirmRedacted] = useState(false);
  const [saving, setSaving] = useState(false);
  const [cloneTarget, setCloneTarget] = useState<SkillPackage | null>(null);
  const [cloneName, setCloneName] = useState("");
  const [cloneBusy, setCloneBusy] = useState(false);
  const [cloneResult, setCloneResult] = useState<SkillCloneResult | null>(null);
  const [reviewBusy, setReviewBusy] = useState<string | null>(null);
  const [workshopOpen, setWorkshopOpen] = useState(false);
  const [trialBusy, setTrialBusy] = useState<string | null>(null);
  useEffect(() => {
    if (agents) { setMyAgents(agents); return; }
    api.listAgentHub(token).then((rows) => setMyAgents(Array.isArray(rows) ? rows : [])).catch(() => {});
  }, [agents, token]);
  const load = useCallback(async (silent = false) => {
    if (!silent) setRefreshing(true);
    try {
      const params: { status: string; mine?: boolean; category?: string; q?: string } = { status: viewMode === "pending_review" ? "pending_review" : viewMode === "all" ? "all" : "published", };
      if (mine) { params.mine = true; if (viewMode === "published") params.status = "all"; }
      if (category !== "all") params.category = category;
      if (q.trim()) params.q = q.trim();
      const rows = await api.listSkillPackages(token, params);
      setPackages(Array.isArray(rows) ? rows : []);
      setError("");
    } catch (err) {
      const msg = (err as Error).message || "加载技能库失败";
      setError(msg);
      if (!silent) toast.error(msg);
    } finally {
      if (!silent) setRefreshing(false);
    }
  }, [token, viewMode, mine, category, q, toast]);
  useEffect(() => { setLoading(true); load().finally(() => setLoading(false)); }, [load]);
  const openDistill = useCallback(async (mountId: string) => {
    if (!mountId) return;
    setDistillMountId(mountId);
    setDistillOpen(true);
    setPreview(null);
    setDraft(null);
    setRedactedApplied(false);
    setConfirmRedacted(false);
    setDistillBusy(true);
    try {
      const res = await api.distillPreview(token, mountId, false);
      setPreview(res);
      setDraft(res.draft);
    } catch (err) {
      toast.error((err as Error).message || "蒸馏预览失败");
      setDistillOpen(false);
    } finally {
      setDistillBusy(false);
    }
  }, [token, toast]);
  useEffect(() => { if (initialDistillMountId) void openDistill(initialDistillMountId); }, [initialDistillMountId, openDistill]);
  const switchDistillSource = (id: string) => {
    if (!id) return;
    setDistillMountId(id); setPreview(null); setDraft(null); setRedactedApplied(false); setConfirmRedacted(false);
    setDistillBusy(true);
    api.distillPreview(token, id, false) .then((res) => { setPreview(res); setDraft(res.draft); })
      .catch((err) => toast.error((err as Error).message || "蒸馏预览失败"))
      .finally(() => setDistillBusy(false));
  };
  const applyRedact = async () => {
    if (!distillMountId || distillBusy) return;
    setDistillBusy(true);
    try {
      const res = await api.distillPreview(token, distillMountId, true);
      setPreview(res); setDraft(res.draft); setRedactedApplied(true);
      toast.success("已自动替换手机号 / 邮箱 / 密钥 / 敏感关键词为占位符");
    } catch (err) {
      toast.error((err as Error).message || "脱敏预览失败");
    } finally {
      setDistillBusy(false);
    }
  };
  const findings: SkillFinding[] = preview?.findings || [];
  const blocking = preview?.has_blocking_secret === true;
  const patchDraft = (patch: Partial<DistillDraft>) => setDraft((prev) => (prev ? { ...prev, ...patch } : prev));
  const submitPackage = async (forReview: boolean) => {
    if (!draft || saving) return;
    if (!draft.name.trim()) return toast.error("请填写技能包名称");
    if (forReview && blocking) return toast.error("检测到疑似密钥 / Token / 带密码链接，请先点击一键脱敏或手工清除");
    if (forReview && !confirmRedacted) return toast.error("请先勾选确认已核对脱敏结果");
    setSaving(true);
    try {
      await api.saveSkillPackage(token, {
        name: draft.name, category: draft.category, summary: draft.summary,
        source_mount_id: preview?.source_mount_id || null,
        role_preset: draft.role_preset, role_md_template: draft.role_md_template,
        skills_json: draft.skills_json, quick_prompts_json: draft.quick_prompts_json,
        patrol_templates_json: draft.patrol_templates_json, recommended_model_slot: draft.recommended_model_slot,
        tags_json: draft.tags_json, confirm_redacted: confirmRedacted, submit_for_review: forReview,
      });
      toast.success(forReview ? "已提交公司技能库审核" : "已保存为草稿");
      setDistillOpen(false);
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "保存技能包失败");
    } finally {
      setSaving(false);
    }
  };
  const submitClone = async () => {
    if (!cloneTarget || cloneBusy) return;
    if (!cloneName.trim()) return toast.error("请填写新助手名称");
    setCloneBusy(true);
    try {
      const res = await api.cloneSkillPackage(token, cloneTarget.id, cloneName.trim());
      setCloneResult(res);
      toast.success(`已克隆生成【${res.assistant_name}】，权限/空间/委托从零开始`);
      onCloned?.(res);
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "克隆助手失败");
    } finally {
      setCloneBusy(false);
    }
  };
  const review = async (pkg: SkillPackage, decision: "approve" | "reject" | "archive") => {
    if (reviewBusy) return;
    let note = "";
    if (decision !== "approve") {
      const input = typeof window !== "undefined" ? window.prompt(decision === "reject" ? "驳回原因（可选）" : "归档说明（可选）", "") : "";
      if (input === null) return;
      note = input;
    }
    setReviewBusy(pkg.id);
    try {
      await api.reviewSkillPackage(token, pkg.id, decision, note);
      toast.success(decision === "approve" ? "已通过并上架" : decision === "reject" ? "已驳回" : "已归档下架");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "审核操作失败");
    } finally {
      setReviewBusy(null);
    }
  };
  const removeOwn = async (pkg: SkillPackage) => {
    try {
      await api.deleteSkillPackage(token, pkg.id);
      toast.success(pkg.status === "draft" || pkg.status === "rejected" ? "已删除草稿" : "已归档下架");
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "操作失败");
    }
  };
  const trialOwn = async (pkg: SkillPackage) => {
    if (trialBusy) return;
    setTrialBusy(pkg.id);
    try {
      const res = await api.trialSkillPackage(token, pkg.id);
      const hit = res.results.filter((r) => r.triggered).length;
      toast.success(`个人试跑完成（v${res.version_num}）：${hit}/${res.results.length} 条命中触发`);
    } catch (err) {
      toast.error((err as Error).message || "个人试跑失败");
    } finally {
      setTrialBusy(null);
    }
  };
  const bumpVersion = async (pkg: SkillPackage) => {
    try {
      const next = await api.newSkillPackageVersion(token, pkg.id, { submit_for_review: false });
      toast.success(`已开启【${next.name}】v${next.version_num} 草稿，原版本哈希已留痕`);
      await load(true);
    } catch (err) {
      toast.error((err as Error).message || "发起新版本失败");
    }
  };
  const distillCandidates = useMemo(() => myAgents.filter((agent) => agent.mount_id), [myAgents]);
  const openClone = (pkg: SkillPackage) => { setCloneTarget(pkg); setCloneName(`${pkg.name}分身`); setCloneResult(null); };
  const closeClone = () => { setCloneTarget(null); setCloneResult(null); };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <h3 className="ui-title flex items-center gap-1.5 whitespace-nowrap"><Library className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 技能与模板库</h3>
          <InfoTip label="一键把岗位助手脱敏蒸馏为可复用模板；克隆出的新助手权限、空间、委托与飞书连接全部从零开始。">一键把岗位助手脱敏蒸馏为可复用模板；克隆出的新助手权限、空间、委托与飞书连接全部从零开始。</InfoTip>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Button variant="outline" size="xs" icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} strokeWidth={1.75} />} onClick={() => void load()}>刷新</Button>
          {canSubmit && (
            <>
              <Button size="xs" variant="soft" icon={<Sparkles className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => setWorkshopOpen(true)}>
                自建技能
              </Button>
              <Button size="xs" icon={<FlaskConical className="h-3.5 w-3.5" strokeWidth={1.75} />} disabled={distillCandidates.length === 0} onClick={() => { const first = distillCandidates[0]?.mount_id || ""; if (first) void openDistill(first); else toast.info("请先创建一个自己的助手"); }}>
                从我的助手蒸馏
              </Button>
            </>
          )}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[180px] flex-1">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[#8e8e93]" strokeWidth={1.75} />
          <Input className="ui-input-sm pl-8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="搜索技能包名称、摘要或标签" />
        </div>
        <div className="flex flex-wrap gap-1">
          {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
            <button key={key} type="button" onClick={() => setCategory(key)} className={cn("ui-chip ui-press border transition", category === key ? "border-[#0071e3]/30 bg-[#0071e3]/10 text-[#0062c4]" : "border-transparent hover:bg-black/[0.06]")}>
              {label}
            </button>
          ))}
        </div>
        <label className="flex items-center gap-1.5 text-xs text-[#666668]">
          <input type="checkbox" className="accent-[#0071e3]" checked={mine} onChange={(e) => setMine(e.target.checked)} /> 只看我的
        </label>
        {canReview && (
          <MenuSelect label="筛选技能包状态" value={viewMode} onChange={(v) => setViewMode(v as "published" | "pending_review" | "all")} options={[{ value: "published", label: "已上架" }, { value: "pending_review", label: "待审核投稿" }, { value: "all", label: "全部状态" }]} className="h-8 text-xs" />
        )}
      </div>
      {error && <p role="alert" className="rounded-xl border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>}
      {loading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3"> {[0, 1, 2].map((k) => <Skeleton key={k} className="h-44 rounded-2xl" />)} </div>
      ) : packages.length === 0 ? (
        <Card className="p-5">
          <EmptyState icon={Sparkles}>
            <p className="font-semibold text-slate-700">还没有符合条件的技能模板</p>
            <p className="text-xs text-slate-500">选择你自己的助手点击「蒸馏为模板」，或切换筛选查看待审核投稿。</p>
          </EmptyState>
        </Card>
      ) : (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {packages.map((pkg) => {
            const stripped = Array.isArray((pkg.redaction_report_json || {}).stripped_fields)
              ? ((pkg.redaction_report_json || {}).stripped_fields as string[]) : [];
            const editableOwn = pkg.author_user_id === currentUser.id && (pkg.status === "draft" || pkg.status === "rejected");
            return (
              <Card key={pkg.id} className="flex flex-col gap-2 p-4">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h4 className="truncate text-sm font-semibold text-[#111112]">{pkg.name}</h4>
                    <p className="mt-0.5 text-[11px] text-[#8e8e93]"> {CATEGORY_LABELS[pkg.category] || pkg.category} · 作者 {pkg.author_name || "同事"} · 已克隆 {pkg.clone_count} 次 </p>
                  </div>
                  <Badge tone={STATUS_TONES[pkg.status] || "gray"}>{STATUS_LABELS[pkg.status] || pkg.status}</Badge>
                </div>
                {pkg.summary && <p className="line-clamp-2 text-xs leading-5 text-[#666668]">{pkg.summary}</p>}
                <div className="flex flex-wrap gap-1.5">
                  <span className="ui-chip">技能 {pkg.skills_json?.length || 0}</span>
                  <span className="ui-chip">快捷语 {pkg.quick_prompts_json?.length || 0}</span>
                  <span className="ui-chip">巡检模板 {pkg.patrol_templates_json?.length || 0}</span>
                  <span className="ui-chip">v{pkg.version_num}</span>
                  {Boolean((pkg.engineering_spec_json as Record<string, unknown> | undefined)?.manifest) && (
                    <span className="ui-chip">
                      SHA256 {String(((pkg.engineering_spec_json as Record<string, Record<string, unknown>>)?.manifest?.bundle_sha256) || "").slice(0, 8)}
                    </span>
                  )}
                </div>
                {stripped.length > 0 && (
                  <p className="flex items-start gap-1 text-[11px] text-emerald-700">
                    <ShieldCheck className="mt-0.5 h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /> 已剥离私密字段：{stripped.join("、")}
                  </p>
                )}
                {pkg.tags_json?.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {pkg.tags_json.slice(0, 6).map((tag) => (
                      <span key={tag} className="rounded-full bg-[#0071e3]/[0.07] px-2 py-0.5 text-[11px] text-[#0062c4]">#{tag}</span>
                    ))}
                  </div>
                )}
                {pkg.review_note && <p className="rounded-lg bg-amber-50 px-2 py-1 text-[11px] text-amber-800">审核意见：{pkg.review_note}</p>}
                <div className="mt-auto flex flex-wrap items-center gap-1.5 border-t border-black/[0.05] pt-2">
                  {pkg.status === "published" && (
                    <Button size="xs" icon={<CopyPlus className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => openClone(pkg)}>一键克隆</Button>
                  )}
                  {canReview && pkg.status === "pending_review" && (
                    <>
                      <Button size="xs" icon={<CheckCircle2 className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={reviewBusy === pkg.id} onClick={() => void review(pkg, "approve")}>通过</Button>
                      <Button size="xs" variant="outline" disabled={reviewBusy === pkg.id} onClick={() => void review(pkg, "reject")}>驳回</Button>
                    </>
                  )}
                  {canReview && pkg.status === "published" && (
                    <Button size="xs" variant="outline" disabled={reviewBusy === pkg.id} onClick={() => void review(pkg, "archive")}>下架</Button>
                  )}
                  {editableOwn && (
                    <Button size="xs" variant="soft" icon={<Play className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={trialBusy === pkg.id} onClick={() => void trialOwn(pkg)}>个人试跑</Button>
                  )}
                  {pkg.author_user_id === currentUser.id && pkg.status === "published" && (
                    <Button size="xs" variant="outline" onClick={() => void bumpVersion(pkg)}>发新版</Button>
                  )}
                  {editableOwn && (
                    <Button size="xs" variant="danger" icon={<Trash2 className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void removeOwn(pkg)}>删除草稿</Button>
                  )}
                  {editableOwn && pkg.source_mount_id && (
                    <Button size="xs" variant="outline" onClick={() => void openDistill(pkg.source_mount_id!)}>继续编辑</Button>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}
      {distillOpen && (
        <Modal onClose={() => { if (!saving && !distillBusy) setDistillOpen(false); }} label="蒸馏为岗位模板" className="max-h-[90vh] max-w-3xl overflow-y-auto p-5">
          <div className="space-y-4">
            <div className="flex items-start justify-between gap-2">
              <div className="flex min-w-0 items-center gap-1.5">
                <h3 className="ui-title flex items-center gap-1.5 whitespace-nowrap"><FlaskConical className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 蒸馏为岗位模板</h3>
                <InfoTip label="只保留角色提示词、技能、快捷语与巡检模板；私密空间、模型密钥、连接密钥、飞书连接和记忆本永不进入模板。">只保留角色提示词、技能、快捷语与巡检模板；私密空间、模型密钥、连接密钥、飞书连接和记忆本永不进入模板。</InfoTip>
              </div>
              <Button size="xs" variant="outline" onClick={() => setDistillOpen(false)} disabled={saving || distillBusy}>关闭</Button>
            </div>
            {distillBusy && !preview ? (
              <Skeleton className="h-36 w-full rounded-xl" />
            ) : !preview || !draft ? (
              <p className="text-xs text-slate-500">正在读取助手配置…</p>
            ) : (
              <>
                <Field label="来源助手（仅可蒸馏本人拥有或有管理权限的助手）">
                  <Select className="ui-input-sm" value={distillMountId} disabled={distillBusy || saving} onChange={(e) => switchDistillSource(e.target.value)}>
                    {distillCandidates.map((agent) => <option key={agent.mount_id} value={agent.mount_id}>{agent.name}</option>)}
                  </Select>
                </Field>
                <div>
                  <p className="ui-group-label">已自动剥离字段</p>
                  <div className="mt-1.5 flex flex-wrap gap-1.5"> {preview.stripped_fields.map((field) => <span key={field} className="ui-chip">{field}</span>)} </div>
                </div>
                {findings.length > 0 ? (
                  <div className={cn("rounded-xl border p-3 text-[11px]", blocking ? "border-red-200 bg-red-50/70 text-red-800" : "border-amber-200 bg-amber-50/70 text-amber-800")}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="flex items-center gap-1 font-semibold">
                        <AlertTriangle className="h-3.5 w-3.5" strokeWidth={1.75} /> 敏感扫描命中 {findings.length} 处
                        {blocking ? "（含密钥/Token/带密码链接，禁止提交审核）" : "（可一键脱敏替换）"}
                      </span>
                      <Button size="xs" variant="outline" icon={<ShieldCheck className="h-3.5 w-3.5" strokeWidth={1.75} />} loading={distillBusy} onClick={() => void applyRedact()}>
                        {redactedApplied ? "再次脱敏预览" : "一键替换为脱敏占位符"}
                      </Button>
                    </div>
                    <ul className="mt-2 max-h-24 space-y-0.5 overflow-y-auto"> {findings.slice(0, 8).map((f, idx) => <li key={idx}>第 {f.line} 行 · {f.type} · {f.excerpt}</li>)} </ul>
                  </div>
                ) : (
                  <p className="flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-[11px] text-emerald-800">
                    <ShieldCheck className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} /> 敏感扫描通过：未发现手机号、邮箱、密钥、Token 或敏感关键词。
                  </p>
                )}
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="模板名称">
                    <Input className="ui-input-sm" value={draft.name} onChange={(e) => patchDraft({ name: e.target.value })} maxLength={120} />
                  </Field>
                  <Field label="分类">
                    <Select className="ui-input-sm" value={draft.category} onChange={(e) => patchDraft({ category: e.target.value })}>
                      {Object.entries(CATEGORY_LABELS).filter(([key]) => key !== "all").map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                    </Select>
                  </Field>
                </div>
                <Field label="一句话摘要">
                  <Input className="ui-input-sm" value={draft.summary} onChange={(e) => patchDraft({ summary: e.target.value })} maxLength={400} />
                </Field>
                <Field label="角色提示词 / ROLE.md 模板">
                  <Textarea className="ui-input-sm min-h-[96px]" value={draft.role_md_template} onChange={(e) => patchDraft({ role_md_template: e.target.value })} maxLength={20000} />
                </Field>
                <Field label="标签（顿号或逗号分隔）">
                  <Input className="ui-input-sm" value={(draft.tags_json || []).join("、")} placeholder="legal、合同审查" onChange={(e) => patchDraft({ tags_json: e.target.value.split(/[、,，]/).map((x) => x.trim()).filter(Boolean) })} />
                </Field>
                <div className="flex flex-wrap gap-x-4 gap-y-1 border-t border-black/[0.05] pt-3 text-[11px] text-[#666668]">
                  <span>技能：{(draft.skills_json || []).map((s) => s.title).join("、") || "无"}</span>
                  <span>快捷语：{(draft.quick_prompts_json || []).length} 条</span>
                  <span>巡检模板：{(draft.patrol_templates_json || []).length} 个（克隆后默认停用，需自行绑定空间）</span>
                </div>
                <label className="flex items-start gap-2 rounded-xl border border-black/[0.06] p-3 text-xs text-[#333336]">
                  <input type="checkbox" className="mt-0.5 accent-[#0071e3]" checked={confirmRedacted} onChange={(e) => setConfirmRedacted(e.target.checked)} />
                  <span>我已核对以上脱敏结果，确认不含公司私有资料、个人隐私或密钥，并同意提交公司技能库审核（克隆者权限/空间/委托均从零开始）。</span>
                </label>
                <div className="flex flex-wrap justify-end gap-2">
                  <Button variant="outline" loading={saving} onClick={() => void submitPackage(false)} disabled={saving}>保存草稿</Button>
                  <Button icon={<Upload className="h-4 w-4" strokeWidth={1.75} />} loading={saving} disabled={saving || blocking || !confirmRedacted} onClick={() => void submitPackage(true)}>提交审核</Button>
                </div>
              </>
            )}
          </div>
        </Modal>
      )}
      {cloneTarget && (
        <Modal onClose={() => { if (!cloneBusy) closeClone(); }} label="克隆岗位助手" className="max-h-[90vh] max-w-lg overflow-y-auto p-5">
          <div className="space-y-4">
            <div>
              <div className="flex items-center gap-1.5">
                <h3 className="ui-title whitespace-nowrap">一键克隆【{cloneTarget.name}】</h3>
                <InfoTip label="将创建一个属于你的全新个人助手：零空间授权、零委托授权、零飞书连接、独立新密钥；巡检模板为草稿状态，需你手动绑定空间并启用。">新建个人助手 · 零授权 · 草稿巡检</InfoTip>
              </div>
            </div>
            {cloneResult ? (
              <div className="space-y-2 rounded-xl bg-emerald-50/70 p-3 text-xs text-emerald-900">
                <p className="font-semibold">已生成新助手【{cloneResult.assistant_name}】</p>
                <ul className="list-disc space-y-1 pl-4"> {(cloneResult.next_steps || []).map((step, idx) => <li key={idx}>{step}</li>)} </ul>
                <div className="flex justify-end pt-1">
                  <Button size="xs" onClick={closeClone}>知道了</Button>
                </div>
              </div>
            ) : (
              <>
                <Field label="新助手名称">
                  <Input className="ui-input-sm" value={cloneName} onChange={(e) => setCloneName(e.target.value)} maxLength={120} placeholder="例如：我的法务合同助手" />
                </Field>
                <div className="flex justify-end gap-2">
                  <Button variant="outline" onClick={() => setCloneTarget(null)} disabled={cloneBusy}>取消</Button>
                  <Button loading={cloneBusy} icon={<CopyPlus className="h-4 w-4" strokeWidth={1.75} />} onClick={() => void submitClone()}>确认克隆</Button>
                </div>
              </>
            )}
          </div>
        </Modal>
      )}
      {workshopOpen && (
        <ChatSkillWorkshopModal
          token={token}
          onClose={() => setWorkshopOpen(false)}
          onCreated={() => void load(true)}
        />
      )}
    </div>
  );
}
