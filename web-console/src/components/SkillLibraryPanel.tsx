"use client";
import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  CopyPlus,
  FlaskConical,
  Library,
  RefreshCw,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, Input, Modal, Select, Skeleton, cn, useToast } from "@/components/ui";
import { can } from "@/components/rbacLogic";
import { api } from "@/lib/api";
import type {
  AgentHubItem,
  DistillPreviewResult,
  DistillDraft,
  SkillCloneResult,
  SkillFinding,
  SkillPackage,
  User,
} from "@/lib/types";

const CATEGORY_LABELS: Record<string, string> = {
  all: "全部",
  legal: "法务",
  sales: "销售",
  rd: "研发",
  design: "设计",
  ops: "运营",
  general: "通用",
};
const STATUS_LABELS: Record<string, string> = {
  draft: "草稿",
  pending_review: "待审核",
  published: "已上架",
  rejected: "已驳回",
  archived: "已归档",
};
const STATUS_TONES: Record<string, string> = {
  draft: "gray",
  pending_review: "amber",
  published: "green",
  rejected: "red",
  archived: "gray",
};

interface SkillLibraryPanelProps {
  token: string;
  currentUser: User;
  agents?: AgentHubItem[];
  initialDistillMountId?: string | null;
  onCloned?: (result: SkillCloneResult) => void;
}

export function SkillLibraryPanel({
  token,
  currentUser,
  agents,
  initialDistillMountId,
  onCloned,
}: SkillLibraryPanelProps) {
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

  useEffect(() => {
    if (agents) setMyAgents(agents);
  }, [agents]);

  useEffect(() => {
    if (!agents) {
      api
        .listAgentHub(token)
        .then((rows) => setMyAgents(Array.isArray(rows) ? rows : []))
        .catch(() => {});
    }
  }, [agents, token]);

  const load = useCallback(
    async (silent = false) => {
      if (!silent) setRefreshing(true);
      try {
        const status = viewMode === "pending_review" ? "pending_review" : viewMode === "all" ? "all" : "published";
        const params: { status: string; mine?: boolean; category?: string; q?: string } = { status };
        if (mine) {
          params.mine = true;
          if (viewMode === "published") params.status = "all";
        }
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
    },
    [token, viewMode, mine, category, q, toast],
  );

  useEffect(() => {
    setLoading(true);
    load().finally(() => setLoading(false));
  }, [load]);

  const openDistill = useCallback(
    async (mountId: string) => {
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
    },
    [token, toast],
  );

  useEffect(() => {
    if (initialDistillMountId) void openDistill(initialDistillMountId);
  }, [initialDistillMountId, openDistill]);

  const applyRedact = async () => {
    if (!distillMountId || distillBusy) return;
    setDistillBusy(true);
    try {
      const res = await api.distillPreview(token, distillMountId, true);
      setPreview(res);
      setDraft(res.draft);
      setRedactedApplied(true);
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
    if (!draft.name.trim()) {
      toast.error("请填写技能包名称");
      return;
    }
    if (forReview && blocking) {
      toast.error("检测到疑似密钥 / Token / 带密码链接，请先点击一键脱敏或手工清除");
      return;
    }
    if (forReview && !confirmRedacted) {
      toast.error("请先勾选确认已核对脱敏结果");
      return;
    }
    setSaving(true);
    try {
      await api.saveSkillPackage(token, {
        name: draft.name,
        category: draft.category,
        summary: draft.summary,
        source_mount_id: preview?.source_mount_id || null,
        role_preset: draft.role_preset,
        role_md_template: draft.role_md_template,
        skills_json: draft.skills_json,
        quick_prompts_json: draft.quick_prompts_json,
        patrol_templates_json: draft.patrol_templates_json,
        recommended_model_slot: draft.recommended_model_slot,
        tags_json: draft.tags_json,
        confirm_redacted: confirmRedacted,
        submit_for_review: forReview,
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
    if (!cloneName.trim()) {
      toast.error("请填写新助手名称");
      return;
    }
    setCloneBusy(true);
    try {
      const res = await api.cloneSkillPackage(token, cloneTarget.id, cloneName.trim());
      setCloneResult(res);
      toast.success(`已克隆生成【${res.assistant_name}】，权限/抽屉/委托从零开始`);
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
      const input =
        typeof window !== "undefined"
          ? window.prompt(decision === "reject" ? "驳回原因（可选）" : "归档说明（可选）", "")
          : "";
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

  const distillCandidates = useMemo(() => myAgents.filter((agent) => agent.mount_id), [myAgents]);

  return (
    <div className="space-y-3">
      <Card className="p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="min-w-0">
            <h3 className="flex items-center gap-1.5 text-[15px] font-bold text-slate-900">
              <Library className="h-4 w-4 text-blue-600" /> 技能与模板库
            </h3>
            <p className="mt-0.5 text-[11px] text-slate-500">
              一键把岗位助手脱敏蒸馏为可复用模板；克隆出的新助手权限、抽屉、委托与飞书凭证全部从零开始。
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Button
              variant="outline"
              size="xs"
              icon={<RefreshCw className={cn("h-3.5 w-3.5", refreshing && "animate-spin")} />}
              onClick={() => void load()}
            >
              刷新
            </Button>
            {canSubmit && (
              <Button
                size="xs"
                icon={<FlaskConical className="h-3.5 w-3.5" />}
                disabled={distillCandidates.length === 0}
                onClick={() => {
                  const first = distillCandidates[0]?.mount_id || "";
                  if (first) void openDistill(first);
                  else toast.info("请先创建一个自己的助手");
                }}
              >
                从我的助手蒸馏
              </Button>
            )}
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <div className="relative min-w-[180px] flex-1">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-400" />
            <Input
              className="ui-input-sm pl-8"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              placeholder="搜索技能包名称、摘要或标签"
            />
          </div>
          <div className="flex flex-wrap gap-1">
            {Object.entries(CATEGORY_LABELS).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setCategory(key)}
                className={cn(
                  "rounded-full border px-2.5 py-1 text-[11px] font-semibold transition",
                  category === key
                    ? "border-blue-400 bg-blue-50 text-blue-700"
                    : "border-slate-200 bg-white text-slate-600 hover:border-blue-300",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <label className="flex items-center gap-1.5 text-[11px] text-slate-600">
            <input type="checkbox" checked={mine} onChange={(event) => setMine(event.target.checked)} /> 只看我的
          </label>
          {canReview && (
            <Select
              aria-label="筛选技能包状态"
              className="ui-input-sm w-auto"
              value={viewMode}
              onChange={(event) => setViewMode(event.target.value as "published" | "pending_review" | "all")}
            >
              <option value="published">已上架</option>
              <option value="pending_review">待审核投稿</option>
              <option value="all">全部状态</option>
            </Select>
          )}
        </div>
        {error && (
          <p role="alert" className="mt-2 rounded-lg border border-red-200 bg-red-50 p-2 text-xs text-red-700">
            {error}
          </p>
        )}
      </Card>

      {loading ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((k) => (
            <Skeleton key={k} className="h-44 rounded-xl" />
          ))}
        </div>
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
              ? ((pkg.redaction_report_json || {}).stripped_fields as string[])
              : [];
            const isOwn = pkg.author_user_id === currentUser.id;
            return (
              <Card key={pkg.id} className="flex flex-col gap-2 p-3.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <h4 className="truncate text-sm font-bold text-slate-900">{pkg.name}</h4>
                    <p className="mt-0.5 text-[11px] text-slate-500">
                      {CATEGORY_LABELS[pkg.category] || pkg.category} · 作者 {pkg.author_name || "同事"} · 已克隆{" "}
                      {pkg.clone_count} 次
                    </p>
                  </div>
                  <Badge tone={STATUS_TONES[pkg.status] || "gray"}>{STATUS_LABELS[pkg.status] || pkg.status}</Badge>
                </div>
                {pkg.summary && <p className="line-clamp-2 text-xs text-slate-600">{pkg.summary}</p>}
                <div className="flex flex-wrap gap-1 text-[10px] text-slate-500">
                  <span className="rounded-full bg-slate-100 px-2 py-0.5">技能 {pkg.skills_json?.length || 0}</span>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5">
                    快捷语 {pkg.quick_prompts_json?.length || 0}
                  </span>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5">
                    巡检模板 {pkg.patrol_templates_json?.length || 0}
                  </span>
                  <span className="rounded-full bg-slate-100 px-2 py-0.5">v{pkg.version_num}</span>
                </div>
                {stripped.length > 0 && (
                  <p className="flex items-start gap-1 text-[10px] text-emerald-700">
                    <ShieldCheck className="mt-0.5 h-3 w-3 shrink-0" /> 已剥离私密字段：{stripped.join("、")}
                  </p>
                )}
                {pkg.tags_json?.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {pkg.tags_json.slice(0, 6).map((tag) => (
                      <span key={tag} className="rounded bg-blue-50 px-1.5 py-0.5 text-[10px] text-blue-700">
                        #{tag}
                      </span>
                    ))}
                  </div>
                )}
                {pkg.review_note && (
                  <p className="rounded-lg bg-amber-50 px-2 py-1 text-[11px] text-amber-800">
                    审核意见：{pkg.review_note}
                  </p>
                )}
                <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-1">
                  {pkg.status === "published" && (
                    <Button
                      size="xs"
                      icon={<CopyPlus className="h-3.5 w-3.5" />}
                      onClick={() => {
                        setCloneTarget(pkg);
                        setCloneName(`${pkg.name}分身`);
                        setCloneResult(null);
                      }}
                    >
                      一键克隆
                    </Button>
                  )}
                  {canReview && pkg.status === "pending_review" && (
                    <>
                      <Button
                        size="xs"
                        icon={<CheckCircle2 className="h-3.5 w-3.5" />}
                        loading={reviewBusy === pkg.id}
                        onClick={() => void review(pkg, "approve")}
                      >
                        通过
                      </Button>
                      <Button
                        size="xs"
                        variant="outline"
                        disabled={reviewBusy === pkg.id}
                        onClick={() => void review(pkg, "reject")}
                      >
                        驳回
                      </Button>
                    </>
                  )}
                  {canReview && pkg.status === "published" && (
                    <Button
                      size="xs"
                      variant="outline"
                      disabled={reviewBusy === pkg.id}
                      onClick={() => void review(pkg, "archive")}
                    >
                      下架
                    </Button>
                  )}
                  {isOwn && (pkg.status === "draft" || pkg.status === "rejected") && (
                    <Button
                      size="xs"
                      variant="danger"
                      icon={<Trash2 className="h-3.5 w-3.5" />}
                      onClick={() => void removeOwn(pkg)}
                    >
                      删除草稿
                    </Button>
                  )}
                  {isOwn && (pkg.status === "draft" || pkg.status === "rejected") && pkg.source_mount_id && (
                    <Button size="xs" variant="outline" onClick={() => void openDistill(pkg.source_mount_id!)}>
                      继续编辑
                    </Button>
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {distillOpen && (
        <Modal
          onClose={() => {
            if (!saving && !distillBusy) setDistillOpen(false);
          }}
          label="蒸馏为岗位模板"
          className="max-w-3xl"
        >
          <div className="space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h3 className="flex items-center gap-1.5 text-base font-bold text-slate-900">
                  <FlaskConical className="h-4 w-4 text-blue-600" /> 蒸馏为岗位模板（全自动剥离私密信息）
                </h3>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  只保留角色提示词、技能、快捷语与巡检模板；私密抽屉、模型密钥、Token、飞书凭证和记忆本永不进入模板。
                </p>
              </div>
              <Button
                size="xs"
                variant="outline"
                onClick={() => setDistillOpen(false)}
                disabled={saving || distillBusy}
              >
                关闭
              </Button>
            </div>
            {distillBusy && !preview ? (
              <Skeleton className="h-36 w-full" />
            ) : !preview || !draft ? (
              <p className="text-xs text-slate-500">正在读取助手配置…</p>
            ) : (
              <>
                <Field label="来源助手（仅可蒸馏本人拥有或有管理权限的助手）">
                  <Select
                    className="ui-input-sm"
                    value={distillMountId}
                    disabled={distillBusy || saving}
                    onChange={(event) => {
                      const id = event.target.value;
                      if (id) {
                        setDistillMountId(id);
                        setPreview(null);
                        setDraft(null);
                        setDistillBusy(true);
                        api
                          .distillPreview(token, id, false)
                          .then((res) => {
                            setPreview(res);
                            setDraft(res.draft);
                            setRedactedApplied(false);
                            setConfirmRedacted(false);
                          })
                          .catch((err) => toast.error((err as Error).message || "蒸馏预览失败"))
                          .finally(() => setDistillBusy(false));
                      }
                    }}
                  >
                    {distillCandidates.map((agent) => (
                      <option key={agent.mount_id} value={agent.mount_id}>
                        {agent.name}
                      </option>
                    ))}
                  </Select>
                </Field>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-2.5 text-[11px] text-slate-600">
                  <div className="font-semibold text-slate-800">已自动剥离字段</div>
                  <div className="mt-1 flex flex-wrap gap-1">
                    {preview.stripped_fields.map((field) => (
                      <span
                        key={field}
                        className="rounded-full bg-white px-2 py-0.5 text-[10px] text-slate-600 shadow-sm"
                      >
                        {field}
                      </span>
                    ))}
                  </div>
                </div>
                {findings.length > 0 ? (
                  <div
                    className={cn(
                      "rounded-xl border p-2.5 text-[11px]",
                      blocking
                        ? "border-red-200 bg-red-50 text-red-800"
                        : "border-amber-200 bg-amber-50 text-amber-800",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex items-center gap-1 font-semibold">
                        <AlertTriangle className="h-3.5 w-3.5" /> 敏感扫描命中 {findings.length} 处
                        {blocking ? "（含密钥/Token/带密码链接，禁止提交审核）" : "（可一键脱敏替换）"}
                      </span>
                      <Button
                        size="xs"
                        variant="outline"
                        icon={<ShieldCheck className="h-3 w-3" />}
                        loading={distillBusy}
                        onClick={() => void applyRedact()}
                      >
                        {redactedApplied ? "再次脱敏预览" : "一键替换为脱敏占位符"}
                      </Button>
                    </div>
                    <ul className="mt-1.5 max-h-24 space-y-0.5 overflow-y-auto">
                      {findings.slice(0, 8).map((f, idx) => (
                        <li key={idx}>
                          第 {f.line} 行 · {f.type} · {f.excerpt}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : (
                  <p className="flex items-center gap-1 rounded-xl border border-emerald-200 bg-emerald-50 p-2 text-[11px] text-emerald-800">
                    <ShieldCheck className="h-3.5 w-3.5" /> 敏感扫描通过：未发现手机号、邮箱、密钥、Token 或敏感关键词。
                  </p>
                )}
                <div className="grid gap-2.5 sm:grid-cols-2">
                  <Field label="模板名称">
                    <Input
                      className="ui-input-sm"
                      value={draft.name}
                      onChange={(event) => patchDraft({ name: event.target.value })}
                      maxLength={120}
                    />
                  </Field>
                  <Field label="分类">
                    <Select
                      className="ui-input-sm"
                      value={draft.category}
                      onChange={(event) => patchDraft({ category: event.target.value })}
                    >
                      {Object.entries(CATEGORY_LABELS)
                        .filter(([key]) => key !== "all")
                        .map(([key, label]) => (
                          <option key={key} value={key}>
                            {label}
                          </option>
                        ))}
                    </Select>
                  </Field>
                </div>
                <Field label="一句话摘要">
                  <Input
                    className="ui-input-sm"
                    value={draft.summary}
                    onChange={(event) => patchDraft({ summary: event.target.value })}
                    maxLength={400}
                  />
                </Field>
                <Field label="角色提示词 / ROLE.md 模板">
                  <textarea
                    className="ui-input-sm min-h-[96px] w-full"
                    value={draft.role_md_template}
                    onChange={(event) => patchDraft({ role_md_template: event.target.value })}
                    maxLength={20000}
                  />
                </Field>
                <Field label="标签（顿号或逗号分隔）">
                  <Input
                    className="ui-input-sm"
                    value={(draft.tags_json || []).join("、")}
                    onChange={(event) =>
                      patchDraft({
                        tags_json: event.target.value
                          .split(/[、,，]/)
                          .map((x) => x.trim())
                          .filter(Boolean),
                      })
                    }
                    placeholder="legal、合同审查"
                  />
                </Field>
                <div className="grid gap-2 text-[11px] text-slate-600 sm:grid-cols-3">
                  <div className="rounded-lg border border-slate-200 p-2">
                    技能：{(draft.skills_json || []).map((s) => s.title).join("、") || "无"}
                  </div>
                  <div className="rounded-lg border border-slate-200 p-2">
                    快捷语：{(draft.quick_prompts_json || []).length} 条
                  </div>
                  <div className="rounded-lg border border-slate-200 p-2">
                    巡检模板：{(draft.patrol_templates_json || []).length} 个（克隆后默认停用，需自行绑定抽屉）
                  </div>
                </div>
                <label className="flex items-start gap-2 rounded-lg border border-slate-200 p-2 text-xs text-slate-700">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={confirmRedacted}
                    onChange={(event) => setConfirmRedacted(event.target.checked)}
                  />
                  <span>
                    我已核对以上脱敏结果，确认不含公司私有资料、个人隐私或密钥，并同意提交公司技能库审核（克隆者权限/抽屉/委托均从零开始）。
                  </span>
                </label>
                <div className="flex flex-wrap justify-end gap-2">
                  <Button
                    variant="outline"
                    loading={saving}
                    onClick={() => void submitPackage(false)}
                    disabled={saving}
                  >
                    保存草稿
                  </Button>
                  <Button
                    icon={<Upload className="h-4 w-4" />}
                    loading={saving}
                    disabled={saving || blocking || !confirmRedacted}
                    onClick={() => void submitPackage(true)}
                  >
                    提交审核
                  </Button>
                </div>
              </>
            )}
          </div>
        </Modal>
      )}

      {cloneTarget && (
        <Modal
          onClose={() => {
            if (!cloneBusy) {
              setCloneTarget(null);
              setCloneResult(null);
            }
          }}
          label="克隆岗位助手"
          className="max-w-lg"
        >
          <div className="space-y-3">
            <div>
              <h3 className="text-base font-bold text-slate-900">一键克隆【{cloneTarget.name}】</h3>
              <p className="mt-0.5 text-[11px] text-slate-500">
                将创建一个属于你的全新个人助手：零抽屉授权、零委托授权、零飞书凭证、独立新
                Token；巡检模板为草稿状态，需你手动绑定抽屉并启用。
              </p>
            </div>
            {cloneResult ? (
              <div className="space-y-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-900">
                <p className="font-semibold">已生成新助手【{cloneResult.assistant_name}】</p>
                <ul className="list-disc space-y-1 pl-4">
                  {(cloneResult.next_steps || []).map((step, idx) => (
                    <li key={idx}>{step}</li>
                  ))}
                </ul>
                <div className="flex justify-end gap-2 pt-1">
                  <Button
                    size="xs"
                    onClick={() => {
                      setCloneTarget(null);
                      setCloneResult(null);
                    }}
                  >
                    知道了
                  </Button>
                </div>
              </div>
            ) : (
              <>
                <Field label="新助手名称">
                  <Input
                    className="ui-input-sm"
                    value={cloneName}
                    onChange={(event) => setCloneName(event.target.value)}
                    maxLength={120}
                    placeholder="例如：我的法务合同助手"
                  />
                </Field>
                <div className="flex justify-end gap-2">
                  <Button variant="outline" onClick={() => setCloneTarget(null)} disabled={cloneBusy}>
                    取消
                  </Button>
                  <Button
                    loading={cloneBusy}
                    icon={<CopyPlus className="h-4 w-4" />}
                    onClick={() => void submitClone()}
                  >
                    确认克隆
                  </Button>
                </div>
              </>
            )}
          </div>
        </Modal>
      )}
    </div>
  );
}
