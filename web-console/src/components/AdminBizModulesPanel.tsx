"use client";
import { useCallback, useEffect, useState } from "react";
import { Blocks, Cpu, KeyRound, RefreshCw, Send, Trash2, Webhook } from "lucide-react";
import { Badge, Button, Card, EmptyState, Field, InfoTip, Input, PageHeader, Select, Skeleton, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { BizModuleAdminItem, ExternalEventDeliveryItem, ExternalEventSubscriptionItem, HarnessRegistrationItem } from "@/lib/types";
interface AdminBizModulesPanelProps { token: string; onChanged?: () => void; }
const SOURCE_LABELS: Record<BizModuleAdminItem["source"], string> = { db: "服务自动注册", disk: "本地清单", "db+disk": "服务注册 + 本地清单", test: "测试注册", };
export function AdminBizModulesPanel({ token, onChanged }: AdminBizModulesPanelProps) {
  const toast = useToast();
  const [services, setServices] = useState<BizModuleAdminItem[]>([]);
  const [tenantName, setTenantName] = useState("");
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [subs, setSubs] = useState<ExternalEventSubscriptionItem[]>([]);
  const [subServiceId, setSubServiceId] = useState("external_app");
  const [subName, setSubName] = useState("");
  const [subMode, setSubMode] = useState<"webhook" | "sse">("webhook");
  const [subUrl, setSubUrl] = useState("");
  const [subEvents, setSubEvents] = useState("*");
  const [subBusy, setSubBusy] = useState<string | null>(null);
  const [createdSecret, setCreatedSecret] = useState<string | null>(null);
  const [deliveriesSubId, setDeliveriesSubId] = useState<string | null>(null);
  const [deliveries, setDeliveries] = useState<ExternalEventDeliveryItem[]>([]);
  const [harnessRegs, setHarnessRegs] = useState<HarnessRegistrationItem[]>([]);
  const [regName, setRegName] = useState("");
  const [regType, setRegType] = useState<HarnessRegistrationItem["harness_type"]>("local_private");
  const [regUrl, setRegUrl] = useState("");
  const [regPrivacy, setRegPrivacy] = useState<"cloud_allowed" | "local_only">("local_only");
  const [regBusy, setRegBusy] = useState<string | null>(null);
  const [issuedHarnessKey, setIssuedHarnessKey] = useState<string | null>(null);
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [data, subData, regData] = await Promise.all([
        api.listAdminBizModules(token),
        api.listExternalEventSubscriptions(token).catch(() => ({ subscriptions: [] })),
        api.listHarnessRegistrations(token).catch(() => ({ registrations: [] })),
      ]);
      setServices(data.services || []);
      setTenantName(data.tenant_name || "");
      setSubs(subData.subscriptions || []);
      setHarnessRegs(regData.registrations || []);
    } catch (err) {
      setError((err as Error).message || "加载业务模块列表失败");
    } finally {
      setLoading(false);
    }
  }, [token]);
  const handleCreateHarnessReg = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!regName.trim() || regBusy) return;
    setRegBusy("create");
    try {
      const isLocal = regType === "local_private";
      const maxPrivacy = regType === "byo" ? "cloud_allowed" : regPrivacy;
      const created = await api.createHarnessRegistration(token, {
        name: regName.trim(),
        harness_type: regType,
        endpoint_url: regUrl.trim(),
        is_local_private: isLocal,
        max_privacy_mode: maxPrivacy,
      });
      setIssuedHarnessKey(created.harness_key || null);
      setRegName("");
      setRegUrl("");
      toast.success(`已登记 Harness 节点「${created.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "登记 Harness 节点失败");
    } finally {
      setRegBusy(null);
    }
  };
  const handleToggleHarnessReg = async (reg: HarnessRegistrationItem) => {
    if (regBusy) return;
    setRegBusy(`toggle-${reg.id}`);
    try {
      const next = reg.status === "active" ? "disabled" : "active";
      await api.updateHarnessRegistration(token, reg.id, { status: next });
      toast.success(next === "active" ? `已启用节点「${reg.name}」` : `已停用节点「${reg.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "更新节点状态失败");
    } finally {
      setRegBusy(null);
    }
  };
  const handleRotateHarnessKey = async (reg: HarnessRegistrationItem) => {
    if (regBusy) return;
    setRegBusy(`rot-${reg.id}`);
    try {
      const updated = await api.updateHarnessRegistration(token, reg.id, { rotate_key: true });
      setIssuedHarnessKey(updated.harness_key || null);
      toast.success(`已轮换「${reg.name}」的 X-Harness-Key 凭证`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "轮换节点凭证失败");
    } finally {
      setRegBusy(null);
    }
  };
  const handleDeleteHarnessReg = async (reg: HarnessRegistrationItem) => {
    if (regBusy) return;
    setRegBusy(`del-${reg.id}`);
    try {
      await api.deleteHarnessRegistration(token, reg.id);
      toast.success(`已移除节点「${reg.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "移除节点失败");
    } finally {
      setRegBusy(null);
    }
  };
  const handleCreateSub = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!subName.trim() || subBusy) return;
    setSubBusy("create");
    try {
      const eventTypes = subEvents.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
      const created = await api.createExternalEventSubscription(token, {
        service_id: subServiceId.trim() || "external_app",
        name: subName.trim(),
        delivery_mode: subMode,
        webhook_url: subMode === "webhook" ? subUrl.trim() : null,
        event_types: eventTypes.length ? eventTypes : ["*"],
      });
      setCreatedSecret(created.signing_secret || null);
      setSubName("");
      setSubUrl("");
      toast.success(`已创建外部事件订阅「${created.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "创建外部事件订阅失败");
    } finally {
      setSubBusy(null);
    }
  };
  const handleToggleSub = async (sub: ExternalEventSubscriptionItem) => {
    if (subBusy) return;
    setSubBusy(`toggle-${sub.id}`);
    try {
      await api.updateExternalEventSubscription(token, sub.id, { is_enabled: !sub.is_enabled });
      toast.success(sub.is_enabled ? `已停用「${sub.name}」` : `已启用「${sub.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "更新订阅状态失败");
    } finally {
      setSubBusy(null);
    }
  };
  const handleTestSub = async (sub: ExternalEventSubscriptionItem) => {
    if (subBusy) return;
    setSubBusy(`test-${sub.id}`);
    try {
      const d = await api.testExternalEventSubscription(token, sub.id);
      toast.success(`测试事件已触发：状态 ${d.status}${d.http_status ? ` (HTTP ${d.http_status})` : ""}`);
      if (deliveriesSubId === sub.id) {
        const res = await api.listExternalEventDeliveries(token, sub.id);
        setDeliveries(res.deliveries || []);
      }
    } catch (err) {
      toast.error((err as Error).message || "触发测试事件失败");
    } finally {
      setSubBusy(null);
    }
  };
  const handleDeleteSub = async (sub: ExternalEventSubscriptionItem) => {
    if (subBusy) return;
    setSubBusy(`del-${sub.id}`);
    try {
      await api.deleteExternalEventSubscription(token, sub.id);
      toast.success(`已删除订阅「${sub.name}」`);
      if (deliveriesSubId === sub.id) { setDeliveriesSubId(null); setDeliveries([]); }
      await load();
    } catch (err) {
      toast.error((err as Error).message || "删除订阅失败");
    } finally {
      setSubBusy(null);
    }
  };
  const handleLoadDeliveries = async (subId: string) => {
    if (deliveriesSubId === subId) { setDeliveriesSubId(null); setDeliveries([]); return; }
    setDeliveriesSubId(subId);
    try {
      const res = await api.listExternalEventDeliveries(token, subId);
      setDeliveries(res.deliveries || []);
    } catch (err) {
      toast.error((err as Error).message || "加载投递日志失败");
    }
  };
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
          <InfoTip label="开通独立业务网页应用并配置接入密钥后，它会自动出现在这里供按企业开通。">开通独立业务网页应用并配置接入密钥后，它会自动出现在这里供按企业开通。</InfoTip>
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
      <Card className="space-y-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Webhook className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
            <h3 className="text-sm font-semibold text-[#111112]">外部事件订阅（Webhook HMAC-SHA256 / SSE）</h3>
          </div>
          <span className="text-xs text-[#8e8e93]">个人空间永不外发 · 停用 AI 空间仅发元数据</span>
        </div>
        {createdSecret && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
            <div className="font-semibold">签名密钥仅展示一次，请立即保存用于校验 X-DrawerHub-Signature：</div>
            <code className="mt-1 block break-all font-mono">{createdSecret}</code>
          </div>
        )}
        <form onSubmit={handleCreateSub} className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
          <Field label="服务标识"><Input value={subServiceId} onChange={(e) => setSubServiceId(e.target.value)} required className="py-1.5 text-xs" /></Field>
          <Field label="订阅名称"><Input value={subName} onChange={(e) => setSubName(e.target.value)} placeholder="如：空间变更回调" required className="py-1.5 text-xs" /></Field>
          <Field label="投递模式">
            <Select value={subMode} onChange={(e) => setSubMode(e.target.value as "webhook" | "sse")} className="ui-input-sm py-1.5 text-xs">
              <option value="webhook">Webhook (HMAC)</option>
              <option value="sse">SSE 事件流</option>
            </Select>
          </Field>
          <Field label={subMode === "webhook" ? "Webhook URL" : "事件过滤（逗号分隔）"}>
            {subMode === "webhook" ? (
              <Input value={subUrl} onChange={(e) => setSubUrl(e.target.value)} placeholder="https://service.example/hook" required className="py-1.5 text-xs" />
            ) : (
              <Input value={subEvents} onChange={(e) => setSubEvents(e.target.value)} placeholder="* 或 drawer.forked,user.offboarded" className="py-1.5 text-xs" />
            )}
          </Field>
          <Button type="submit" size="sm" variant="dark" loading={subBusy === "create"}>添加订阅</Button>
        </form>
        {subs.length === 0 ? (
          <p className="py-2 text-xs text-[#8e8e93]">暂无外部事件订阅。</p>
        ) : (
          <div className="divide-y divide-black/[0.05]">
            {subs.map((sub) => (
              <div key={sub.id} className="space-y-2 py-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="text-sm font-medium text-[#111112]">{sub.name}</span>
                      <Badge tone="blue">{sub.delivery_mode.toUpperCase()}</Badge>
                      <Badge tone={sub.is_enabled ? "green" : "gray"}>{sub.is_enabled ? "运行中" : "已停用"}</Badge>
                      <span className="font-mono text-[11px] text-[#8e8e93]">{sub.service_id}</span>
                    </div>
                    <p className="truncate font-mono text-[11px] text-[#8e8e93]">
                      {sub.delivery_mode === "webhook" ? sub.webhook_url : `/api/v1/biz-registry/event-subscriptions/${sub.id}/stream`} · 事件：{sub.event_types.join(", ")}
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <Button size="xs" variant="outline" loading={subBusy === `test-${sub.id}`} icon={<Send className="h-3 w-3" strokeWidth={1.75} />} onClick={() => void handleTestSub(sub)}>测试</Button>
                    <Button size="xs" variant="outline" onClick={() => void handleLoadDeliveries(sub.id)}>{deliveriesSubId === sub.id ? "收起日志" : "投递日志"}</Button>
                    <Button size="xs" variant="outline" loading={subBusy === `toggle-${sub.id}`} onClick={() => void handleToggleSub(sub)}>{sub.is_enabled ? "停用" : "启用"}</Button>
                    <Button size="xs" variant="danger-outline" loading={subBusy === `del-${sub.id}`} icon={<Trash2 className="h-3 w-3" strokeWidth={1.75} />} onClick={() => void handleDeleteSub(sub)}>删除</Button>
                  </div>
                </div>
                {deliveriesSubId === sub.id && (
                  <div className="rounded-xl border border-black/[0.06] bg-slate-50 p-2.5 text-xs">
                    {deliveries.length === 0 ? <p className="text-[#8e8e93]">暂无投递记录</p> : (
                      <div className="space-y-1">
                        {deliveries.map((d) => (
                          <div key={d.id} className="flex flex-wrap items-center justify-between gap-2 font-mono text-[11px]">
                            <span>{d.event_type} · {d.status}{d.http_status ? ` (${d.http_status})` : ""} · 尝试 {d.attempt_count}/{d.max_attempts}</span>
                            <span className="text-[#8e8e93]">{d.last_error || d.delivered_at || d.created_at || ""}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Card>
      <Card className="space-y-3 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Cpu className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
            <h3 className="text-sm font-semibold text-[#111112]">Harness 节点与生态接入（本地私有 / Hermes / BYO）</h3>
          </div>
          <span className="text-xs text-[#8e8e93]">BYO 硬封顶 cloud_allowed · 变更地址自动轮换密钥</span>
        </div>
        {issuedHarnessKey && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
            <div className="font-semibold">X-Harness-Key 仅展示一次，请妥善配置到对应 Harness 节点：</div>
            <code className="mt-1 block break-all font-mono">{issuedHarnessKey}</code>
          </div>
        )}
        <form onSubmit={handleCreateHarnessReg} className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-5 lg:items-end">
          <Field label="节点名称"><Input value={regName} onChange={(e) => setRegName(e.target.value)} placeholder="如：机房私有 Harness" required className="py-1.5 text-xs" /></Field>
          <Field label="节点类型">
            <Select value={regType} onChange={(e) => {
              const v = e.target.value as HarnessRegistrationItem["harness_type"];
              setRegType(v);
              setRegPrivacy(v === "local_private" ? "local_only" : "cloud_allowed");
            }} className="ui-input-sm py-1.5 text-xs">
              <option value="local_private">本地私有模型节点</option>
              <option value="hermes">Hermes 通道适配器</option>
              <option value="byo">BYO 外部客户端</option>
              <option value="platform">平台标准 Harness</option>
            </Select>
          </Field>
          <Field label="节点地址（可选）"><Input value={regUrl} onChange={(e) => setRegUrl(e.target.value)} placeholder="http://10.0.0.8:8200" className="py-1.5 text-xs" /></Field>
          <Field label="最高隐私档位">
            <Select value={regType === "byo" ? "cloud_allowed" : regPrivacy} disabled={regType === "byo"} onChange={(e) => setRegPrivacy(e.target.value as "cloud_allowed" | "local_only")} className="ui-input-sm py-1.5 text-xs">
              <option value="cloud_allowed">cloud_allowed（云端可读空间）</option>
              {regType === "local_private" && <option value="local_only">local_only（含内网私有空间）</option>}
            </Select>
          </Field>
          <Button type="submit" size="sm" variant="dark" loading={regBusy === "create"}>登记节点</Button>
        </form>
        {harnessRegs.length === 0 ? (
          <p className="py-2 text-xs text-[#8e8e93]">暂无已登记的外部或本地私有 Harness 节点。</p>
        ) : (
          <div className="divide-y divide-black/[0.05]">
            {harnessRegs.map((reg) => (
              <div key={reg.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                <div className="min-w-0 space-y-0.5">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="text-sm font-medium text-[#111112]">{reg.name}</span>
                    <Badge tone={reg.harness_type === "local_private" ? "green" : reg.harness_type === "byo" ? "amber" : "blue"}>{reg.harness_type}</Badge>
                    <Badge tone={reg.max_privacy_mode === "local_only" ? "indigo" : "gray"}>{reg.max_privacy_mode}</Badge>
                    <Badge tone={reg.status === "active" ? "green" : "red"}>{reg.status === "active" ? "运行中" : "已停用"}</Badge>
                  </div>
                  <p className="truncate font-mono text-[11px] text-[#8e8e93]">
                    {reg.endpoint_url || "未填固定地址"} · 最近活跃：{reg.last_seen_at || "尚未使用"}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button size="xs" variant="outline" loading={regBusy === `rot-${reg.id}`} icon={<KeyRound className="h-3 w-3" strokeWidth={1.75} />} onClick={() => void handleRotateHarnessKey(reg)}>轮换密钥</Button>
                  <Button size="xs" variant="outline" loading={regBusy === `toggle-${reg.id}`} onClick={() => void handleToggleHarnessReg(reg)}>{reg.status === "active" ? "停用" : "启用"}</Button>
                  <Button size="xs" variant="danger-outline" loading={regBusy === `del-${reg.id}`} icon={<Trash2 className="h-3 w-3" strokeWidth={1.75} />} onClick={() => void handleDeleteHarnessReg(reg)}>移除</Button>
                </div>
              </div>
            ))}
          </div>
        )}
      </Card>
    </div>
  );
}
