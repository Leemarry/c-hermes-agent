"use client";
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Badge, Button, Card, Field, InfoTip, Input, Select } from "@/components/ui";
import { api } from "@/lib/api";
import type { Collection, CollectionGrant, Department, User, UserGroup } from "@/lib/types";
const roles = { owner: "空间主", viewer_preview: "仅在线预览", viewer_download: "只读可下载", editor: "协作者", maintainer: "协管员", collection_scoped: "仅限授权目录" };
const capabilities: Record<string, string> = { view_meta: "查看目录", preview: "在线预览", download: "下载原件", upload: "上传文件", edit_own: "编辑本人文件", edit_any: "编辑他人文件", manage_collection: "管理分类", invite_member: "邀请成员", kick_member: "移除成员", approve_access: "审批申请", manage_quota: "管理配额" };
const subjectLabels = { user: "员工", department: "部门", group: "用户组" };
const roleLabel = (role: string) => roles[role as keyof typeof roles] ?? "受限角色";
const errorText = (error: unknown) => (error instanceof Error ? error.message : "请求失败，请重试");
interface Props {
  token: string; collections: Collection[]; selectedCollectionId: string | null; currentUser: User; ownerId: string;
  users: User[]; departments: Department[]; groups: UserGroup[]; capabilities: string[]; revision: number;
}
type Subjects = Record<CollectionGrant["subject_type"], { id: string; name: string }[]>;
type Form = { kind: CollectionGrant["subject_type"]; subjectId: string; effect: CollectionGrant["effect"]; role: string; days: string; overrides: Record<string, boolean> };
function SelectField({ label, value, onChange, disabled, required, className, children }: {
  label: string; value: string; onChange: (value: string) => void; disabled?: boolean; required?: boolean; className?: string; children: ReactNode;
}) {
  return <Field label={label} className={className}><Select aria-label={label} value={value} required={required} disabled={disabled} onChange={(e) => onChange(e.target.value)}>{children}</Select></Field>;
}
export function CollectionPermissions({ token, collections, selectedCollectionId, currentUser, ownerId,
  users, departments, groups, capabilities: allowedCaps, revision }: Props) {
  const [selection, setSelection] = useState(selectedCollectionId ?? "");
  const visible = collections.filter((collection) => collection.has_access);
  const chosen = visible.find((collection) => collection.id === selection) ?? visible[0];
  const subjects: Subjects = {
    user: users.filter((u) => u.id !== currentUser.id && u.id !== ownerId).map((u) => ({ id: u.id, name: `${u.display_name} (@${u.username})` })), department: departments, group: groups,
  };
  return (
    <Card className="min-w-0 p-5 lg:col-span-3" aria-label="子分类独立权限">
      <div className="flex items-center gap-1.5">
        <h3 className="ui-title whitespace-nowrap">子分类独立权限</h3>
        <InfoTip label="分类默认继承空间权限。放行可新增访问能力，阻止优先生效，空间创建者始终可访问。">分类默认继承空间权限。放行可新增访问能力，阻止优先生效，空间创建者始终可访问。</InfoTip>
      </div>
      {chosen ? (<>
        <SelectField label="选择子分类" className="mt-4 max-w-sm" value={chosen.id} onChange={setSelection}>{visible.map((collection) => <option key={collection.id} value={collection.id}>{collection.name}</option>)}</SelectField>
        <RuleEditor key={chosen.id} token={token} collectionId={chosen.id} subjects={subjects} actorId={currentUser.id} allowedCaps={allowedCaps} revision={revision} />
      </>) : <p className="mt-4 text-sm text-[#8e8e93]">当前没有可管理的子分类。</p>}
    </Card>
  );
}
function RuleEditor({ token, collectionId, subjects, actorId, allowedCaps, revision }: {
  token: string; collectionId: string; subjects: Subjects; actorId: string; allowedCaps: string[]; revision: number;
}) {
  const [rules, setRules] = useState<CollectionGrant[] | null>(null);
  const [reload, setReload] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState<{ error: boolean; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState<Form>({ kind: "user", subjectId: "", effect: "allow", role: "viewer_preview", days: "", overrides: {} });
  const patch = (next: Partial<Form>) => setForm((prev) => ({ ...prev, ...next }));
  useEffect(() => {
    let active = true; setRules(null); setLoadError("");
    api.listCollectionGrants(token, collectionId).then((result) => { if (active) setRules(result); }, (error: unknown) => { if (active) setLoadError(errorText(error)); });
    return () => { active = false; }; }, [token, collectionId, revision, reload]);
  async function mutate(action: () => Promise<unknown>, outcome: string) {
    if (busy) return;
    setBusy(true); setNotice(null);
    try { await action(); setNotice({ error: false, text: outcome }); setRules(null); setReload((value) => value + 1); }
    catch (error) { setNotice({ error: true, text: errorText(error) }); }
    finally { setBusy(false); }
  }
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!form.subjectId) return;
    void mutate(() => api.saveCollectionGrant(token, collectionId, {
      subject_type: form.kind, subject_id: form.subjectId, effect: form.effect, role: form.effect === "allow" ? form.role : null,
      atomic_overrides: form.effect === "allow" ? form.overrides : {}, expires_days: form.days ? Number(form.days) : null,
    }), "分类规则已保存");
  }
  function edit(rule: CollectionGrant) {
    patch({ kind: rule.subject_type, subjectId: rule.subject_id, effect: rule.effect, role: rule.role ?? "viewer_preview", overrides: rule.atomic_overrides,
      days: rule.expires_at ? String(Math.max(1, Math.ceil((Date.parse(rule.expires_at) - Date.now()) / 86400000))) : "" });
  }
  const setOverride = (key: string, value: string) => setForm((prev) => {
    const overrides = { ...prev.overrides };
    if (value) overrides[key] = value === "true"; else delete overrides[key];
    return { ...prev, overrides };
  });
  return (
    <div className="mt-4 space-y-3">
      {notice && <p role={notice.error ? "alert" : "status"} className={`text-sm ${notice.error ? "text-rose-700" : "text-emerald-700"}`}>{notice.text}</p>}
      {loadError ? (<div className="flex flex-wrap items-center gap-3"><p role="alert" className="text-sm text-rose-700">读取分类规则失败。{loadError}</p>
        <Button size="xs" variant="outline" onClick={() => setReload((value) => value + 1)}>重试</Button></div>
      ) : rules === null ? <p role="status" className="text-sm text-[#8e8e93]">正在读取分类规则…</p> : (
        <div className="grid min-w-0 gap-5 lg:grid-cols-3">
          <div className="min-w-0 lg:col-span-2">
            <h4 className="ui-group-label mb-2">已设规则</h4>
            {rules.length === 0 ? <p className="text-sm text-[#8e8e93]">此分类还没有独立规则。</p> : (
              <ul className="divide-y divide-black/[0.05]">
                {rules.map((rule) => {
                  const subject = subjects[rule.subject_type].find((option) => option.id === rule.subject_id);
                  const label = subject?.name ?? `${subjectLabels[rule.subject_type]} ${rule.subject_id}`;
                  return (
                    <li key={rule.id} className="flex flex-wrap items-center justify-between gap-2 py-3 first:pt-0">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2"><span className="break-all text-sm font-medium text-[#111112]">{label}</span><Badge tone={rule.effect === "deny" ? "red" : "blue"}>{rule.effect === "deny" ? "阻止" : "额外放行"}</Badge></div>
                        <p className="break-words text-xs text-[#8e8e93]">
                          {rule.role && `${roleLabel(rule.role)} · `}
                          {rule.expires_at ? (Date.parse(rule.expires_at) <= Date.now() ? "已过期" : `到期 ${new Date(rule.expires_at).toLocaleDateString()}`) : "长期有效"}
                          {Object.entries(rule.atomic_overrides).map(([key, enabled]) => ` · ${enabled ? "增加" : "收紧"}${capabilities[key] ?? key}`)}
                        </p>
                      </div>
                      {(rule.subject_type !== "user" || rule.subject_id !== actorId) && (
                        <div className="flex gap-2">
                          {subject && <Button size="xs" variant="outline" disabled={busy} onClick={() => edit(rule)} aria-label={`编辑 ${label} 的规则`}>编辑</Button>}
                          <Button size="xs" variant="danger-outline" disabled={busy} aria-label={`撤销 ${label} 的规则`} onClick={() => void mutate(() => api.revokeCollectionGrant(token, collectionId, rule.id), "分类规则已撤销")}>撤销</Button>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
          <form onSubmit={save} className="min-w-0 space-y-2.5" aria-label="设置分类规则">
            <h4 className="ui-group-label">新增或调整规则</h4>
            <SelectField label="规则对象类型" value={form.kind} disabled={busy} onChange={(value) => patch({ kind: value as Form["kind"], subjectId: "" })}>{Object.entries(subjectLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</SelectField>
            <SelectField label="规则对象" value={form.subjectId} required disabled={busy} onChange={(value) => patch({ subjectId: value })}><option value="">请选择</option>{subjects[form.kind].map((subject) => <option key={subject.id} value={subject.id}>{subject.name}</option>)}</SelectField>
            <SelectField label="规则效果" value={form.effect} disabled={busy} onChange={(value) => patch({ effect: value as Form["effect"] })}><option value="allow">额外放行</option><option value="deny">阻止访问分类</option></SelectField>
            {form.effect === "allow" && (<>
              <SelectField label="放行角色" value={form.role} disabled={busy} onChange={(role) => patch({ role })}>{Object.entries(roles).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</SelectField>
              <details className="rounded-xl border border-black/[0.06] px-3 py-2">
                <summary className="cursor-pointer text-xs font-medium text-[#666668]">微调放行能力</summary>
                <p className="mt-2 text-xs text-[#8e8e93]">微调只影响这条放行规则，其他授权提供的权限仍然有效。</p>
                <div className="mt-2 grid gap-2">
                  {Object.entries(capabilities).map(([key, label]) => (
                    <SelectField key={key} label={label} value={key in form.overrides ? String(form.overrides[key]) : ""} disabled={busy} onChange={(value) => setOverride(key, value)}><option value="">沿用角色</option><option value="true" disabled={!allowedCaps.includes(key)}>增加能力</option><option value="false">从这条规则移除能力</option></SelectField>
                  ))}
                </div>
              </details>
            </>)}
            <Field label="从保存起有效天数（留空长期有效）"><Input type="number" min={1} max={3650} value={form.days} disabled={busy} onChange={(e) => patch({ days: e.target.value })} /></Field>
            <Button type="submit" loading={busy} disabled={!form.subjectId} className="w-full">保存分类规则</Button>
          </form>
        </div>
      )}
    </div>
  );
}
