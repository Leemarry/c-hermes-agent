"use client";

import React from "react";
import type { BizPageProps } from "./types";
import { bizApi, type Device, type DeviceDetail, type Store } from "./api";
import { Badge, btnGhost, btnPrimary, Card, deviceStatusMeta, EmptyState, ErrorBanner, inputCls, Notice, ticketStatusMeta } from "./ui";

export default function DevicesPage({ token }: BizPageProps) {
  const [stores, setStores] = React.useState<Store[]>([]);
  const [devices, setDevices] = React.useState<Device[]>([]);
  const [filterStore, setFilterStore] = React.useState("");
  const [error, setError] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [storeId, setStoreId] = React.useState("");
  const [code, setCode] = React.useState("");
  const [model, setModel] = React.useState("");
  const [serialNo, setSerialNo] = React.useState("");
  const [installedAt, setInstalledAt] = React.useState("");
  const [note, setNote] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const [modalDevice, setModalDevice] = React.useState<Device | null>(null);
  const [deviceDetail, setDeviceDetail] = React.useState<DeviceDetail | null>(null);
  const [modalError, setModalError] = React.useState("");
  const [copyDone, setCopyDone] = React.useState(false);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [storeRows, deviceRows] = await Promise.all([
        bizApi.listStores(token),
        bizApi.listDevices(token, filterStore || undefined),
      ]);
      setStores(storeRows);
      setDevices(deviceRows);
      if (!storeId && storeRows.length > 0) setStoreId(storeRows[0].id);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载设备台账失败");
    } finally {
      setLoading(false);
    }
  }, [token, filterStore, storeId]);

  const openDetail = React.useCallback(
    async (deviceCode: string, fallback?: Device) => {
      setModalDevice(fallback ?? null);
      setDeviceDetail(null);
      setModalError("");
      setCopyDone(false);
      try {
        const detail = await bizApi.getDeviceByCode(token, deviceCode);
        setDeviceDetail(detail);
        setModalDevice(detail.device);
      } catch (err) {
        setModalError(err instanceof Error ? err.message : "加载设备档案失败");
      }
    },
    [token],
  );

  React.useEffect(() => {
    void load();
  }, [load]);

  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const scanCode = params.get("code");
    if (scanCode) void openDetail(scanCode);
  }, [openDetail]);

  const handleCreate = async (event: { preventDefault: () => void }) => {
    event.preventDefault();
    if (!storeId || !code.trim()) {
      setError("请选择门店并填写设备编号");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      await bizApi.createDevice(token, {
        store_id: storeId,
        code: code.trim(),
        model: model.trim(),
        serial_no: serialNo.trim(),
        installed_at: installedAt || null,
        note: note.trim(),
      });
      setCode("");
      setModel("");
      setSerialNo("");
      setInstalledAt("");
      setNote("");
      setMessage("设备已登记");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "登记设备失败");
    } finally {
      setSaving(false);
    }
  };

  const scanUrl =
    typeof window !== "undefined" && modalDevice
      ? `${window.location.origin}/biz/massage_store/devices?code=${encodeURIComponent(modalDevice.code)}`
      : "";

  const copyScanUrl = async () => {
    if (!scanUrl) return;
    try {
      await navigator.clipboard.writeText(scanUrl);
      setCopyDone(true);
    } catch {
      setCopyDone(false);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold text-slate-900">设备台账</h1>
        <select
          aria-label="按门店筛选设备"
          className={`${inputCls} max-w-[220px]`}
          value={filterStore}
          onChange={(event) => setFilterStore(event.target.value)}
        >
          <option value="">全部门店</option>
          {stores.map((store) => (
            <option key={store.id} value={store.id}>
              {store.name}
            </option>
          ))}
        </select>
      </div>

      <ErrorBanner message={error} />
      <Notice>{message}</Notice>

      <Card>
        <h2 className="mb-2 text-sm font-semibold text-slate-900">新增设备</h2>
        <form onSubmit={handleCreate} className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
          <select aria-label="所属门店" className={inputCls} value={storeId} onChange={(e) => setStoreId(e.target.value)}>
            <option value="">选择门店</option>
            {stores.map((store) => (
              <option key={store.id} value={store.id}>
                {store.name}
              </option>
            ))}
          </select>
          <input aria-label="设备编号" className={inputCls} placeholder="设备编号（唯一）" value={code} onChange={(e) => setCode(e.target.value)} />
          <input aria-label="设备型号" className={inputCls} placeholder="型号" value={model} onChange={(e) => setModel(e.target.value)} />
          <input aria-label="序列号" className={inputCls} placeholder="序列号" value={serialNo} onChange={(e) => setSerialNo(e.target.value)} />
          <input aria-label="投放日期" type="date" className={inputCls} value={installedAt} onChange={(e) => setInstalledAt(e.target.value)} />
          <input aria-label="备注" className={inputCls} placeholder="备注" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="sm:col-span-2 lg:col-span-3">
            <button type="submit" className={btnPrimary} disabled={saving}>
              {saving ? "保存中…" : "登记设备"}
            </button>
          </div>
        </form>
      </Card>

      {loading ? (
        <div className="text-sm text-slate-500">正在加载设备…</div>
      ) : devices.length === 0 ? (
        <EmptyState text="暂无可见设备，请确认已加入对应门店抽屉或联系店长登记设备。" />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {devices.map((device) => {
            const meta = deviceStatusMeta(device.status);
            return (
              <Card key={device.id}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-slate-900">{device.code}</div>
                    <div className="mt-0.5 text-xs text-slate-500">{device.store_name || "未知门店"}</div>
                  </div>
                  <Badge tone={meta.tone}>{meta.label}</Badge>
                </div>
                <dl className="mt-2 grid grid-cols-2 gap-1 text-xs text-slate-600">
                  <div>型号：{device.model || "—"}</div>
                  <div>序列号：{device.serial_no || "—"}</div>
                  <div>投放日期：{device.installed_at || "—"}</div>
                  <div className="col-span-2 break-words">备注：{device.note || "—"}</div>
                </dl>
                <div className="mt-3">
                  <button type="button" className={btnGhost} onClick={() => void openDetail(device.code, device)}>
                    二维码 / 扫码档案
                  </button>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {modalDevice && (
        <div className="fixed inset-0 z-50 flex items-end justify-center bg-slate-900/40 p-3 sm:items-center" role="dialog" aria-modal="true" aria-label="设备扫码档案">
          <div className="max-h-[88vh] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-4 shadow-xl">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-slate-900">{modalDevice.code} · 设备档案</h2>
                <p className="text-xs text-slate-500">{modalDevice.store_name || ""}</p>
              </div>
              <button type="button" className={btnGhost} onClick={() => setModalDevice(null)}>
                关闭
              </button>
            </div>
            <ErrorBanner message={modalError} />
            <div className="mt-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700">
              <div className="font-medium text-slate-900">内部扫码链接</div>
              <div className="mt-1 break-all">{scanUrl}</div>
              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" className={btnPrimary} onClick={() => void copyScanUrl()}>
                  {copyDone ? "已复制" : "复制链接"}
                </button>
                <a className={btnGhost} href={`/biz/massage_store/tickets?device_code=${encodeURIComponent(modalDevice.code)}`}>
                  去报修
                </a>
              </div>
              <p className="mt-2 text-[11px] text-slate-500">员工扫码打开本页即可查看档案、历史工单并一键报修；可将该链接打印为门店二维码。</p>
            </div>
            <div className="mt-3">
              <div className="mb-1 text-sm font-semibold text-slate-900">近 5 条工单</div>
              {deviceDetail?.recent_tickets?.length ? (
                <ul className="space-y-2">
                  {deviceDetail.recent_tickets.map((ticket) => {
                    const tMeta = ticketStatusMeta(ticket.status);
                    return (
                    <li key={ticket.id} className="rounded-lg border border-slate-200 p-2 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-slate-900">{ticket.title}</span>
                        <Badge tone={tMeta.tone}>{tMeta.label}</Badge>
                      </div>
                      <div className="mt-1 text-slate-500">{ticket.created_at?.slice(0, 16).replace("T", " ")}</div>
                    </li>
                    );
                  })}
                </ul>
              ) : (
                <div className="text-xs text-slate-500">{deviceDetail ? "暂无历史工单" : "正在加载…"}</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
