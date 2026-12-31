"use client";

import { useEffect, useState, type FormEvent } from "react";
import { Badge, Button, Card, Field, Input, Select } from "@/components/ui";
import { api } from "@/lib/api";
import type { Collection, CollectionGrant, Department, User, UserGroup } from "@/lib/types";

const roles = {
  owner: "抽屉主",
  viewer_preview: "仅在线预览",
  viewer_download: "只读可下载",
  editor: "协作者",
  maintainer: "协管员",
  collection_scoped: "仅限授权目录",
};
const capabilities: Record<string, string> = {
  view_meta: "查看目录", preview: "在线预览", download: "下载原件", upload: "上传文件",
  edit_own: "编辑本人文件", edit_any: "编辑他人文件", manage_collection: "管理分类",
  invite_member: "邀请成员", kick_member: "移除成员", approve_access: "审批申请", manage_quota: "管理配额",
};
const subjectLabels = { user: "员工", department: "部门", group: "用户组" };
const roleLabel = (role: string) => roles[role as keyof typeof roles] ?? "受限角色";
const errorText = (error: unknown) => error instanceof Error ? error.message : "请求失败，请重试";

interface Props {
  token: string;
  collections: Collection[];
  selectedCollectionId: string | null;
  currentUser: User;
  ownerId: string;
  users: User[];
  departments: Department[];
  groups: UserGroup[];
  capabilities: string[];
  revision: number;
}

type Subjects = Record<CollectionGrant["subject_type"], { id: string; name: string }[]>;

export function CollectionPermissions({ token, collections, selectedCollectionId, currentUser, ownerId,
  users, departments, groups, capabilities: allowedCaps, revision }: Props) {
  const [selection, setSelection] = useState(selectedCollectionId ?? "");
  const visible = collections.filter((collection) => collection.has_access);
  const chosen = visible.find((collection) => collection.id === selection) ?? visible[0];
  const subjects: Subjects = {
    user: users.filter((u) => u.id !== currentUser.id && u.id !== ownerId).map((u) => ({ id: u.id, name: `${u.display_name} (@${u.username})` })),
    department: departments,
    group: groups,
  };
  return (
    <Card className="min-w-0 p-4 lg:col-span-3" aria-label="子分类独立权限">
      <h3 className="font-semibold text-slate-900">子分类独立权限</h3>
      <p className="mt-1 text-xs text-slate-600">分类默认继承抽屉权限。放行可新增访问能力，阻止优先生效，抽屉创建者始终可访问。</p>
      {chosen ? (
        <>
          <Field label="选择子分类" className="mt-4 max-w-sm">
            <Select aria-label="选择子分类" value={chosen.id} onChange={(event) => setSelection(event.target.value)}>
              {visible.map((collection) => <option key={collection.id} value={collection.id}>{collection.name}</option>)}
            </Select>
          </Field>
          <RuleEditor key={chosen.id} token={token} collectionId={chosen.id} subjects={subjects}
            actorId={currentUser.id} allowedCaps={allowedCaps} revision={revision} />
        </>
      ) : <p className="mt-4 text-sm text-slate-600">当前没有可管理的子分类。</p>}
    </Card>
  );
}

function RuleEditor({ token, collectionId, subjects, actorId, allowedCaps, revision }: {
  token: string; collectionId: string; subjects: Subjects; actorId: string; allowedCaps: string[]; revision: number;
}) {
  const [rules, setRules] = useState<CollectionGrant[] | null>(null);
  const [reload, setReload] = useState(0);
  const [loadError, setLoadError] = useState("");
  const [message, setMessage] = useState("");
  const [mutationError, setMutationError] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<CollectionGrant["subject_type"]>("user");
  const [subjectId, setSubjectId] = useState("");
  const [effect, setEffect] = useState<CollectionGrant["effect"]>("allow");
  const [role, setRole] = useState("viewer_preview");
  const [days, setDays] = useState("");
  const [overrides, setOverrides] = useState<Record<string, boolean>>({});

  useEffect(() => {
    let active = true;
    setRules(null);
    setLoadError("");
    api.listCollectionGrants(token, collectionId).then(
      (result) => { if (active) setRules(result); },
      (error: unknown) => { if (active) setLoadError(errorText(error)); },
    );
    return () => { active = false; };
  }, [token, collectionId, revision, reload]);

  async function mutate(action: () => Promise<unknown>, outcome: string) {
    if (busy) return;
    setBusy(true);
    setMessage("");
    setMutationError("");
    try {
      await action();
      setMessage(outcome);
      setRules(null);
      setReload((value) => value + 1);
    } catch (error) {
      setMutationError(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!subjectId) return;
    void mutate(() => api.saveCollectionGrant(token, collectionId, {
      subject_type: kind, subject_id: subjectId, effect, role: effect === "allow" ? role : null,
      atomic_overrides: effect === "allow" ? overrides : {}, expires_days: days ? Number(days) : null,
    }), "分类规则已保存");
  }

  function edit(rule: CollectionGrant) {
    setKind(rule.subject_type);
    setSubjectId(rule.subject_id);
    setEffect(rule.effect);
    setRole(rule.role ?? "viewer_preview");
    setOverrides(rule.atomic_overrides);
    setDays(rule.expires_at ? String(Math.max(1, Math.ceil((Date.parse(rule.expires_at) - Date.now()) / 86400000))) : "");
  }

  return (
    <div className="mt-4 space-y-3">
      {message && <p role="status" className="text-sm text-emerald-700">{message}</p>}
      {mutationError && <p role="alert" className="text-sm text-rose-700">{mutationError}</p>}
      {loadError ? (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="text-sm text-rose-700">读取分类规则失败。{loadError}</p>
          <Button size="xs" variant="outline" onClick={() => setReload((value) => value + 1)}>重试</Button>
        </div>
      ) : rules === null ? <p role="status" className="text-sm text-slate-600">正在读取分类规则…</p> : (
        <div className="grid min-w-0 gap-4 lg:grid-cols-3">
          <div className="min-w-0 lg:col-span-2">
            <h4 className="mb-2 text-sm font-semibold text-slate-900">已设规则</h4>
            {rules.length === 0 ? <p className="rounded-lg border border-slate-200 p-3 text-sm text-slate-600">此分类还没有独立规则。</p> : (
              <ul className="divide-y divide-slate-200 rounded-lg border border-slate-200">
                {rules.map((rule) => {
                  const subject = subjects[rule.subject_type].find((option) => option.id === rule.subject_id);
                  const label = subject?.name ?? `${subjectLabels[rule.subject_type]} ${rule.subject_id}`;
                  return (
                    <li key={rule.id} className="flex flex-wrap items-center justify-between gap-2 p-3">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="break-all text-sm font-medium text-slate-900">{label}</span>
                          <Badge tone={rule.effect === "deny" ? "red" : "blue"}>{rule.effect === "deny" ? "阻止" : "额外放行"}</Badge>
                        </div>
                        <p className="break-words text-xs text-slate-600">
                          {rule.role && `${roleLabel(rule.role)} · `}
                          {rule.expires_at ? (Date.parse(rule.expires_at) <= Date.now() ? "已过期" : `到期 ${new Date(rule.expires_at).toLocaleDateString()}`) : "长期有效"}
                          {Object.entries(rule.atomic_overrides).map(([key, enabled]) => ` · ${enabled ? "增加" : "收紧"}${capabilities[key] ?? key}`)}
                        </p>
                      </div>
                      {(rule.subject_type !== "user" || rule.subject_id !== actorId) && (
                        <div className="flex gap-2">
                          {subject && <Button size="xs" variant="outline" disabled={busy} onClick={() => edit(rule)} aria-label={`编辑 ${label} 的规则`}>编辑</Button>}
                          <Button size="xs" variant="danger-outline" disabled={busy} aria-label={`撤销 ${label} 的规则`}
                            onClick={() => void mutate(() => api.revokeCollectionGrant(token, collectionId, rule.id), "分类规则已撤销")}>撤销</Button>
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
          <form onSubmit={save} className="min-w-0 space-y-3" aria-label="设置分类规则">
            <h4 className="text-sm font-semibold text-slate-900">新增或调整规则</h4>
            <Field label="规则对象类型">
              <Select aria-label="规则对象类型" value={kind} disabled={busy} onChange={(e) => { setKind(e.target.value as typeof kind); setSubjectId(""); }}>
                {Object.entries(subjectLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
              </Select>
            </Field>
            <Field label="规则对象">
              <Select aria-label="规则对象" value={subjectId} required disabled={busy} onChange={(e) => setSubjectId(e.target.value)}>
                <option value="">请选择</option>
                {subjects[kind].map((subject) => <option key={subject.id} value={subject.id}>{subject.name}</option>)}
              </Select>
            </Field>
            <Field label="规则效果">
              <Select aria-label="规则效果" value={effect} disabled={busy} onChange={(e) => setEffect(e.target.value as typeof effect)}>
                <option value="allow">额外放行</option>
                <option value="deny">阻止访问分类</option>
              </Select>
            </Field>
            {effect === "allow" && <>
              <Field label="放行角色">
                <Select aria-label="放行角色" value={role} disabled={busy} onChange={(e) => setRole(e.target.value)}>
                  {Object.entries(roles).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </Select>
              </Field>
              <details className="rounded-lg border border-slate-200 p-2 text-sm">
                <summary className="cursor-pointer">微调放行能力</summary>
                <p className="my-2 text-xs text-slate-600">微调只影响这条放行规则，其他授权提供的权限仍然有效。</p>
                <div className="grid gap-2">
                  {Object.entries(capabilities).map(([key, label]) => (
                    <Field key={key} label={label}>
                      <Select aria-label={label} value={key in overrides ? String(overrides[key]) : ""} disabled={busy}
                        onChange={(e) => {
                          const value = e.target.value;
                          setOverrides((actual) => {
                            const next = { ...actual };
                            if (value) next[key] = value === "true";
                            else delete next[key];
                            return next;
                          });
                        }}>
                        <option value="">沿用角色</option>
                        <option value="true" disabled={!allowedCaps.includes(key)}>增加能力</option>
                        <option value="false">从这条规则移除能力</option>
                      </Select>
                    </Field>
                  ))}
                </div>
              </details>
            </>}
            <Field label="从保存起有效天数（留空长期有效）">
              <Input type="number" min={1} max={3650} value={days} disabled={busy} onChange={(e) => setDays(e.target.value)} />
            </Field>
            <Button type="submit" loading={busy} disabled={!subjectId} className="w-full">保存分类规则</Button>
          </form>
        </div>
      )}
    </div>
  );
}
