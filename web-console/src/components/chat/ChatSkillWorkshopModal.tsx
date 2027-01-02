"use client";
import React, { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Play, ShieldCheck, Sparkles, Upload } from "lucide-react";
import { Badge, Button, CloseButton, Field, Input, Modal, Select, Textarea, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { SkillPackage, SkillTrialResult, SkillWorkshopPreflight } from "@/lib/types";

const SCOPE_OPTIONS = [
  { key: "kb:search", label: "知识库检索（只读 · 推荐）" },
  { key: "file:read", label: "读取文档摘要与血缘（只读）" },
  { key: "collab:read", label: "读取协作任务与目标（只读）" },
  { key: "collab:propose", label: "起草协作计划提案（需审批）" },
] as const;

const CATEGORIES = [
  ["general", "通用"],
  ["ops", "运营"],
  ["rd", "研发"],
  ["sales", "销售"],
  ["legal", "法务"],
  ["design", "设计"],
] as const;

export interface ChatSkillWorkshopModalProps {
  token: string;
  initialName?: string;
  initialSopText?: string;
  onClose: () => void;
  onCreated?: (pkg: SkillPackage) => void;
}

export function ChatSkillWorkshopModal({
  token,
  initialName = "",
  initialSopText = "",
  onClose,
  onCreated,
}: ChatSkillWorkshopModalProps) {
  const toast = useToast();
  const [name, setName] = useState(initialName.trim().slice(0, 60) || "岗位标准技能");
  const [category, setCategory] = useState("general");
  const [summary, setSummary] = useState("");
  const [entrypointMd, setEntrypointMd] = useState("");
  const [sopBody, setSopBody] = useState(initialSopText.trim());
  const [roleMd, setRoleMd] = useState("");
  const [scopes, setScopes] = useState<string[]>(["kb:search"]);
  const [posText, setPosText] = useState("");
  const [negText, setNegText] = useState("");
  const [preflight, setPreflight] = useState<SkillWorkshopPreflight | null>(null);
  const [trialResult, setTrialResult] = useState<SkillTrialResult | null>(null);
  const [savedPkg, setSavedPkg] = useState<SkillPackage | null>(null);
  const [confirmSafe, setConfirmSafe] = useState(false);
  const [busy, setBusy] = useState<"scaffold" | "preflight" | "trial" | "submit" | null>(null);

  const runScaffold = async (seedName: string, seedSop: string) => {
    setBusy("scaffold");
    try {
      const res = await api.scaffoldSkillWorkshop(token, {
        name: seedName.trim() || "岗位标准技能",
        sop_text: seedSop.trim() || "1. 核对输入素材\n2. 按统一结构输出结论与风险清单",
        category,
        required_scopes: scopes,
      });
      setName(res.draft.name);
      setSummary(res.draft.summary);
      setRoleMd(res.draft.role_md_template);
      setEntrypointMd(res.draft.engineering_spec.entrypoint_md);
      setSopBody(res.draft.skills_json?.[0]?.content_md || seedSop);
      setScopes(res.draft.engineering_spec.required_scopes || ["kb:search"]);
      setPosText((res.draft.engineering_spec.evals?.positive_cases || []).join("\n"));
      setNegText((res.draft.engineering_spec.evals?.negative_cases || []).join("\n"));
      setPreflight(res.preflight);
    } catch (err) {
      toast.error((err as Error).message || "生成技能脚手架失败");
    } finally {
      setBusy(null);
    }
  };

  useEffect(() => {
    void runScaffold(initialName, initialSopText);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const currentEvals = () => ({
    positive_cases: posText.split("\n").map((s) => s.trim()).filter(Boolean),
    negative_cases: negText.split("\n").map((s) => s.trim()).filter(Boolean),
  });

  const currentSkillsJson = () => [
    {
      id: name.trim().toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 48) || "custom-sop",
      title: name.trim() || "自建技能",
      content_md: sopBody,
    },
  ];

  const runPreflight = async (): Promise<SkillWorkshopPreflight | null> => {
    setBusy("preflight");
    try {
      const res = await api.preflightSkillWorkshop(token, {
        slug: currentSkillsJson()[0].id,
        version_num: savedPkg ? savedPkg.version_num : 1,
        entrypoint_md: entrypointMd,
        role_md_template: roleMd,
        skills_json: currentSkillsJson(),
        required_scopes: scopes,
        evals: currentEvals(),
      });
      setPreflight(res);
      if (res.valid) toast.success("静态安全体检与路由考卷全部通过");
      else toast.error(`体检未通过（${res.errors.length} 项）`);
      return res;
    } catch (err) {
      toast.error((err as Error).message || "静态体检失败");
      return null;
    } finally {
      setBusy(null);
    }
  };

  const saveAndTrial = async () => {
    if (!name.trim() || busy) return;
    setBusy("trial");
    try {
      const pkg = await api.saveSkillPackage(token, {
        package_id: savedPkg?.id || null,
        name: name.trim(),
        category,
        summary: summary.trim() || `自建技能：${name.trim()}`,
        role_preset: "default",
        role_md_template: roleMd,
        skills_json: currentSkillsJson(),
        quick_prompts_json: currentEvals().positive_cases.slice(0, 3),
        tags_json: [name.trim().slice(0, 20)],
        engineering_spec: {
          entrypoint_md: entrypointMd,
          required_scopes: scopes,
          evals: currentEvals(),
        },
        confirm_redacted: confirmSafe,
        submit_for_review: false,
      });
      setSavedPkg(pkg);
      onCreated?.(pkg);
      const trial = await api.trialSkillPackage(token, pkg.id, currentEvals().positive_cases.slice(0, 3));
      setTrialResult(trial);
      toast.success("已保存为个人草稿并完成本人试跑（未对他人公开）");
    } catch (err) {
      toast.error((err as Error).message || "个人草稿保存或试跑失败");
    } finally {
      setBusy(null);
    }
  };

  const submitForPrReview = async () => {
    if (!name.trim() || busy) return;
    if (!confirmSafe) {
      toast.error("请先确认已核对静态体检且不含敏感凭据");
      return;
    }
    setBusy("submit");
    try {
      const pkg = await api.saveSkillPackage(token, {
        package_id: savedPkg?.id || null,
        name: name.trim(),
        category,
        summary: summary.trim() || `自建技能：${name.trim()}`,
        role_preset: "default",
        role_md_template: roleMd,
        skills_json: currentSkillsJson(),
        quick_prompts_json: currentEvals().positive_cases.slice(0, 3),
        tags_json: [name.trim().slice(0, 20)],
        engineering_spec: {
          entrypoint_md: entrypointMd,
          required_scopes: scopes,
          evals: currentEvals(),
        },
        confirm_redacted: true,
        submit_for_review: true,
      });
      setSavedPkg(pkg);
      onCreated?.(pkg);
      toast.success("已提交公司技能库 PR 审核，管理员通过后全员可见");
      onClose();
    } catch (err) {
      toast.error((err as Error).message || "提交公司审核失败");
    } finally {
      setBusy(null);
    }
  };

  const toggleScope = (key: string) => {
    setScopes((prev) => (prev.includes(key) ? prev.filter((x) => x !== key) : [...prev, key]));
  };

  return (
    <Modal label="自建技能工坊" className="max-h-[90vh] max-w-3xl overflow-y-auto p-5" onClose={() => { if (!busy) onClose(); }}>
      <div className="space-y-4">
        <div className="flex items-start justify-between gap-2">
          <div>
            <h3 className="ui-title flex items-center gap-1.5">
              <Sparkles className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
              自建技能工坊（个人试用 → PR 审核上架）
            </h3>
            <p className="mt-0.5 text-xs text-[#6e6e73]">
              自动生成四件套规范（三段式触发规则、≤30 行入口、最小权限、正反例考卷与 .env 密钥体检），先自己试跑再提交公司审核。
            </p>
          </div>
          <CloseButton onClick={onClose} disabled={busy !== null} />
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="技能名称">
            <Input className="ui-input-sm" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
          </Field>
          <Field label="技能分类">
            <Select className="ui-input-sm" value={category} onChange={(e) => setCategory(e.target.value)}>
              {CATEGORIES.map(([val, label]) => <option key={val} value={val}>{label}</option>)}
            </Select>
          </Field>
        </div>

        <Field label="ENTRYPOINT.md（≤30 行 · 必须包含「用于 / 仅当 / 不要用于」三段）">
          <Textarea className="ui-input-sm min-h-[120px] font-mono text-xs" value={entrypointMd} onChange={(e) => setEntrypointMd(e.target.value)} />
        </Field>

        <Field label="技能 SOP 操作步骤正文">
          <Textarea className="ui-input-sm min-h-[96px]" value={sopBody} onChange={(e) => setSopBody(e.target.value)} />
        </Field>

        <div>
          <p className="ui-label">最小权限声明（禁止申请管理或通配权限）</p>
          <div className="mt-1.5 flex flex-wrap gap-2">
            {SCOPE_OPTIONS.map((opt) => {
              const checked = scopes.includes(opt.key);
              return (
                <label key={opt.key} className={cn("flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs", checked ? "border-[#0071e3]/40 bg-[#0071e3]/10 text-[#0062c4]" : "border-black/[0.08] text-[#515154]")}>
                  <input type="checkbox" className="accent-[#0071e3]" checked={checked} onChange={() => toggleScope(opt.key)} />
                  <span>{opt.label}</span>
                </label>
              );
            })}
          </div>
        </div>

        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="正例考卷（每行 1 条，应触发该技能）">
            <Textarea className="ui-input-sm min-h-[70px] text-xs" value={posText} onChange={(e) => setPosText(e.target.value)} />
          </Field>
          <Field label="反例考卷（每行 1 条，严禁误触发）">
            <Textarea className="ui-input-sm min-h-[70px] text-xs" value={negText} onChange={(e) => setNegText(e.target.value)} />
          </Field>
        </div>

        {preflight && (
          <div className={cn("rounded-xl border p-3 text-xs", preflight.valid ? "border-emerald-200 bg-emerald-50/70 text-emerald-900" : "border-red-200 bg-red-50/70 text-red-800")}>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-semibold">
                {preflight.valid ? <CheckCircle2 className="h-4 w-4 text-emerald-600" /> : <AlertTriangle className="h-4 w-4 text-red-600" />}
                {preflight.valid ? "静态安全体检与路由考卷通过" : "静态体检未通过，已拦截提交"}
              </span>
              <div className="flex flex-wrap items-center gap-1.5">
                <Badge tone="gray">入口 {preflight.entrypoint_lines}/30 行</Badge>
                <Badge tone={preflight.eval_report.all_passed ? "green" : "red"}>
                  考卷 {preflight.eval_report.passed}/{preflight.eval_report.total}
                </Badge>
                {preflight.manifest?.bundle_sha256 && (
                  <Badge tone="blue">SHA256 {preflight.manifest.bundle_sha256.slice(0, 10)}</Badge>
                )}
              </div>
            </div>
            {preflight.errors.length > 0 && (
              <ul className="mt-2 list-disc space-y-0.5 pl-4">
                {preflight.errors.map((err, i) => <li key={i}>{err}</li>)}
              </ul>
            )}
          </div>
        )}

        {trialResult && (
          <div className="rounded-xl border border-blue-200 bg-blue-50/60 p-3 text-xs text-blue-950">
            <p className="font-semibold">个人草稿试跑结果（仅自己可见 · v{trialResult.version_num}）</p>
            <ul className="mt-1.5 space-y-1">
              {trialResult.results.map((r, i) => (
                <li key={i} className="flex items-center gap-2">
                  <Badge tone={r.triggered ? "green" : "amber"}>{r.triggered ? "命中触发" : "未触发"}</Badge>
                  <span className="truncate">{r.query}</span>
                  <span className="text-[11px] text-[#6e6e73]">· {r.reason}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        <label className="flex items-start gap-2 rounded-xl border border-black/[0.06] p-3 text-xs text-[#333336]">
          <input type="checkbox" className="mt-0.5 accent-[#0071e3]" checked={confirmSafe} onChange={(e) => setConfirmSafe(e.target.checked)} />
          <span>我确认该技能不含密钥、.env 凭据或公司私有数据，且遵循最小权限原则，可提交公司技能库审核。</span>
        </label>

        <div className="flex flex-wrap items-center justify-end gap-2">
          <Button variant="outline" size="sm" icon={<ShieldCheck className="h-3.5 w-3.5" />} loading={busy === "preflight"} disabled={busy !== null} onClick={() => void runPreflight()}>
            静态体检与路由评测
          </Button>
          <Button variant="soft" size="sm" icon={<Play className="h-3.5 w-3.5" />} loading={busy === "trial"} disabled={busy !== null} onClick={() => void saveAndTrial()}>
            保存个人草稿并试跑
          </Button>
          <Button size="sm" icon={<Upload className="h-3.5 w-3.5" />} loading={busy === "submit"} disabled={busy !== null || !confirmSafe || Boolean(preflight && !preflight.valid)} onClick={() => void submitForPrReview()}>
            提交公司 PR 审核
          </Button>
        </div>
      </div>
    </Modal>
  );
}
