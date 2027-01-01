"use client";
import { useCallback, useEffect, useState } from "react";
import { Blocks, RefreshCw } from "lucide-react";
import { Badge, Button, Card, EmptyState, InfoTip, PageHeader, Skeleton, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { BizModuleAdminItem } from "@/lib/types";
interface AdminBizModulesPanelProps { token: string; onChanged?: () => void; }
const SOURCE_LABELS: Record<BizModuleAdminItem["source"], string> = { db: "服务自动注册", disk: "本地清单", "db+disk": "服务注册 + 本地清单", test: "测试注册", };
export function AdminBizModulesPanel({ token, onChanged }: AdminBizModulesPanelProps) {
  const toast = useToast();
  const [services, setServices] = useState<BizModuleAdminItem[]>([]);
  const [tenantName, setTenantName] = useState("");
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await api.listAdminBizModules(token);
      setServices(data.services || []);
      setTenantName(data.tenant_name || "");
    } catch (err) {
      setError((err as Error).message || "加载业务模块列表失败");
    } finally {
      setLoading(false);
    }
  }, [token]);
  useEffect(() => { void load(); }, [load]);
  const toggleModule = async (item: BizModuleAdminItem) => {
    if (savingId) return;
    setSavingId(item.id);
    const nextEnabled = services.filter((svc) => (svc.id === item.id ? !item.enabled : svc.enabled)).map((svc) => svc.id);
    try {
      const data = await api.updateAdminBizModules(token, nextEnabled);
      setServices(data.services || []);
      toast.success(item.enabled ? `已停用「${item.name}」` : `已开通「${item.name}」`);
      onChanged?.();
    } catch (err) {
      toast.error((err as Error).message || "更新业务模块开关失败");
    } finally {
      setSavingId(null);
    }
  };
  return (
    <div className="space-y-4">
      <PageHeader icon={Blocks} title="业务模块"
        description={`管理${tenantName ? `「${tenantName}」` : "当前企业"}已开通的独立业务网页服务。未开通的模块不会出现在侧栏，接口与权限也会一并拦截。`}>
        <Button size="sm" variant="outline" onClick={() => void load()} disabled={loading} icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />}>刷新</Button>
      </PageHeader>
      {error && <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700" role="alert">{error}</div>}
      {loading ? (
        <Card className="space-y-3 p-5"><Skeleton className="h-6 w-48" /><Skeleton className="h-14 w-full" /></Card>
      ) : services.length === 0 ? (
        <EmptyState icon={Blocks} className="space-y-1 py-8">
          <p className="text-sm font-semibold text-[#2c2c2e]">暂无已注册的业务模块</p>
          <InfoTip label="启动独立业务网页服务并配置服务注册凭证后，它会自动出现在这里供按企业开通。">启动独立业务网页服务并配置服务注册凭证后，它会自动出现在这里供按企业开通。</InfoTip>
        </EmptyState>
      ) : (
        <Card className="divide-y divide-black/[0.05] px-4">
          {services.map((item) => (
            <div key={item.id} className="flex flex-wrap items-center justify-between gap-4 py-3.5">
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold text-[#111112]">{item.name}</span>
                  <span className="rounded bg-black/[0.04] px-1.5 py-0.5 font-mono text-[11px] text-[#8e8e93]">{item.id}</span>
                  <span className="text-[11px] text-[#8e8e93]">v{item.version}</span>
                  <Badge tone={item.enabled ? "green" : "gray"}>{item.enabled ? "已开通" : "未开通"}</Badge>
                </div>
                <p className="text-xs text-[#8e8e93]">来源：{SOURCE_LABELS[item.source]} · 菜单 {item.menu_count} 项 · 权限 {item.permission_count} 项</p>
                {item.web_entry_url && <p className="truncate font-mono text-[11px] text-[#8e8e93]">页面入口：{item.web_entry_url}</p>}
              </div>
              <Button size="sm" variant={item.enabled ? "outline" : "primary"} disabled={savingId !== null} onClick={() => void toggleModule(item)}>
                {savingId === item.id ? "保存中…" : item.enabled ? "停用" : "开通"}
              </Button>
            </div>
          ))}
        </Card>
      )}
    </div>
  );
}
