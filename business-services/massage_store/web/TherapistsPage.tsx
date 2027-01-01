"use client";

import React from "react";
import type { BizPageProps } from "./types";
import { bizApi, type Store, type Therapist } from "./api";
import { Badge, btnGhost, btnPrimary, Card, EmptyState, ErrorBanner, inputCls, Notice } from "./ui";

interface CertDraft {
  name: string;
  number: string;
  expiry: string;
}

export default function TherapistsPage({ token }: BizPageProps) {
  const [stores, setStores] = React.useState<Store[]>([]);
  const [therapists, setTherapists] = React.useState<Therapist[]>([]);
  const [storeId, setStoreId] = React.useState("");
  const [name, setName] = React.useState("");
  const [userId, setUserId] = React.useState("");
  const [hiredAt, setHiredAt] = React.useState("");
  const [certDraft, setCertDraft] = React.useState<CertDraft>({ name: "", number: "", expiry: "" });
  const [certs, setCerts] = React.useState<CertDraft[]>([]);
  const [error, setError] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);
  const [busyId, setBusyId] = React.useState("");

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [storeRows, therapistRows] = await Promise.all([bizApi.listStores(token), bizApi.listTherapists(token)]);
      setStores(storeRows);
      setTherapists(therapistRows);
      if (!storeId && storeRows.length > 0) setStoreId(storeRows[0].id);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载技师档案失败");
    } finally {
      setLoading(false);
    }
  }, [token, storeId]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const addCert = () => {
    if (!certDraft.name.trim()) return;
    setCerts((prev) => [...prev, certDraft]);
    setCertDraft({ name: "", number: "", expiry: "" });
  };

  const handleCreate = async (event: { preventDefault: () => void }) => {
    event.preventDefault();
    if (!storeId || !name.trim()) {
      setError("请选择门店并填写技师姓名");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      await bizApi.createTherapist(token, {
        store_id: storeId,
        name: name.trim(),
        user_id: userId.trim() || null,
        hired_at: hiredAt || null,
        certificates_json: certs.map((cert) => ({ name: cert.name, number: cert.number, expiry: cert.expiry })),
      });
      setName("");
      setUserId("");
      setHiredAt("");
      setCerts([]);
      setMessage("技师档案已创建");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "创建技师档案失败");
    } finally {
      setSaving(false);
    }
  };

  const toggleActive = async (therapist: Therapist) => {
    setBusyId(therapist.id);
    setError("");
    try {
      await bizApi.updateTherapist(token, therapist.id, { active: !therapist.active });
      setMessage(therapist.active ? "已标记为离职" : "已恢复在职");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "更新状态失败");
    } finally {
      setBusyId("");
    }
  };

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-900">技师管理</h1>
      <ErrorBanner message={error} />
      <Notice>{message}</Notice>

      <Card>
        <h2 className="mb-2 text-sm font-semibold text-slate-900">新增技师档案</h2>
        <form onSubmit={handleCreate} className="grid gap-2 sm:grid-cols-2">
          <select aria-label="所属门店" className={inputCls} value={storeId} onChange={(e) => setStoreId(e.target.value)}>
            <option value="">选择门店</option>
            {stores.map((store) => (
              <option key={store.id} value={store.id}>
                {store.name}
              </option>
            ))}
          </select>
          <input aria-label="技师姓名" className={inputCls} placeholder="姓名" value={name} onChange={(e) => setName(e.target.value)} />
          <input aria-label="关联员工账号 ID" className={inputCls} placeholder="关联员工账号 ID（可选）" value={userId} onChange={(e) => setUserId(e.target.value)} />
          <input aria-label="入职日期" type="date" className={inputCls} value={hiredAt} onChange={(e) => setHiredAt(e.target.value)} />

          <div className="sm:col-span-2 rounded-lg border border-slate-200 p-2">
            <div className="mb-1 text-xs font-medium text-slate-700">资质证书</div>
            <div className="grid gap-2 sm:grid-cols-4">
              <input aria-label="证书名称" className={inputCls} placeholder="证书名称" value={certDraft.name} onChange={(e) => setCertDraft((prev) => ({ ...prev, name: e.target.value }))} />
              <input aria-label="证书编号" className={inputCls} placeholder="证书编号" value={certDraft.number} onChange={(e) => setCertDraft((prev) => ({ ...prev, number: e.target.value }))} />
              <input aria-label="证书到期日" type="date" className={inputCls} value={certDraft.expiry} onChange={(e) => setCertDraft((prev) => ({ ...prev, expiry: e.target.value }))} />
              <button type="button" className={btnGhost} onClick={addCert}>
                添加证书
              </button>
            </div>
            {certs.length > 0 && (
              <ul className="mt-2 flex flex-wrap gap-1.5">
                {certs.map((cert, index) => (
                  <li key={`${cert.name}-${index}`} className="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
                    {cert.name}
                    {cert.number ? `（${cert.number}）` : ""}
                    {cert.expiry ? ` · 至 ${cert.expiry}` : ""}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="sm:col-span-2">
            <button type="submit" className={btnPrimary} disabled={saving}>
              {saving ? "保存中…" : "创建技师档案"}
            </button>
          </div>
        </form>
      </Card>

      {loading ? (
        <div className="text-sm text-slate-500">正在加载技师档案…</div>
      ) : therapists.length === 0 ? (
        <EmptyState text="暂无可见技师档案" />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {therapists.map((therapist) => (
            <Card key={therapist.id}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="truncate text-sm font-semibold text-slate-900">{therapist.name}</div>
                  <div className="mt-0.5 text-xs text-slate-500">{therapist.store_name || "未知门店"}</div>
                </div>
                <Badge tone={therapist.active ? "green" : "slate"}>{therapist.active ? "在职" : "离职"}</Badge>
              </div>
              <dl className="mt-2 grid grid-cols-2 gap-1 text-xs text-slate-600">
                <div>入职日期：{therapist.hired_at || "—"}</div>
                <div className="truncate">关联账号：{therapist.user_id ? `${therapist.user_id.slice(0, 8)}…` : "—"}</div>
              </dl>
              {therapist.certificates_json.length > 0 && (
                <ul className="mt-2 space-y-1 text-xs text-slate-600">
                  {therapist.certificates_json.map((cert, index) => (
                    <li key={index} className="break-words">
                      {String(cert.name ?? "证书")}
                      {cert.number ? `（${String(cert.number)}）` : ""}
                      {cert.expiry ? ` · 至 ${String(cert.expiry)}` : ""}
                    </li>
                  ))}
                </ul>
              )}
              <div className="mt-3">
                <button type="button" className={btnGhost} disabled={busyId === therapist.id} onClick={() => void toggleActive(therapist)}>
                  {therapist.active ? "标记离职" : "恢复在职"}
                </button>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
