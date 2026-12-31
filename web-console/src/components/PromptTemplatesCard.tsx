"use client";
import React, { useEffect, useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import { Badge, Button, Card, Skeleton, Textarea, cn, useBusy, useToast } from "@/components/ui";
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
      (rows) => {
        if (!alive) return;
        setItems(rows);
        if (rows[0]) {
          setActiveKey(rows[0].key);
          setDraft(rows[0].custom_text || "");
        }
        setLoading(false);
      },
      () => {
        if (!alive) return;
        setItems([]);
        setLoading(false);
      },
    );
    return () => {
      alive = false;
    };
  }, [token]);

  const active = items.find((i) => i.key === activeKey) || items[0] || null;

  const selectItem = (item: PromptTemplateItem) => {
    setActiveKey(item.key);
    setDraft(item.custom_text || "");
  };

  const save = (text: string) => {
    if (!active) return;
    return run(`prompt-${active.key}`, async () => {
      const updated = await api.savePromptTemplate(token, active.key, text.trim());
      setItems((prev) => prev.map((it) => (it.key === updated.key ? updated : it)));
      setDraft(updated.custom_text || "");
      toast.success(
        updated.source === "tenant" ? `已更新「${updated.title}」全局模板` : `已恢复「${updated.title}」默认模板`,
      );
    });
  };

  return (
    <Card className="p-6">
      <h3 className="f ic g2 text-base f7 c9">
        <SlidersHorizontal className="h-5 w-5 ci6" /> AI 提示词模板中心（统一入口）
      </h3>
      <p className="m1 tx c5">
        所有系统 AI 能力共享这里配置的模板；输出格式（JSON / 溯源标记 /
        安全防注入）由代码统一约束，业务判断标准可随时在此调整。
      </p>
      {loading ? (
        <div className="m4 space-y-2">
          <Skeleton className="h-10 wf r2" />
          <Skeleton className="h-24 wf r2" />
        </div>
      ) : items.length === 0 ? (
        <p className="m4 tx c5">暂无可配置的提示词模板。</p>
      ) : (
        <div className="m4 v3">
          <div className="f fw g2">
            {items.map((item) => {
              const selected = active?.key === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => selectItem(item)}
                  className={cn(
                    "f ic g1.5 r2 b px-3 py-1.5 tx tc",
                    selected ? "border-indigo-500 bg-indigo-50 c9 f6" : "b2 bg-white c6 hb3",
                  )}
                >
                  <span>{item.title}</span>
                  <Badge tone={item.source === "tenant" ? "green" : "gray"}>
                    {item.source === "tenant" ? "已自定义" : "默认"}
                  </Badge>
                </button>
              );
            })}
          </div>
          {active && (
            <div className="r2 b b2 bg-slate-50/70 p-3 v2">
              <div className="f fw ic jb g2">
                <div className="tx c7">
                  <span className="f6 c9">{active.title}</span> · 生效位置：{active.where_used}
                  {active.supports_drawer_override && (
                    <span className="ml-2 text-indigo-700">（支持单抽屉在审批台单独覆盖）</span>
                  )}
                </div>
                <Badge tone={active.source === "tenant" ? "green" : "gray"}>
                  {active.source === "tenant" ? "当前：全局自定义模板" : "当前：系统默认模板"}
                </Badge>
              </div>
              <p className="t1 c5">{active.description}</p>
              <Textarea
                rows={4}
                maxLength={1500}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder={active.default_text}
              />
              <div className="f fw ic jb g2">
                <span className="t1 c5">留空或点「恢复默认」即使用上方灰字默认模板。</span>
                <div className="f g2">
                  <Button
                    variant="outline"
                    size="xs"
                    disabled={busy === `prompt-${active.key}` || active.source === "default"}
                    onClick={() => void save("")}
                  >
                    恢复默认
                  </Button>
                  <Button
                    variant="primary"
                    size="xs"
                    loading={busy === `prompt-${active.key}`}
                    onClick={() => void save(draft)}
                  >
                    保存模板
                  </Button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
