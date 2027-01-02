"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Plug, Plus, RefreshCw, ShieldAlert, ShieldCheck, Trash2, Zap } from "lucide-react";
import { Badge, Button, Card, Field, Input, Select, useToast } from "@/components/ui";
import { can } from "@/components/rbacLogic";
import { api } from "@/lib/api";
import type { ExternalMcpServerItem, User } from "@/lib/types";

export interface ExternalMcpPanelProps {
  token: string;
  currentUser: User;
  mountId?: string | null;
  compact?: boolean;
}

export function ExternalMcpPanel({ token, currentUser, mountId = null, compact = false }: ExternalMcpPanelProps) {
  const toast = useToast();
  const isOrgAdmin =
    currentUser.global_role === "super_admin"
    || can(currentUser, "admin.models.manage")
    || can(currentUser, "admin.channels.manage");
  const [servers, setServers] = useState<ExternalMcpServerItem[]>([]);
  const [authorizedSummary, setAuthorizedSummary] = useState<{ count: number; pruned: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [probingId, setProbingId] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);

  const [name, setName] = useState("");
  const [endpointUrl, setEndpointUrl] = useState("");
  const [ownerScope, setOwnerScope] = useState<"user_personal" | "org_shared">("user_personal");
  const [authType, setAuthType] = useState<"none" | "bearer" | "api_key_header">("none");
  const [credential, setCredential] = useState("");
  const [allowlistText, setAllowlistText] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [rows, authTools] = await Promise.all([
        api.listExternalMcpServers(token),
        api.listAuthorizedExternalMcpTools(token, mountId ? { mount_id: mountId } : {}).catch(() => null),
      ]);
      setServers(Array.isArray(rows) ? rows : []);
      if (authTools) {
        setAuthorizedSummary({ count: authTools.tools.length, pruned: authTools.pruned_count });
      }
    } catch (err) {
      toast.error((err as Error).message || "加载外部 MCP 治理列表失败");
    } finally {
      setLoading(false);
    }
  }, [token, mountId, toast]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim() || !endpointUrl.trim() || creating) return;
    setCreating(true);
    try {
      await api.createExternalMcpServer(token, {
        name: name.trim(),
        endpoint_url: endpointUrl.trim(),
        owner_scope: isOrgAdmin ? ownerScope : "user_personal",
        auth_type: authType,
        credential: authType !== "none" && credential.trim() ? credential.trim() : null,
        required_scope: "mcp:external:call",
        allowed_tool_names: allowlistText.split(/[、,，\s]+/).map((s) => s.trim()).filter(Boolean),
      });
      toast.success("已登记外部 MCP 服务，请点击「探测工具」验证连通性");
      setName("");
      setEndpointUrl("");
      setCredential("");
      setAllowlistText("");
      setShowForm(false);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "登记外部 MCP 服务失败");
    } finally {
      setCreating(false);
    }
  };

  const handleProbe = async (srv: ExternalMcpServerItem) => {
    if (probingId) return;
    setProbingId(srv.id);
    try {
      const res = await api.probeExternalMcpServer(token, srv.id);
      if (res.ok) toast.success(`探测成功：发现 ${res.tool_count} 个工具`);
      else toast.error(`探测失败：${res.error || "连接异常"}`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "探测外部 MCP 失败");
    } finally {
      setProbingId(null);
    }
  };

  const handleToggle = async (srv: ExternalMcpServerItem) => {
    try {
      await api.updateExternalMcpServer(token, srv.id, { is_enabled: !srv.is_enabled });
      await load();
    } catch (err) {
      toast.error((err as Error).message || "切换状态失败");
    }
  };

  const handleDelete = async (srv: ExternalMcpServerItem) => {
    try {
      await api.deleteExternalMcpServer(token, srv.id);
      toast.success(`已移除外部 MCP「${srv.name}」`);
      await load();
    } catch (err) {
      toast.error((err as Error).message || "删除失败");
    }
  };

  return (
    <Card className={compact ? "space-y-3 p-4" : "space-y-4 p-5"}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-1.5 text-sm font-semibold text-[#111112]">
            <Plug className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
            外部 MCP 工具安全治理
          </h3>
          <p className="mt-0.5 text-xs text-[#6e6e73]">
            登记外部 MCP 服务并实时探测工具列表；非模型管理员禁止探测内网/本机地址，换地址自动清除旧密钥，运行时严格按「调用外部 MCP 工具」委托实时裁剪。
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {authorizedSummary && (
            <Badge tone={authorizedSummary.count > 0 ? "green" : "gray"}>
              已放行 {authorizedSummary.count} 工具 · 已裁剪 {authorizedSummary.pruned}
            </Badge>
          )}
          <Button size="xs" variant="outline" icon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => void load()}>
            刷新
          </Button>
          <Button size="xs" icon={<Plus className="h-3.5 w-3.5" />} onClick={() => setShowForm((v) => !v)}>
            {showForm ? "收起表单" : "登记外部 MCP"}
          </Button>
        </div>
      </div>

      {showForm && (
        <form onSubmit={handleCreate} className="space-y-3 rounded-xl border border-black/[0.08] bg-[#fafafa] p-3.5">
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="服务名称">
              <Input className="ui-input-sm" value={name} onChange={(e) => setName(e.target.value)} placeholder="如：CRM 只读查询 MCP" required maxLength={120} />
            </Field>
            <Field label="归属范围">
              <Select className="ui-input-sm" value={ownerScope} onChange={(e) => setOwnerScope(e.target.value as "user_personal" | "org_shared")} disabled={!isOrgAdmin}>
                <option value="user_personal">仅我自己使用（个人）</option>
                {isOrgAdmin && <option value="org_shared">全企业共享（管理员）</option>}
              </Select>
            </Field>
          </div>
          <Field label="MCP 端点地址（非模型管理员禁填内网/本机地址；修改地址会清空旧密钥）">
            <Input className="ui-input-sm" value={endpointUrl} onChange={(e) => setEndpointUrl(e.target.value)} placeholder="https://mcp.example.com/mcp" required maxLength={512} />
          </Field>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="鉴权方式">
              <Select className="ui-input-sm" value={authType} onChange={(e) => setAuthType(e.target.value as "none" | "bearer" | "api_key_header")}>
                <option value="none">无鉴权</option>
                <option value="bearer">Bearer Token（加密存储、永不回显）</option>
                <option value="api_key_header">API Key 请求头（加密存储）</option>
              </Select>
            </Field>
            {authType !== "none" && (
              <Field label="认证密钥（加密落库，不回显）">
                <Input type="password" className="ui-input-sm" value={credential} onChange={(e) => setCredential(e.target.value)} placeholder="输入密钥" />
              </Field>
            )}
          </div>
          <Field label="工具白名单（可选，逗号分隔；留空表示仅按委托作用域放行已发现工具）">
            <Input className="ui-input-sm" value={allowlistText} onChange={(e) => setAllowlistText(e.target.value)} placeholder="如：search_orders, get_customer" />
          </Field>
          <div className="flex justify-end gap-2">
            <Button type="button" size="xs" variant="outline" onClick={() => setShowForm(false)}>取消</Button>
            <Button type="submit" size="xs" loading={creating}>确认登记</Button>
          </div>
        </form>
      )}

      {loading ? (
        <p className="text-xs text-[#8e8e93]">正在读取外部 MCP 服务列表…</p>
      ) : servers.length === 0 ? (
        <p className="rounded-xl bg-[#f7f7f8] px-3 py-3 text-xs text-[#6e6e73]">
          尚未登记外部 MCP 工具服务。点击右上角「登记外部 MCP」即可添加，并受 SSRF 与委托作用域双重保护。
        </p>
      ) : (
        <div className="space-y-2">
          {servers.map((srv) => (
            <div key={srv.id} className="flex flex-wrap items-start justify-between gap-3 rounded-xl border border-black/[0.06] bg-white p-3 text-xs">
              <div className="min-w-0 flex-1 space-y-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-semibold text-[#111112]">{srv.name}</span>
                  <Badge tone={srv.owner_scope === "org_shared" ? "blue" : "gray"}>
                    {srv.owner_scope === "org_shared" ? "企业共享" : "个人"}
                  </Badge>
                  <Badge tone={srv.last_probe_status === "ok" ? "green" : srv.last_probe_status === "error" ? "red" : "gray"}>
                    {srv.last_probe_status === "ok" ? `已探测 · ${srv.discovered_tools.length} 工具` : srv.last_probe_status === "error" ? "探测失败" : "未探测"}
                  </Badge>
                  {srv.has_credential && <Badge tone="gray">密钥 {srv.credential_masked || "已加密"}</Badge>}
                </div>
                <p className="truncate font-mono text-[11px] text-[#6e6e73]">{srv.endpoint_url}</p>
                {srv.last_probe_error && (
                  <p className="flex items-center gap-1 text-[11px] text-red-600">
                    <ShieldAlert className="h-3.5 w-3.5 shrink-0" /> {srv.last_probe_error}
                  </p>
                )}
                {srv.discovered_tools.length > 0 && (
                  <div className="flex flex-wrap gap-1 pt-0.5">
                    {srv.discovered_tools.slice(0, 8).map((tool) => (
                      <span key={tool.name} className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] text-emerald-800">
                        <ShieldCheck className="h-3 w-3" /> {tool.name}
                      </span>
                    ))}
                  </div>
                )}
              </div>
              <div className="flex shrink-0 flex-wrap items-center gap-1.5">
                <Button size="xs" variant="soft" icon={<Zap className="h-3.5 w-3.5" />} loading={probingId === srv.id} onClick={() => void handleProbe(srv)}>
                  探测工具
                </Button>
                <Button size="xs" variant="outline" onClick={() => void handleToggle(srv)}>
                  {srv.is_enabled ? "停用" : "启用"}
                </Button>
                <Button size="xs" variant="danger-outline" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => void handleDelete(srv)}>
                  删除
                </Button>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
