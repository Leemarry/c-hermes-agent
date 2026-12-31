"use client";

import { useCallback, useEffect, useState } from "react";
import { Activity, ArrowRight, Bot, Database, GitBranch, Plug, ShieldCheck } from "lucide-react";
import { Button, Card, PageHeader, StatTile } from "@/components/ui";
import { api } from "@/lib/api";
import type { AdminTabKey } from "@/components/rbacLogic";

type Overview = {
  configured_models: number;
  enabled_hermes: number;
  sent_24h: number;
  failed_24h: number;
};

const destinations: Array<{ key: AdminTabKey | "ecosystem"; label: string; description: string; icon: typeof Database }> = [
  { key: "tenant_org", label: "组织与成员", description: "租户、部门、成员与角色权限", icon: ShieldCheck },
  { key: "models", label: "模型池", description: "模型配置和连通性管理", icon: Database },
  { key: "channels", label: "Hermes 与通道", description: "挂载、飞书绑定和投递日志", icon: Bot },
  { key: "audit", label: "审计与血缘", description: "查看操作记录和文件来源", icon: GitBranch },
  { key: "ecosystem", label: "生态连接", description: "管理外部 Agent 的接入与授权", icon: Plug },
];

export function AdminOverview({ token, onNavigate, onOpenEcosystem }: {
  token: string;
  onNavigate: (tab: AdminTabKey) => void;
  onOpenEcosystem: () => void;
}) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [pending, setPending] = useState<number | null>(null);
  const [error, setError] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const refresh = useCallback(async () => {
    setRefreshing(true);
    setError(false);
    const [stats, reviews] = await Promise.allSettled([
      api.systemOverview(token),
      Promise.all([
        api.listPendingRequests(token),
        api.listPendingGovernance(token),
        api.listSkillPackages(token, { status: "pending_review" }),
      ]),
    ]);
    if (stats.status === "fulfilled") setOverview(stats.value);
    else setError(true);
    if (reviews.status === "fulfilled") {
      const [requests, governance, skills] = reviews.value;
      setPending(requests.length + governance.pending_assets.length + governance.pending_wiki_revisions.length + skills.length);
    } else {
      setPending(null);
    }
    setRefreshing(false);
  }, [token]);
  useEffect(() => {
    void refresh();
  }, [refresh]);
  const total = overview ? overview.sent_24h + overview.failed_24h : 0;
  const deliveryRate = total === 0 ? "暂无投递" : ((overview!.sent_24h / total) * 100).toFixed(1) + "%";
  return (
    <div className="space-y-5">
      <PageHeader icon={Activity} title="后台总览与运行状态" description="管理组织、权限、审批和审计，并查看当前运行状态。">
        <Button size="sm" variant="outline" loading={refreshing} onClick={() => void refresh()}><Activity className="h-4 w-4" />刷新运行状态</Button>
      </PageHeader>
      {error && <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">总览数据暂时不可用，请检查权限或稍后重试。</div>}
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile label="已配置模型" value={overview?.configured_models ?? "—"} hint="当前租户模型池" tone="blue" />
        <StatTile label="启用的 Hermes" value={overview?.enabled_hermes ?? "—"} hint="挂载已启用，不代表当前在线" tone="indigo" />
        <StatTile label="待处理审批与技能" value={pending ?? "—"} hint="加入申请、文档审核与技能包" tone="amber" />
        <StatTile label="近 24 小时投递成功率" value={overview ? deliveryRate : "—"} hint={total ? overview!.sent_24h + " 成功 · " + overview!.failed_24h + " 失败" : "暂无投递记录"} tone="green" />
      </div>
      <section aria-labelledby="admin-shortcuts-title">
        <div className="mb-3 flex items-center justify-between">
          <div><h2 id="admin-shortcuts-title" className="text-sm font-semibold text-slate-900">管理入口</h2><p className="mt-1 text-xs text-slate-500">进入对应模块查看明细和执行管理操作。</p></div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {destinations.map(({ key, label, description, icon: Icon }) => (
            <Card key={label} className="p-4">
              <div className="flex items-start gap-3">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-lg bg-slate-50 text-slate-700"><Icon className="h-4 w-4" /></span>
                <div className="min-w-0 flex-1"><h3 className="text-sm font-semibold text-slate-900">{label}</h3><p className="mt-1 text-xs leading-5 text-slate-500">{description}</p></div>
              </div>
              <Button className="mt-3" size="sm" variant="outline" onClick={() => key === "ecosystem" ? onOpenEcosystem() : onNavigate(key)}>
                打开模块 <ArrowRight className="h-3.5 w-3.5" />
              </Button>
            </Card>
          ))}
        </div>
      </section>
    </div>
  );
}
