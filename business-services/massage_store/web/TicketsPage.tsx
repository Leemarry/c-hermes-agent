"use client";

import React from "react";
import type { BizPageProps } from "./types";
import { bizApi, type Device, type Store, type Ticket } from "./api";
import { Badge, btnGhost, btnPrimary, Card, EmptyState, ErrorBanner, inputCls, Notice, ticketStatusMeta } from "./ui";

export default function TicketsPage({ token }: BizPageProps) {
  const [stores, setStores] = React.useState<Store[]>([]);
  const [devices, setDevices] = React.useState<Device[]>([]);
  const [tickets, setTickets] = React.useState<Ticket[]>([]);
  const [statusFilter, setStatusFilter] = React.useState("");
  const [error, setError] = React.useState("");
  const [message, setMessage] = React.useState("");
  const [loading, setLoading] = React.useState(true);
  const [deviceId, setDeviceId] = React.useState("");
  const [title, setTitle] = React.useState("");
  const [description, setDescription] = React.useState("");
  const [photo, setPhoto] = React.useState<File | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [busyId, setBusyId] = React.useState("");
  const [assigneeDrafts, setAssigneeDrafts] = React.useState<Record<string, string>>({});
  const [resolutionDrafts, setResolutionDrafts] = React.useState<Record<string, string>>({});

  const storeById = React.useMemo(() => {
    const map: Record<string, Store> = {};
    for (const store of stores) map[store.id] = store;
    return map;
  }, [stores]);
  const deviceById = React.useMemo(() => {
    const map: Record<string, Device> = {};
    for (const device of devices) map[device.id] = device;
    return map;
  }, [devices]);

  const load = React.useCallback(async () => {
    setLoading(true);
    try {
      const [storeRows, deviceRows, ticketRows] = await Promise.all([
        bizApi.listStores(token),
        bizApi.listDevices(token),
        bizApi.listTickets(token, { status: statusFilter || undefined }),
      ]);
      setStores(storeRows);
      setDevices(deviceRows);
      setTickets(ticketRows);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载报修工单失败");
    } finally {
      setLoading(false);
    }
  }, [token, statusFilter]);

  React.useEffect(() => {
    void load();
  }, [load]);

  React.useEffect(() => {
    if (typeof window === "undefined" || devices.length === 0) return;
    const params = new URLSearchParams(window.location.search);
    const code = params.get("device_code");
    if (!code) return;
    const matched = devices.find((item) => item.code === code);
    if (matched) setDeviceId(matched.id);
  }, [devices]);

  const handleCreate = async (event: { preventDefault: () => void }) => {
    event.preventDefault();
    if (!deviceId || !title.trim()) {
      setError("请选择设备并填写故障标题");
      return;
    }
    setSaving(true);
    setError("");
    setMessage("");
    try {
      let photoAssetIds: string[] = [];
      if (photo) {
        const device = deviceById[deviceId];
        const store = device ? storeById[device.store_id] : undefined;
        if (!store) throw new Error("找不到设备所属门店，无法上传照片");
        const assetId = await bizApi.uploadPhoto(token, store.drawer_id, photo);
        photoAssetIds = [assetId];
      }
      const created = await bizApi.createTicket(token, {
        device_id: deviceId,
        title: title.trim(),
        description: description.trim(),
        photo_asset_ids: photoAssetIds,
      });
      setTitle("");
      setDescription("");
      setPhoto(null);
      setMessage(created.ai_suggestion ? "报修工单已提交，已生成 AI 排查建议" : "报修工单已提交");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "提交报修失败");
    } finally {
      setSaving(false);
    }
  };

  const runAction = async (ticketId: string, action: () => Promise<unknown>, successText: string) => {
    setBusyId(ticketId);
    setError("");
    setMessage("");
    try {
      await action();
      setMessage(successText);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "操作失败");
    } finally {
      setBusyId("");
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-lg font-semibold text-slate-900">报修工单</h1>
        <select
          aria-label="按状态筛选工单"
          className={`${inputCls} max-w-[180px]`}
          value={statusFilter}
          onChange={(event) => setStatusFilter(event.target.value)}
        >
          <option value="">全部状态</option>
          <option value="open">待接单</option>
          <option value="assigned">维修中</option>
          <option value="resolved">待确认</option>
          <option value="closed">已关闭</option>
        </select>
      </div>

      <ErrorBanner message={error} />
      <Notice>{message}</Notice>

      <Card>
        <h2 className="mb-2 text-sm font-semibold text-slate-900">提交报修</h2>
        <form onSubmit={handleCreate} className="space-y-2">
          <select aria-label="报修设备" className={inputCls} value={deviceId} onChange={(e) => setDeviceId(e.target.value)}>
            <option value="">选择设备</option>
            {devices.map((device) => (
              <option key={device.id} value={device.id}>
                {device.code} · {device.model || "未填型号"} · {device.store_name || ""}
              </option>
            ))}
          </select>
          <input aria-label="故障标题" className={inputCls} placeholder="故障标题（如：腿部不按了）" value={title} onChange={(e) => setTitle(e.target.value)} />
          <textarea
            aria-label="故障描述"
            className={`${inputCls} min-h-[80px]`}
            placeholder="故障现象、出现频率、已做过的检查…"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
          />
          <div className="text-xs text-slate-600">
            <label className="inline-flex items-center gap-2">
              现场照片（可选）
              <input type="file" accept="image/*" capture="environment" className="text-xs" onChange={(e) => setPhoto(e.target.files?.[0] ?? null)} />
            </label>
          </div>
          <button type="submit" className={btnPrimary} disabled={saving}>
            {saving ? "提交中…" : "提交报修并生成 AI 排查建议"}
          </button>
        </form>
      </Card>

      {loading ? (
        <div className="text-sm text-slate-500">正在加载工单…</div>
      ) : tickets.length === 0 ? (
        <EmptyState text="暂无报修工单" />
      ) : (
        <div className="space-y-3">
          {tickets.map((ticket) => {
            const meta = ticketStatusMeta(ticket.status);
            const busy = busyId === ticket.id;
            return (
              <Card key={ticket.id}>
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="break-words text-sm font-semibold text-slate-900">{ticket.title}</div>
                    <div className="mt-0.5 text-xs text-slate-500">
                      {ticket.device_code || "未知设备"} · {ticket.device_model || "未填型号"} · {ticket.store_name || ""}
                    </div>
                  </div>
                  <Badge tone={meta.tone}>{meta.label}</Badge>
                </div>
                {ticket.description && <p className="mt-2 whitespace-pre-wrap break-words text-sm text-slate-700">{ticket.description}</p>}
                {ticket.photo_asset_ids.length > 0 && (
                  <div className="mt-1 text-xs text-slate-500">已附 {ticket.photo_asset_ids.length} 张现场照片</div>
                )}
                {ticket.ai_suggestion && (
                  <div className="mt-2 rounded-lg border border-blue-100 bg-blue-50 p-2 text-xs text-slate-700">
                    <div className="mb-1 font-semibold text-blue-800">AI 排查建议</div>
                    <div className="whitespace-pre-wrap break-words">{ticket.ai_suggestion}</div>
                  </div>
                )}
                {ticket.resolution && (
                  <div className="mt-2 rounded-lg bg-slate-50 p-2 text-xs text-slate-700">
                    <div className="font-semibold text-slate-800">维修结果</div>
                    <div className="whitespace-pre-wrap break-words">{ticket.resolution}</div>
                  </div>
                )}
                <div className="mt-3 text-xs text-slate-500">
                  创建：{ticket.created_at?.slice(0, 16).replace("T", " ")}
                  {ticket.assignee_user_id ? ` · 维修人：${ticket.assignee_user_id.slice(0, 8)}…` : ""}
                </div>

                {ticket.status === "open" && (
                  <div className="mt-3 flex flex-col gap-2 sm:flex-row">
                    <input
                      aria-label="维修人员账号 ID"
                      className={inputCls}
                      placeholder="维修人员账号 ID（留空指派给自己）"
                      value={assigneeDrafts[ticket.id] ?? ""}
                      onChange={(e) => setAssigneeDrafts((prev) => ({ ...prev, [ticket.id]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className={btnPrimary}
                      disabled={busy}
                      onClick={() =>
                        void runAction(
                          ticket.id,
                          () => bizApi.assignTicket(token, ticket.id, assigneeDrafts[ticket.id]?.trim() || undefined),
                          "已指派维修",
                        )
                      }
                    >
                      指派接单
                    </button>
                  </div>
                )}
                {ticket.status === "assigned" && (
                  <div className="mt-3 space-y-2">
                    <textarea
                      aria-label="维修结果"
                      className={`${inputCls} min-h-[64px]`}
                      placeholder="填写维修结果与更换配件…"
                      value={resolutionDrafts[ticket.id] ?? ""}
                      onChange={(e) => setResolutionDrafts((prev) => ({ ...prev, [ticket.id]: e.target.value }))}
                    />
                    <button
                      type="button"
                      className={btnPrimary}
                      disabled={busy || !(resolutionDrafts[ticket.id] ?? "").trim()}
                      onClick={() =>
                        void runAction(
                          ticket.id,
                          () => bizApi.resolveTicket(token, ticket.id, (resolutionDrafts[ticket.id] ?? "").trim()),
                          "维修结果已提交，等待店长验收",
                        )
                      }
                    >
                      提交维修结果
                    </button>
                  </div>
                )}
                {ticket.status === "resolved" && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    <button
                      type="button"
                      className={btnPrimary}
                      disabled={busy}
                      onClick={() => void runAction(ticket.id, () => bizApi.closeTicket(token, ticket.id), "工单已验收关闭")}
                    >
                      店长验收关闭
                    </button>
                    <button type="button" className={btnGhost} onClick={() => void load()}>
                      刷新
                    </button>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
