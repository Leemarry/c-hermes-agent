"use client";
import { useEffect, useState } from "react";
import { ArrowDownToLine, ArrowUpRight, Check, Copy, Database, Download, GitBranch, Plug, Search, Sparkles } from "lucide-react";
import { AiMark, Badge, Button, Card, CloseButton, Modal, PageHeader, copyToClipboard } from "@/components/ui";
import { DesktopBridgePanel } from "@/components/DesktopBridgePanel";
import { ExternalMcpPanel } from "@/components/ExternalMcpPanel";
import { api, formatBytes } from "@/lib/api";
import type { Asset, Drawer, SystemCapabilities, User } from "@/lib/types";
export function LocalDocumentsPanel({ token, drawers, selectedDrawerId, eventTick, onSelectDrawer, onOpenGit, onOpenAsset }: {
  token: string; drawers: Drawer[]; selectedDrawerId: string | null; eventTick: number;
  onSelectDrawer: (id: string) => void; onOpenGit: () => void; onOpenAsset: (drawerId: string, assetId: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [session, setSession] = useState(() => ({ token, revision: 0 }));
  const drawer = drawers.find((item) => item.id === selectedDrawerId) ?? drawers[0] ?? null;
  // Reset during render so a credential change cannot commit the previous list or its errors.
  if (session.token !== token) setSession({ token, revision: session.revision + 1 });
  return (
    <div className="space-y-5">
      <PageHeader icon={Database} title="文件柜" description="查看空间里已发布文档，可下载到本机编辑；空间列表见左侧导航。">
        <Button size="sm" variant="outline" icon={<GitBranch className="h-4 w-4" strokeWidth={1.75} />} onClick={onOpenGit}>配置本地同步</Button>
      </PageHeader>
      <Card className="p-5">
        <div className="flex flex-wrap items-center gap-3">
          <h2 className="text-sm font-semibold text-[#111112]">已发布文档</h2>
          {drawers.length > 1 && <select aria-label="文档空间" className="ui-input ui-input-sm w-auto max-w-[220px]" value={drawer?.id ?? ""} onChange={(e) => onSelectDrawer(e.target.value)}>{drawers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select>}
          <label className="relative min-w-48 flex-1">
            <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-[#8e8e93]" strokeWidth={1.75} />
            <input aria-label="搜索文档" className="ui-input-sm w-full pl-8" value={query} disabled={!drawer} onChange={(e) => setQuery(e.target.value)} placeholder="搜索文件名" />
          </label>
        </div>
        {drawer ? <PublishedDocuments key={JSON.stringify([session.revision, drawer.id, query.trim(), eventTick])} token={token} drawer={drawer} query={query.trim()} onOpenAsset={onOpenAsset} /> : <p className="mt-5 text-sm text-[#8e8e93]">当前没有可访问的空间。</p>}
      </Card>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl bg-[#0071e3]/[0.06] px-4 py-3 text-sm text-[#111112]">
        <p><span className="font-semibold">本地同步</span> · 同步工具只处理你配置的目录。此页面只显示云端已发布文件。</p>
        <Button size="sm" variant="outline" onClick={onOpenGit}>打开 Git 同步中心</Button>
      </div>
    </div>
  );
}
export async function loadPublishedDocuments(token: string, drawerId: string, query: string): Promise<Asset[]> {
  const assets = await api.listAssets(token, drawerId, null, query || undefined, "published");
  return assets.filter((asset) => asset.drawer_id === drawerId && asset.publish_status === "published");
}
function PublishedDocuments({ token, drawer, query, onOpenAsset }: { token: string; drawer: Drawer; query: string; onOpenAsset: (drawerId: string, assetId: string) => void; }) {
  const [assets, setAssets] = useState<Asset[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let current = true;
    loadPublishedDocuments(token, drawer.id, query).then((result) => { if (current) setAssets(result); }, () => { if (current) setListError("无法读取文档，请确认仍有此空间的访问权限。"); });
    return () => { current = false; };
  }, [token, drawer.id, query, retry]);
  async function download(asset: Asset) {
    setDownloadError(null); try { await api.downloadAsset(token, asset.id, asset.title); } catch { setDownloadError("下载失败，请检查文件权限或重试。"); }
  }
  if (listError) return <div className="mt-4 flex flex-wrap items-center gap-3"><p role="alert" className="text-sm text-red-700">{listError}</p><Button size="sm" variant="outline" onClick={() => { setListError(null); setRetry((value) => value + 1); }}>重新读取</Button></div>;
  if (!assets) return <p role="status" className="mt-4 text-sm text-[#8e8e93]">正在读取已发布文档…</p>;
  if (!assets.length) return <p className="mt-4 text-sm text-[#8e8e93]">此空间没有匹配的已发布文档。</p>;
  return (<div className="mt-4 space-y-2">
      <p className="text-xs text-[#8e8e93]">{assets.length} 个文件</p>
      {downloadError && <p role="alert" className="rounded-lg bg-red-50 p-2 text-sm text-red-700">{downloadError}</p>}
      <div className="overflow-x-auto"><table aria-label="已发布文档" className="ui-table min-w-[36rem]">
        <thead><tr>{["文件名", "版本与大小", "标签", "创建人", "操作"].map((h) => <th key={h} scope="col">{h}</th>)}</tr></thead>
        <tbody>
          {assets.map((asset) => (
            <tr key={asset.id}>
              <td><button type="button" className="break-all text-left font-medium text-[#0071e3] hover:underline" onClick={() => onOpenAsset(drawer.id, asset.id)}>{asset.title}</button></td>
              <td className="whitespace-nowrap">v{asset.current_version_num} · {formatBytes(asset.size_bytes)}</td>
              <td>{asset.tags_json.length ? asset.tags_json.join(" · ") : "—"}</td><td>{asset.creator_name}</td>
              <td>{asset.can_download ? <Button size="sm" variant="outline" aria-label={`下载 ${asset.title}`} onClick={() => void download(asset)} icon={<ArrowDownToLine className="h-4 w-4" strokeWidth={1.75} />}>下载</Button> : <Badge>无下载权限</Badge>}</td>
            </tr>
          ))}
        </tbody>
      </table></div>
    </div>
  );
}
export function GitSyncPanel({ drawers, selectedDrawerId, onSelectDrawer, onOpenAssistants }: {
  drawers: Drawer[]; selectedDrawerId: string | null; onSelectDrawer: (id: string) => void; onOpenAssistants: () => void;
}) {
  const drawer = drawers.find((item) => item.id === selectedDrawerId) ?? drawers[0] ?? null;
  const [copied, setCopied] = useState(false);
  const [notice, setNotice] = useState("");
  const branch = drawer?.publish_policy === "pre_audit" ? "submissions/my-device" : "main";
  const hubOrigin = typeof window === "undefined" ? "https://公司域名" : window.location.origin;
  const commands = drawer ? ["python -m pip install -r agent-kit/requirements.txt", `python shared-libs/drawer-git-sync/sync.py --root ./drawer-sync init ${hubOrigin} ${drawer.id} --branch ${branch}`, "python shared-libs/drawer-git-sync/sync.py --root ./drawer-sync sync"].join("\n") : "";
  const policyLabel = drawer?.publish_policy === "pre_audit" ? "提交预审 · submissions/my-device" : drawer?.publish_policy === "post_audit" ? "发布后复核 · main" : "直接发布 · main";
  const copyCommands = async () => {
    if (!commands) return;
    setCopied(await copyToClipboard(commands)); window.setTimeout(() => setCopied(false), 1800);
  };
  async function copySetup() {
    if (!drawer) return;
    const ok = await copyToClipboard("drawer-sync:" + JSON.stringify({ url: hubOrigin, drawer: drawer.id, name: drawer.name, branch }));
    setNotice(ok ? "已复制。打开桌面端的「本地同步」，选择「粘贴配置」。" : "复制失败，请允许访问剪贴板后重试。");
  }
  return (
    <div className="space-y-5">
      <PageHeader icon={Download} title="本地同步" description="把一个知识空间与这台电脑上的专用文件夹配对，方便在本地编辑文件。" />
      <Card className="space-y-3 p-5">
        <label className="block text-sm font-semibold text-[#111112]" htmlFor="sync-drawer">选择要同步的空间</label>
        <div className="flex flex-wrap items-center gap-3">
          <select id="sync-drawer" aria-label="同步空间" className="ui-input max-w-md" disabled={!drawer} value={drawer?.id ?? ""} onChange={(e) => { setNotice(""); onSelectDrawer(e.target.value); }}>
            {!drawer && <option>暂无可选空间</option>}
            {drawers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          <Button disabled={!drawer} onClick={() => void copySetup()} icon={<Copy className="h-4 w-4" strokeWidth={1.75} />}>复制同步配置</Button>
        </div>
        {drawer && <p className="text-sm text-[#666668]">空间容量 {formatBytes(drawer.quota.quota_limit_bytes)} · 已用 {formatBytes(drawer.quota.used_bytes)} · {drawer.publish_policy === "pre_audit" ? "提交后需审核" : drawer.publish_policy === "post_audit" ? "发布后复核" : "直接发布"}</p>}
        <p role="status" className="rounded-xl bg-[#0071e3]/[0.06] px-3 py-2 text-sm text-[#0062c4]">{notice || "配置不包含密码或授权密钥。请在桌面端粘贴后核对空间名称。"}</p>
        <div className="space-y-1 border-t border-black/[0.06] pt-3 text-sm leading-6 text-[#666668]">
          <h2 className="font-semibold text-[#111112]">下载 vs 本地同步 & 第一次使用</h2>
          <p>「下载」只保存一份静态文件副本；「本地同步」会把整个空间与这台电脑的专用文件夹持续双向同步，修改会按空间规则提交或审核。</p>
          <p>首次使用请先在授权页为该空间单独开启读取、下载和上传权限并取得同步密钥，再在桌面端粘贴上方配置。吊销授权后，已下载的文件仍会保留在本机。</p>
          <Button className="mt-2" variant="outline" onClick={onOpenAssistants}>前往授权页</Button>
        </div>
      </Card>
      <details><summary className="cursor-pointer text-sm text-[#666668]">高级选项 · Git 命令行</summary>
        <Card className="mt-3 space-y-3 p-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-[#111112]">初始化命令</h2><p className="mt-0.5 text-xs text-[#8e8e93]">先在本机密钥管理器设置 DRAWER_TOKEN，再运行命令。程序从系统环境读取密钥。</p></div>
            <Button size="sm" variant="outline" disabled={!drawer} onClick={() => void copyCommands()} icon={copied ? <Check className="h-4 w-4" strokeWidth={1.75} /> : <Copy className="h-4 w-4" strokeWidth={1.75} />}>{copied ? "已复制" : "复制命令"}</Button>
          </div>
          {drawer ? <>
            <div className="grid gap-3 rounded-xl border border-black/[0.06] p-3 sm:grid-cols-3">
              {([["空间容量", formatBytes(drawer.quota.quota_limit_bytes)], ["当前已用", formatBytes(drawer.quota.used_bytes)], ["发布策略与分支", policyLabel]] as const).map(([label, value]) => (
                <div key={label}><p className="text-xs text-[#8e8e93]">{label}</p><p className="mt-0.5 text-sm font-semibold text-[#111112]">{value}</p></div>
              ))}
            </div>
            <pre className="overflow-x-auto rounded-xl bg-[#111112] p-4 text-xs leading-6 text-[#f5f5f7]">{commands}</pre>
          </> : <p className="text-sm text-[#8e8e93]">当前没有可同步的空间。</p>}
          <p className="text-xs leading-5 text-[#8e8e93]">预审空间使用 submissions/my-device 分支。发生冲突后查看同步输出，再运行 <code>python shared-libs/drawer-git-sync/sync.py --root ./drawer-sync resolve 文件名 local|remote|merge</code>。merge 需要先把人工合并结果保存回原文件。</p>
          <p className="rounded-xl bg-amber-50 px-3 py-2 text-xs leading-5 text-amber-900">同步状态由本机同步工具显示。页面无法读取目录绑定、最后同步时间或运行状态，因此生成命令不代表本机已连接。</p>
        </Card>
      </details>
    </div>
  );
}
const integrations = [
  { key: "hermes", name: "平台助手 + 飞书", tag: "全能助手", description: "在你明确授权后连接飞书私聊或群聊，使用提醒、技能、个人记忆和文档版本能力。", action: "配置助手", icon: AiMark },
  { key: "byo-hermes", name: "自备外部助手", tag: "MCP + SSE", description: "个人服务器主动连接，不开放入站端口，并使用独立的助手状态目录。", action: "查看接入方式", icon: AiMark },
  { key: "workbuddy", name: "WorkBuddy", tag: "MCP", description: "通过 MCP 连接知识任务工具。每个连接密钥限制在指定空间，并在访问时重新核对权限。", action: "查看连接方式", icon: Plug },
  { key: "muse", name: "通用 MCP 客户端", tag: "MCP + SSE", description: "使用通用 MCP 与消息推送接入。自行部署的客户端需在授权页绑定独立密钥。", action: "查看连接方式", icon: Sparkles },
  { key: "doubao", name: "豆包", tag: "手动导出", description: "仅接收你主动导出的 Markdown 或文本文件，不读取会话、浏览器 Cookie 或账号信息。", action: "查看连接方式", icon: Download },
] as const;
export function EcosystemPanel({ token, currentUser, capabilities, onOpenAssistants }: { token?: string; currentUser?: User; capabilities: SystemCapabilities | null; onOpenAssistants: () => void; }) {
  const [copied, setCopied] = useState(false);
  const [guideKey, setGuideKey] = useState<(typeof integrations)[number]["key"] | null>(null);
  const endpoint = typeof window === "undefined" ? "/api/v1/mcp" : window.location.origin + "/api/v1/mcp";
  const stream = typeof window === "undefined" ? "/api/v1/events/stream" : window.location.origin + "/api/v1/events/stream";
  const copyEndpoint = async () => {
    setCopied(await copyToClipboard(endpoint));
    window.setTimeout(() => setCopied(false), 1800);
  };
  const guide = guideKey ? integrations.find((item) => item.key === guideKey)! : null;
  const guideBody = guideKey === "workbuddy" ? `MCP 地址\n${endpoint}\n\n授权范围\nharness:run\nkb:search\n\n环境变量请保存在本机密钥管理器\nDRAWER_HUB_URL=<服务根地址>\nDRAWER_AGENT_TOKEN=<该客户端的独立密钥>\nDRAWER_ID=<授权空间 ID>\n\n本机命令\npython integrations/workbuddy-connector/workbuddy.py`
    : guideKey === "muse" ? `MCP 地址\n${endpoint}\n消息推送地址\n${stream}\n\n为该客户端创建独立密钥，并在授权页勾选需要的空间和能力。`
      : guideKey === "byo-hermes" ? `MCP 地址\n${endpoint}\n\n消息推送地址\n${stream}\n\n个人服务器设置 DRAWER_AGENT_TOKEN、DRAWER_HUB_URL 和 DRAWER_ID。密钥只保存在本机密钥管理器，并在授权页限定到目标空间。外部助手通过 HTTPS 主动出站连接。每个企业和助手使用独立状态目录。`
        : `中转目录只接收你主动导出的 Markdown 或纯文本。\n\n启动监听\npython agent-kit/doubao-sync/inbox.py <专用目录>\n\n上传范围由该密钥的空间白名单和上传权限决定。`;
  return (
    <div className="space-y-5">
      <PageHeader icon={Plug} title="生态连接中心" description="按客户端查看能做什么、适合谁以及如何连接。连接外部工具与授权资料范围是两步操作，未勾选授权的一律无法访问。" />
      <div className="rounded-2xl border border-black/[0.06] bg-[#f7f7f8] px-4 py-3 text-xs leading-6 text-[#666668]">
        <span className="font-semibold text-[#111112]">接入顺序（3 步）：</span>1. 选择下方你要用的客户端 → 2. 在「授权页」为该客户端单独生成密钥，并勾选允许访问的空间与能力 → 3. 在客户端填入接入地址。<span className="font-medium text-[#0062c4]"> 注意：客户端连上不等于自动获得资料或代办权限，随时可在授权页关闭或吊销。</span>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {integrations.map(({ key, name, tag, description, action, icon: Icon }) => (
          <Card key={name} className="flex gap-3 p-4">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[#f3f4f5] text-[#515154]"><Icon className="h-5 w-5" strokeWidth={1.75} /></span>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2"><h2 className="text-sm font-semibold text-[#111112]">{name}</h2><Badge tone="blue">{tag}</Badge></div>
              <p className="mt-1.5 text-xs leading-5 text-[#8e8e93]">{description}</p>
              <Button className="mt-3" size="sm" variant={key === "hermes" ? "primary" : "outline"} icon={key !== "hermes" ? <ArrowUpRight className="h-3.5 w-3.5" strokeWidth={1.75} /> : undefined} onClick={() => key === "hermes" ? onOpenAssistants() : setGuideKey(key)}>{action}</Button>
            </div></Card>
        ))}
      </div>
      {token && currentUser && <DesktopBridgePanel token={token} />}
      {token && currentUser && <ExternalMcpPanel token={token} currentUser={currentUser} />}
      <details className="rounded-2xl border border-black/[0.06] bg-white px-4 py-3">
        <summary className="cursor-pointer text-sm font-semibold text-[#111112]">开发者接入参数 · MCP 服务地址与消息推送地址</summary>
        <div className={capabilities?.channel_runtime_enabled ? "mt-3 border-t border-emerald-200 pt-3" : "mt-3 border-t border-black/[0.06] pt-3"}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div><h2 className="text-sm font-semibold text-[#111112]">MCP 服务地址</h2><p className="mt-0.5 text-xs text-[#8e8e93]">连接前先创建独立密钥，并在授权页逐项勾选能力和空间范围。</p></div>
            <Button size="sm" variant="outline" onClick={() => void copyEndpoint()} icon={copied ? <Check className="h-4 w-4" strokeWidth={1.75} /> : <Copy className="h-4 w-4" strokeWidth={1.75} />}>{copied ? "已复制" : "复制地址"}</Button>
          </div>
          <code className="mt-3 block overflow-x-auto rounded-lg bg-[#f7f7f8] px-3 py-2 text-xs text-[#515154]">{endpoint}</code>
          <p className="mt-3 text-xs text-[#8e8e93]">飞书助手连接状态以「我的助手」中的实际通道状态为准。本页不会把协议配置展示为第三方在线连接。</p>
        </div>
      </details>
      {guide && <Modal label={`${guide.name}连接方式`} onClose={() => setGuideKey(null)} className="max-w-2xl p-5">
        <div className="flex items-start justify-between gap-3">
          <div><h2 className="text-base font-semibold text-[#111112]">{guide.name}连接方式</h2><p className="mt-0.5 text-xs text-[#8e8e93]">只使用独立密钥，每次访问都会重新核对空间权限。</p></div>
          <CloseButton onClick={() => setGuideKey(null)} />
        </div>
        <pre className="mt-4 whitespace-pre-wrap rounded-xl bg-[#111112] p-4 text-xs leading-6 text-[#f5f5f7]">{guideBody}</pre>
        <div className="mt-4 flex justify-end gap-2"><Button variant="outline" size="sm" onClick={() => void copyToClipboard(guideBody)}>复制说明</Button><Button size="sm" onClick={() => setGuideKey(null)}>完成</Button></div>
      </Modal>}
    </div>
  );
}
