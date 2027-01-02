"use client";
import React, { useCallback, useEffect, useState } from "react";
import { RotateCcw, Save, SlidersHorizontal } from "lucide-react";
import { Badge, Button, Card, InfoTip, Input, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { PlatformLimitItem } from "@/lib/types";

const CATEGORY_LABEL: Record<string, string> = {
  assistant: "助手配额",
  storage: "存储与上传",
  collab: "协作与模板",
  ai: "AI 与检索",
  security: "安全与链接",
  channel: "通道防刷屏",
  ops: "运维部署参数（环境变量）",
};

const CATEGORY_ORDER = ["assistant", "storage", "collab", "ai", "security", "channel", "ops"];

export function PlatformLimitsCard({ token, onChanged }: { token: string; onChanged?: () => Promise<void> | void }) {
  const toast = useToast();
  const [items, setItems] = useState<PlatformLimitItem[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getPlatformLimits(token);
      setItems(res.items || []);
      const next: Record<string, string> = {};
      for (const it of res.items || []) next[it.key] = String(it.value);
      setDraft(next);
    } catch (err) {
      toast.error((err as Error).message || "加载全局系统参数失败");
    } finally {
      setLoading(false);
    }
  }, [token, toast]);

  useEffect(() => { void load(); }, [load]);

  const dirtyUpdates = (): Record<string, number> => {
    const out: Record<string, number> = {};
    for (const it of items) {
      if (!it.tenant_configurable) continue;
      const raw = (draft[it.key] ?? "").trim();
      if (!raw) continue;
      const num = Number(raw);
      if (Number.isInteger(num) && num !== it.value) out[it.key] = num;
    }
    return out;
  };

  const handleSave = async () => {
    const updates = dirtyUpdates();
    if (Object.keys(updates).length === 0) {
      toast.info("没有需要保存的参数改动");
      return;
    }
    for (const it of items) {
      if (!(it.key in updates)) continue;
      const v = updates[it.key];
      if (!Number.isInteger(v) || v < it.min || v > it.max) {
        toast.error(`${it.label} 需在 ${it.min}–${it.max} ${it.unit} 之间`);
        return;
      }
    }
    setSaving(true);
    try {
      const res = await api.updatePlatformLimits(token, updates);
      setItems(res.items || []);
      const next: Record<string, string> = {};
      for (const it of res.items || []) next[it.key] = String(it.value);
      setDraft(next);
      toast.success(`已保存 ${Object.keys(updates).length} 项全局参数（立即生效并已记录审计日志）`);
      await onChanged?.();
    } catch (err) {
      toast.error((err as Error).message || "保存全局参数失败");
    } finally {
      setSaving(false);
    }
  };

  const handleResetItem = async (item: PlatformLimitItem) => {
    setSaving(true);
    try {
      const res = await api.updatePlatformLimits(token, { [item.key]: null });
      setItems(res.items || []);
      const next: Record<string, string> = {};
      for (const it of res.items || []) next[it.key] = String(it.value);
      setDraft(next);
      toast.success(`已将「${item.label}」恢复默认（${item.default} ${item.unit}）`);
      await onChanged?.();
    } catch (err) {
      toast.error((err as Error).message || "恢复默认失败");
    } finally {
      setSaving(false);
    }
  };

  const dirtyCount = Object.keys(dirtyUpdates()).length;
  const grouped = CATEGORY_ORDER
    .map((cat) => ({ cat, label: CATEGORY_LABEL[cat] || cat, rows: items.filter((i) => i.category === cat) }))
    .filter((g) => g.rows.length > 0);

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} aria-hidden="true" />
          <h3 className="ui-title">全局系统参数与限额（零写死 · 实时生效）</h3>
          <InfoTip label="默认值统一来自 config/platform-defaults.json（不含任何密码或密钥）；修改后落库租户配置，免重启即时生效并写入双署名审计日志。">
            统一非敏感配置源
          </InfoTip>
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" disabled={loading || saving} onClick={() => void load()}>刷新</Button>
          <Button
            size="sm"
            variant="primary"
            loading={saving}
            disabled={dirtyCount === 0}
            icon={<Save className="h-3.5 w-3.5" strokeWidth={1.75} />}
            onClick={() => void handleSave()}
          >
            保存变更{dirtyCount > 0 ? ` (${dirtyCount})` : ""}
          </Button>
        </div>
      </div>

      {loading ? (
        <p className="text-xs text-[#6e6e73]">正在加载全局参数配置…</p>
      ) : (
        <div className="space-y-4">
          {grouped.map((group) => (
            <div key={group.cat} className="space-y-2">
              <p className="text-xs font-semibold text-[#3a3a3c]">{group.label}</p>
              <div className="grid gap-2.5 md:grid-cols-2">
                {group.rows.map((item) => (
                  <div
                    key={item.key}
                    className="flex flex-col justify-between gap-2 rounded-xl border border-black/[0.06] bg-[#fafafa] p-3"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-xs font-semibold text-[#111112]">{item.label}</span>
                          <Badge tone={item.source === "tenant" ? "blue" : "gray"}>
                            {item.tenant_configurable ? (item.source === "tenant" ? "已自定义" : "默认") : "环境变量"}
                          </Badge>
                        </div>
                        <p className="mt-1 text-[11px] leading-4 text-[#6e6e73]">{item.description}</p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                      <span className="text-[11px] text-[#8e8e93]">
                        范围 {item.min}–{item.max} {item.unit}（默认 {item.default}）
                      </span>
                      <div className="flex items-center gap-1.5">
                        {item.tenant_configurable ? (
                          <>
                            <Input
                              aria-label={item.label}
                              type="number"
                              min={item.min}
                              max={item.max}
                              value={draft[item.key] ?? String(item.value)}
                              onChange={(e) => setDraft((prev) => ({ ...prev, [item.key]: e.target.value }))}
                              className="ui-input-sm w-24 text-right tabular-nums"
                              disabled={saving}
                            />
                            <span className="text-xs text-[#6e6e73]">{item.unit}</span>
                            {item.source === "tenant" && (
                              <Button
                                size="xs"
                                variant="ghost"
                                title="恢复默认值"
                                disabled={saving}
                                icon={<RotateCcw className="h-3 w-3" strokeWidth={1.75} />}
                                onClick={() => void handleResetItem(item)}
                              >
                                恢复
                              </Button>
                            )}
                          </>
                        ) : (
                          <span className="rounded-lg bg-white px-2.5 py-1 text-xs font-semibold tabular-nums text-[#3a3a3c]">
                            {item.value} {item.unit}
                          </span>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
