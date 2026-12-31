"use client";

import React from "react";
import type { BizPageProps } from "./types";
import { bizApi, type Inspection, type InspectionTemplate, type Store } from "./api";
import { Badge, btnPrimary, Card, EmptyState, ErrorBanner, inputCls, Notice } from "./ui";

interface ItemState {
  passed: boolean;
  note: string;
}

export default function InspectionsPage({ token }: BizPageProps) {
  const [stores, setStores] = React.useState<Store[]>([]);
  const [templates, setTemplates] = React.useState<InspectionTemplate[]>([]);
  const [inspections, setInspections] = React.useState<Inspection[]>([]);
  const [storeId, setStoreId] = React.useState("");
  const [kind, setKind] = React.useState<InspectionTemplate["kind"]>("open");
  const [itemStates, setItemStates] = React.useState<Record<string, ItemState>>({});
  const [photo, setPhoto] = React.useState<File | null>(null);
  const [error, setError] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [saving, setSaving] = React.useState(false);

  const template = React.useMemo(() => templates.find((item) => item.kind === kind) ?? null, [templates, kind]);
  const storeById = React.useMemo(() => {
    const map: Record<string, Store> = {};
    for (const store of stores) map[store.id] = store;
    return map;
  }, [stores]);

  const initItems = React.useCallback((nextTemplate: InspectionTemplate | null) => {
    const next: Record<string, ItemState> = {};
    for (const item of nextTemplate?.items ?? []) next[item.key] = { passed: true, note: "" };
    setItemStates(next);
  }, []);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [storeRows, templateResp, inspectionRows] = await Promise.all([
        bizApi.listStores(token),
        bizApi.listTemplates(token),
        bizApi.listInspections(token),
      ]);
      setStores(storeRows);
      setTemplates(templateResp.templates);
      setInspections(inspectionRows);
      if (!storeId && storeRows.length > 0) setStoreId(storeRows[0].id);
      const first = templateResp.templates.find((item) => item.kind === kind) ?? templateResp.templates[0] ?? null;
      if (first && Object.keys(itemStates).length === 0) {
        setKind(first.kind);
        initItems(first);
      }
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载巡检数据失败");
    } finally {
      setLoading(false);
    }
  }, [token, storeId, kind, itemStates, initItems]);

  React.useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token]);

  const onKindChange = (nextKind: InspectionTemplate["kind"]) => {
    setKind(nextKind);
    initItems(templates.find((item) => item.kind === nextKind) ?? null);
  };

  const updateItem = (key: string, patch: Partial<ItemState>) => {
    setItemStates((prev) => ({ ...prev, [key]: { passed: prev[key]?.passed ?? true, note: prev[key]?.note ?? "", ...patch } }));
  };

  const handleSubmit = async (event: { preventDefault: () => void }) => {
    event.preventDefault();
    if (!storeId || !template) {
      setError("请选择门店与巡检类型");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      let photoAssetIds: string[] = [];
      if (photo) {
        const store = storeById[storeId];
        if (!store) throw new Error("找不到门店信息");
        const assetId = await bizApi.uploadPhoto(token, store.drawer_id, photo);
        photoAssetIds = [assetId];
      }
      const items = template.items.map((item) => ({
        key: item.key,
        passed: itemStates[item.key]?.passed ?? true,
        note: (itemStates[item.key]?.note ?? "").trim(),
      }));
      await bizApi.createInspection(token, {
        store_id: storeId,
        kind,
        items,
        photo_asset_ids: photoAssetIds,
      });
      setPhoto(null);
      initItems(template);
      setMessage("巡检记录已提交");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交巡检失败");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <h1 className="text-lg font-semibold text-slate-900">门店巡检</h1>
      <ErrorBanner message={error} />
      <Notice>{message}</Notice>

      <Card>
        <form onSubmit={handleSubmit} className="space-y-3">
          <div className="grid gap-2 sm:grid-cols-2">
            <select aria-label="巡检门店" className={inputCls} value={storeId} onChange={(e) => setStoreId(e.target.value)}>
              <option value="">选择门店</option>
              {stores.map((store) => (
                <option key={store.id} value={store.id}>
                  {store.name}
                </option>
              ))}
            </select>
            <select
              aria-label="巡检类型"
              className={inputCls}
              value={kind}
              onChange={(e) => onKindChange(e.target.value as InspectionTemplate["kind"])}
            >
              {templates.map((item) => (
                <option key={item.kind} value={item.kind}>
                  {item.label}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-2">
            {(template?.items ?? []).map((item) => {
              const state = itemStates[item.key] ?? { passed: true, note: "" };
              return (
                <div key={item.key} className="rounded-lg border border-slate-200 p-2">
                  <div className="flex items-start justify-between gap-2">
                    <span className="text-sm text-slate-800">{item.label}</span>
                    <button
                      type="button"
                      className={
                        state.passed
                          ? "shrink-0 rounded-lg bg-emerald-100 px-2 py-1 text-xs font-medium text-emerald-700"
                          : "shrink-0 rounded-lg bg-rose-100 px-2 py-1 text-xs font-medium text-rose-700"
                      }
                      onClick={() => updateItem(item.key, { passed: !state.passed })}
                    >
                      {state.passed ? "通过" : "异常"}
                    </button>
                  </div>
                  <input
                    aria-label={`${item.label} 备注`}
                    className={`${inputCls} mt-2`}
                    placeholder={state.passed ? "备注（可选）" : "异常说明（必填更佳）"}
                    value={state.note}
                    onChange={(e) => updateItem(item.key, { note: e.target.value })}
                  />
                </div>
              );
            })}
          </div>

          <div className="text-xs text-slate-600">
            <label className="inline-flex items-center gap-2">
              现场照片（可选）
              <input type="file" accept="image/*" capture="environment" className="text-xs" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
            </label>
          </div>

          <button type="submit" className={btnPrimary} disabled={saving || !template}>
            {saving ? "提交中…" : "提交本次巡检"}
          </button>
          <p className="text-[11px] text-slate-500">任一检查项标记为异常时，本次巡检记为不合格并通知店长。</p>
        </form>
      </Card>

      {loading ? (
        <div className="text-sm text-slate-500">正在加载巡检记录…</div>
      ) : inspections.length === 0 ? (
        <EmptyState text="暂无巡检记录" />
      ) : (
        <div className="space-y-2">
          <h2 className="text-sm font-semibold text-slate-900">最近巡检</h2>
          {inspections.map((record) => {
            const failed = record.items_json.filter((item) => item.passed === false);
            return (
              <Card key={record.id}>
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-slate-900">
                      {record.kind_label || record.kind} · {record.store_name || ""}
                    </div>
                    <div className="mt-0.5 text-xs text-slate-500">{record.created_at?.slice(0, 16).replace("T", " ")}</div>
                  </div>
                  <Badge tone={record.passed ? "green" : "red"}>{record.passed ? "合格" : "有异常"}</Badge>
                </div>
                {failed.length > 0 && (
                  <ul className="mt-2 list-disc space-y-1 pl-4 text-xs text-rose-700">
                    {failed.map((item) => (
                      <li key={item.key} className="break-words">
                        {item.label || item.key}
                        {item.note ? `：${item.note}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
                {record.photo_asset_ids.length > 0 && (
                  <div className="mt-1 text-xs text-slate-500">已附 {record.photo_asset_ids.length} 张照片</div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
