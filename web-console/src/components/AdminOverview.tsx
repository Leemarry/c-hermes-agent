"use client";
import { useCallback, useEffect, useState } from "react";
import { ArrowRight, Cable, ChevronRight, Cpu, Database, Plug, RefreshCw, ShieldCheck, Users } from "lucide-react";
import { Button, InfoTip } from "@/components/ui";
import { FeatureCatalogCard } from "@/components/FeatureCatalogCard";
import { api } from "@/lib/api";
import type { AdminTabKey } from "@/components/rbacLogic";

type Overview = { configured_models: number; enabled_hermes: number; sent_24h: number; failed_24h: number };
const destinations: Array<{ key: AdminTabKey | "ecosystem"; label: string; description: string; icon: typeof Database }> = [
  { key: "tenant_org", label: "组织与成员", description: "部门、成员与角色", icon: Users },
  { key: "models", label: "模型池", description: "模型配置与连通性", icon: Cpu },
  { key: "channels", label: "通道配置", description: "挂载、飞书绑定与投递", icon: Cable },
  { key: "audit", label: "审计与血缘", description: "操作记录与文件来源", icon: ShieldCheck },
  { key: "ecosystem", label: "生态连接", description: "外部 Agent 接入与授权", icon: Plug },
];

export function AdminOverview({ token, onNavigate, onOpenEcosystem }: {
  token: string; onNavigate: (tab: AdminTabKey) => void; onOpenEcosystem: () => void;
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
      Promise.all([api.listPendingRequests(token), api.listPendingGovernance(token), api.listSkillPackages(token, { status: "pending_review" })]),
    ]);
    if (stats.status === "fulfilled") setOverview(stats.value); else setError(true);
    if (reviews.status === "fulfilled") {
      const [requests, governance, skills] = reviews.value;
      setPending(requests.length + governance.pending_assets.length + governance.pending_wiki_revisions.length + skills.length);
    } else setPending(null);
    setRefreshing(false);
  }, [token]);

  useEffect(() => { void refresh(); }, [refresh]);

  const total = overview ? overview.sent_24h + overview.failed_24h : 0;
  const deliveryRate = total === 0 || !overview ? "—" : `${((overview.sent_24h / total) * 100).toFixed(1)}%`;
  const openDestination = (key: AdminTabKey | "ecosystem") => (key === "ecosystem" ? onOpenEcosystem() : onNavigate(key));

  return (
    <div className="space-y-4">
      <div className="admin-page-head">
        <div className="flex items-center gap-1.5">
          <h1 className="whitespace-nowrap">运行概览</h1>
          <InfoTip label="当前租户的关键状态与常用管理入口。">当前租户的关键状态与常用管理入口。</InfoTip>
        </div>
        <Button size="sm" variant="outline" loading={refreshing} onClick={() => void refresh()} icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}>
          刷新
        </Button>
      </div>
      {error && <div role="status" className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-2.5 text-[13px] text-amber-900">总览数据暂时不可用，请检查权限或稍后重试。</div>}

      <section className="admin-panel" aria-label="关键指标">
        <div className="admin-kpi-row">
          <div className="admin-kpi">
            <p className="admin-kpi-label">已配置模型</p>
            <p className="admin-kpi-value">{overview?.configured_models ?? "—"}</p>
            <p className="admin-kpi-hint">当前租户模型池</p>
          </div>
          <div className="admin-kpi">
            <p className="admin-kpi-label">已启用助手挂载</p>
            <p className="admin-kpi-value">{overview?.enabled_hermes ?? "—"}</p>
            <p className="admin-kpi-hint">挂载启用，不代表实时在线</p>
          </div>
          <div className="admin-kpi">
            <p className="admin-kpi-label">待处理审批</p>
            <p className="admin-kpi-value">{pending ?? "—"}</p>
            <p className="admin-kpi-hint">加入申请、文档审核与技能包</p>
          </div>
          <div className="admin-kpi">
            <p className="admin-kpi-label">近 24 小时投递成功率</p>
            <p className="admin-kpi-value">{overview ? deliveryRate : "—"}</p>
            <p className="admin-kpi-hint">{total && overview ? `${overview.sent_24h} 成功 · ${overview.failed_24h} 失败` : "暂无投递记录"}</p>
          </div>
        </div>
      </section>

      <div className="admin-grid-2">
        <section className="admin-panel" aria-labelledby="admin-shortcuts-title">
          <div className="admin-panel-head">
            <div className="flex items-center gap-1.5">
              <h2 id="admin-shortcuts-title" className="admin-panel-title whitespace-nowrap">常用管理</h2>
              <InfoTip label="直接进入对应模块查看明细。">直接进入对应模块查看明细。</InfoTip>
            </div>
          </div>
          <div>
            {destinations.map(({ key, label, description, icon: Icon }) => (
              <button key={key} type="button" onClick={() => openDestination(key)} className="admin-list-row">
                <span className="admin-list-icon"><Icon className="h-4 w-4" strokeWidth={1.75} /></span>
                <span className="min-w-0 flex-1">
                  <span className="admin-list-label block">{label}</span>
                  <span className="admin-list-desc block">{description}</span>
                </span>
                <ChevronRight className="h-4 w-4 shrink-0 text-[#b6bcc7]" strokeWidth={1.75} />
              </button>
            ))}
          </div>
        </section>

        <section className="admin-panel" aria-labelledby="admin-status-title">
          <div className="admin-panel-head">
            <div className="flex items-center gap-1.5">
              <h2 id="admin-status-title" className="admin-panel-title whitespace-nowrap">系统状态</h2>
              <InfoTip label="只读摘要，明细见各管理模块。">只读摘要，明细见各管理模块。</InfoTip>
            </div>
          </div>
          <div>
            <div className="admin-status-row"><span>模型池</span><strong>{overview ? `${overview.configured_models} 个已配置` : "加载中"}</strong></div>
            <div className="admin-status-row"><span>助手挂载</span><strong>{overview ? `${overview.enabled_hermes} 个已启用` : "加载中"}</strong></div>
            <div className="admin-status-row"><span>待处理审批</span><strong>{pending ?? "—"}</strong></div>
            <div className="admin-status-row">
              <span>近 24 小时投递</span>
              <strong className={overview && overview.failed_24h > 0 ? "text-amber-700" : "text-emerald-700"}>
                {overview ? `${overview.sent_24h} 成功 / ${overview.failed_24h} 失败` : "加载中"}
              </strong>
            </div>
            <div className="p-4">
              <Button variant="outline" size="sm" onClick={() => onNavigate("delivery")}>
                查看投递日志 <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} />
              </Button>
            </div>
          </div>
        </section>
      </div>

      <FeatureCatalogCard token={token} onOpenLimits={() => onNavigate("storage")} />
    </div>
  );
}
