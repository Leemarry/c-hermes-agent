"use client";
import { useEffect, useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { Badge, Button, Card, InfoTip, Skeleton, Textarea, cn, useBusy, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { PromptTemplateItem } from "@/lib/types";
export function PromptTemplatesCard({ token }: { token: string }) {
  const toast = useToast();
  const { busy, run } = useBusy("提示词模板操作失败");
  const [items, setItems] = useState<PromptTemplateItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeKey, setActiveKey] = useState("");
  const [draft, setDraft] = useState("");
  useEffect(() => {
    let alive = true;
    api.listPromptTemplates(token).then(
      (rows) => { if (!alive) return; setItems(rows); if (rows[0]) { setActiveKey(rows[0].key); setDraft(rows[0].custom_text || ""); } setLoading(false); },
      () => { if (!alive) return; setItems([]); setLoading(false); },
    );
    return () => { alive = false; };
  }, [token]);
  const active = items.find((i) => i.key === activeKey) || items[0] || null;
  const selectItem = (item: PromptTemplateItem) => { setActiveKey(item.key); setDraft(item.custom_text || ""); };
  const save = (text: string) => {
    if (!active) return;
    return run(`prompt-${active.key}`, async () => {
      const updated = await api.savePromptTemplate(token, active.key, text.trim());
      setItems((prev) => prev.map((it) => (it.key === updated.key ? updated : it)));
      setDraft(updated.custom_text || "");
      toast.success(updated.source === "tenant" ? `已更新「${updated.title}」全局模板` : `已恢复「${updated.title}」默认模板`);
    });
  };
  const saving = active ? busy === `prompt-${active.key}` : false;
  return (
    <Card className="p-6">
      <div className="flex items-start gap-3">
        <span className="ui-page-icon"><SlidersHorizontal className="h-4 w-4" strokeWidth={1.75} /></span>
        <div className="flex min-w-0 items-center gap-1.5">
          <h3 className="ui-title whitespace-nowrap">提示词模板</h3>
          <InfoTip label="所有系统 AI 能力共享这里配置的模板；输出格式（JSON / 溯源标记 / 安全防注入）由代码统一约束，业务判断标准可随时在此调整。">所有系统 AI 能力共享这里配置的模板；输出格式（JSON / 溯源标记 / 安全防注入）由代码统一约束，业务判断标准可随时在此调整。</InfoTip>
        </div>
      </div>
      {loading ? (
        <div className="mt-4 space-y-2"><Skeleton className="h-10 w-full rounded-lg" /><Skeleton className="h-24 w-full rounded-lg" /></div>
      ) : items.length === 0 ? (
        <p className="mt-4 text-sm text-[#8e8e93]">暂无可配置的提示词模板。</p>
      ) : (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            {items.map((item) => {
              const selected = active?.key === item.key;
              return (
                <button key={item.key} type="button" onClick={() => selectItem(item)}
                  className={cn("flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs transition-colors", selected ? "border-[#0071e3] bg-[#0071e3]/10 font-semibold text-[#111112]" : "border-black/[0.08] bg-white text-[#666668] hover:border-black/[0.16]")}>
                  <span>{item.title}</span>
                  <Badge tone={item.source === "tenant" ? "green" : "gray"}>{item.source === "tenant" ? "已自定义" : "默认"}</Badge>
                </button>
              );
            })}
          </div>
          {active && (
            <div className="space-y-2.5 rounded-2xl border border-black/[0.06] p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5 text-xs text-[#666668]">
                  <span className="truncate font-semibold text-[#111112]">{active.title}</span>
                  <span className="whitespace-nowrap">· 生效位置：{active.where_used}</span>
                  {active.supports_drawer_override && <InfoTip label="支持单空间在审批台单独覆盖此模板。">支持单空间在审批台单独覆盖此模板。</InfoTip>}
                </div>
                <Badge tone={active.source === "tenant" ? "green" : "gray"}>{active.source === "tenant" ? "当前：全局自定义" : "当前：系统默认"}</Badge>
              </div>
              <div className="flex items-center gap-1.5 text-[11px] text-[#8e8e93]"><InfoTip label={active.description || "该模板的用途说明"}>{active.description || "该模板的用途说明"}</InfoTip><span>模板说明</span></div>
              <Textarea rows={4} maxLength={1500} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={active.default_text} />
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 text-[11px] text-[#8e8e93]"><InfoTip label="留空或点「恢复默认」即使用上方灰字默认模板。">留空或点「恢复默认」即使用上方灰字默认模板。</InfoTip><span>留空即默认</span></span>
                <div className="flex gap-2">
                  <Button variant="outline" size="xs" disabled={saving || active.source === "default"} onClick={() => void save("")}>恢复默认</Button>
                  <Button variant="primary" size="xs" loading={saving} onClick={() => void save(draft)}>保存模板</Button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
