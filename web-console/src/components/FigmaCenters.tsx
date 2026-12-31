"use client";

import { useEffect, useState, type ReactNode } from "react";
import { ArrowDownToLine, ArrowUpRight, Bot, Check, Copy, Database, Download, GitBranch, Plug, Search, ShieldCheck, Sparkles } from "lucide-react";
import { Badge, Button, Card, CloseButton, Modal, PageHeader } from "@/components/ui";
import { copyToClipboard } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import type { Asset, Drawer, SystemCapabilities } from "@/lib/types";

function CenterCard({ icon: Icon, title, description, children }: {
  icon: typeof GitBranch;
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <Card className="p-5">
      <div className="flex items-start gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-blue-50 text-blue-700">
          <Icon className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
          <p className="mt-1 text-xs leading-5 text-slate-500">{description}</p>
          <div className="mt-4">{children}</div>
        </div>
      </div>
    </Card>
  );
}

export function LocalDocumentsPanel({ token, drawers, selectedDrawerId, eventTick, onSelectDrawer, onOpenGit, onOpenAsset }: {
  token: string;
  drawers: Drawer[];
  selectedDrawerId: string | null;
  eventTick: number;
  onSelectDrawer: (id: string) => void;
  onOpenGit: () => void;
  onOpenAsset: (drawerId: string, assetId: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [session, setSession] = useState(() => ({ token, revision: 0 }));
  const drawer = drawers.find((item) => item.id === selectedDrawerId) ?? drawers[0] ?? null;

  // Reset during render so a credential change cannot commit the previous list or its errors.
  if (session.token !== token) setSession({ token, revision: session.revision + 1 });

  return (
    <div className="space-y-5">
      <PageHeader icon={Database} title="文件柜"
        description="查看抽屉里已发布文档，可下载到本机编辑；抽屉列表见左侧导航。">
        <Button size="sm" variant="outline" onClick={onOpenGit}><GitBranch className="h-4 w-4" />配置本地同步</Button>
      </PageHeader>
      <Card className="p-5">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="text-sm font-semibold text-slate-900">已发布文档</h2>
            {drawers.length > 1 && <select aria-label="文档抽屉" className="ui-input-sm" value={drawer?.id ?? ""}
              onChange={(event) => onSelectDrawer(event.target.value)}>
              {drawers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>}
            <label className="relative min-w-48 flex-1">
              <Search aria-hidden="true" className="pointer-events-none absolute left-2.5 top-2.5 h-4 w-4 text-slate-400" />
              <input aria-label="搜索文档" className="ui-input-sm w-full pl-8" value={query} disabled={!drawer}
                onChange={(event) => setQuery(event.target.value)} placeholder="搜索文件名" />
            </label>
          </div>
        {drawer ? (
          <PublishedDocuments key={JSON.stringify([session.revision, drawer.id, query.trim(), eventTick])}
            token={token} drawer={drawer} query={query.trim()} onOpenAsset={onOpenAsset} />
        ) : <p className="mt-5 text-sm text-slate-500">当前没有可访问的抽屉。</p>}
      </Card>
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-100 bg-indigo-50 p-3 text-sm text-indigo-900">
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

function PublishedDocuments({ token, drawer, query, onOpenAsset }: {
  token: string;
  drawer: Drawer;
  query: string;
  onOpenAsset: (drawerId: string, assetId: string) => void;
}) {
  const [assets, setAssets] = useState<Asset[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let current = true;
    loadPublishedDocuments(token, drawer.id, query)
      .then((result) => { if (current) setAssets(result); })
      .catch(() => { if (current) setListError("无法读取文档，请确认仍有此抽屉的访问权限。"); });
    return () => { current = false; };
  }, [token, drawer.id, query, retry]);

  async function download(asset: Asset) {
    setDownloadError(null);
    try {
      await api.downloadAsset(token, asset.id, asset.title);
    } catch {
      setDownloadError("下载失败，请检查文件权限或重试。");
    }
  }

  if (listError) return <div className="mt-4 flex flex-wrap items-center gap-3">
    <p role="alert" className="text-sm text-red-700">{listError}</p>
    <Button size="sm" variant="outline" onClick={() => { setListError(null); setRetry((value) => value + 1); }}>重新读取</Button>
  </div>;
  if (!assets) return <p role="status" className="mt-4 text-sm text-slate-500">正在读取已发布文档…</p>;
  if (!assets.length) return <p className="mt-4 text-sm text-slate-500">此抽屉没有匹配的已发布文档。</p>;

  return (
    <div className="mt-4">
      <p className="mb-2 text-xs text-slate-500">{assets.length} 个文件</p>
      {downloadError && <p role="alert" className="mb-2 rounded-lg bg-red-50 p-2 text-sm text-red-700">{downloadError}</p>}
      <div className="overflow-x-auto">
        <table aria-label="已发布文档" className="w-full min-w-[36rem] text-left text-sm">
          <thead className="bg-slate-100 text-xs text-slate-700"><tr>
            <th scope="col" className="px-3 py-2">文件名</th>
            <th scope="col" className="px-3 py-2">版本与大小</th>
            <th scope="col" className="px-3 py-2">标签</th>
            <th scope="col" className="px-3 py-2">创建人</th>
            <th scope="col" className="px-3 py-2">操作</th>
          </tr></thead>
          <tbody className="divide-y divide-slate-100">
            {assets.map((asset) => <tr key={asset.id}>
              <td className="px-3 py-2"><button type="button" className="break-all text-left font-medium text-blue-700 hover:underline" onClick={() => onOpenAsset(drawer.id, asset.id)}>{asset.title}</button></td>
              <td className="whitespace-nowrap px-3 py-2">v{asset.current_version_num} · {formatBytes(asset.size_bytes)}</td>
              <td className="px-3 py-2">{asset.tags_json.length ? asset.tags_json.join(" · ") : "—"}</td>
              <td className="px-3 py-2">{asset.creator_name}</td>
              <td className="px-3 py-2">{asset.can_download
                ? <Button size="sm" variant="outline" aria-label={`下载 ${asset.title}`} onClick={() => void download(asset)}><ArrowDownToLine className="h-4 w-4" />下载</Button>
                : <Badge>无下载权限</Badge>}</td>
            </tr>)}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function GitSyncPanel({ drawers, selectedDrawerId, onSelectDrawer, onOpenAssistants }: {
  drawers: Drawer[];
  selectedDrawerId: string | null;
  onSelectDrawer: (id: string) => void;
  onOpenAssistants: () => void;
}) {
  const drawer = drawers.find((item) => item.id === selectedDrawerId) ?? drawers[0] ?? null;
  const [copied, setCopied] = useState(false);
  const branch = drawer?.publish_policy === "pre_audit" ? "submissions/my-device" : "main";
  const hubOrigin = typeof window === "undefined" ? "https://公司域名" : window.location.origin;
  const commands = drawer ? [
    "python -m pip install -r agent-kit/requirements.txt",
    "python packages/drawer-git-sync/sync.py --root ./drawer-sync init " +
      hubOrigin + " " + drawer.id + " --branch " + branch,
    "python packages/drawer-git-sync/sync.py --root ./drawer-sync sync",
  ].join("\n") : "";
  const copyCommands = async () => {
    if (!commands) return;
    setCopied(await copyToClipboard(commands));
    window.setTimeout(() => setCopied(false), 1800);
  };

  const [notice, setNotice] = useState("");
  async function copySetup() {
    if (!drawer) return;
    const setup = { url: hubOrigin, drawer: drawer.id, name: drawer.name, branch };
    const ok = await copyToClipboard("drawer-sync:" + JSON.stringify(setup));
    setNotice(ok ? "已复制。打开桌面端的「本地同步」，选择「粘贴配置」。" : "复制失败，请允许访问剪贴板后重试。");
  }
  return (
    <div className="space-y-5">
      <PageHeader icon={Download} title="本地同步" description="把一个知识抽屉与这台电脑上的专用文件夹配对，方便在本地编辑文件。" />
      <Card className="space-y-5 p-6">
        <label className="block text-sm font-semibold" htmlFor="sync-drawer">选择要同步的抽屉</label>
        <div className="flex flex-wrap items-center gap-3">
          <select id="sync-drawer" aria-label="同步抽屉" className="ui-input max-w-md" disabled={!drawer}
            value={drawer?.id ?? ""} onChange={(event) => {setNotice(""); onSelectDrawer(event.target.value);}}>
            {!drawer && <option>暂无可选抽屉</option>}
            {drawers.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
          <Button disabled={!drawer} onClick={() => void copySetup()}><Copy size={16}/>复制同步配置</Button>
        </div>
        {drawer && <p className="text-sm text-slate-600">抽屉容量 {formatBytes(drawer.quota.quota_limit_bytes)} · 已用 {formatBytes(drawer.quota.used_bytes)} · {drawer.publish_policy === "pre_audit" ? "提交后需审核" : drawer.publish_policy === "post_audit" ? "发布后复核" : "直接发布"}</p>}
        <p role="status" className="rounded-lg bg-blue-50 p-3 text-sm text-blue-800">{notice || "配置不包含密码或授权凭证。请在桌面端粘贴后核对抽屉名称。"}</p>
        <div className="border-t border-slate-100 pt-5 text-sm leading-7 text-slate-600">
          <h2 className="font-semibold text-slate-900">下载 vs 本地同步 & 第一次使用</h2>
          <p>「下载」只保存一份静态文件副本；「本地同步」会把整个抽屉与这台电脑的专用文件夹持续双向同步，修改会按抽屉规则提交或审核。</p>
          <p>首次使用请先在授权台为该抽屉单独开启读取、下载和上传权限并取得同步凭证，再在桌面端粘贴上方配置。撤销授权后，已下载的文件仍会保留在本机。</p>
          <Button className="mt-3" variant="outline" onClick={onOpenAssistants}>前往授权台</Button>
        </div>
      </Card>
      <details><summary className="cursor-pointer text-sm text-slate-600">高级选项 · Git 命令行</summary>
      <Card className="p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">初始化命令</h2>
            <p className="mt-1 text-xs text-slate-500">先在本机密钥管理器设置 DRAWER_TOKEN，再运行命令。程序从进程环境读取凭证。</p>
          </div>
          <div className="flex items-center gap-2">
            <Button size="sm" variant="outline" disabled={!drawer} onClick={() => void copyCommands()}>
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}{copied ? "已复制" : "复制命令"}
            </Button>
          </div>
        </div>
        {!drawer ? <p className="mt-4 text-sm text-slate-500">当前没有可同步的抽屉。</p> : (
          <>
            <div className="mt-4 grid gap-2 sm:grid-cols-3">
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-xs text-slate-500">抽屉容量</p><p className="mt-1 text-sm font-semibold text-slate-900">{formatBytes(drawer.quota.quota_limit_bytes)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-xs text-slate-500">当前已用</p><p className="mt-1 text-sm font-semibold text-slate-900">{formatBytes(drawer.quota.used_bytes)}</p></div>
              <div className="rounded-lg bg-slate-50 p-3"><p className="text-xs text-slate-500">发布策略与分支</p><p className="mt-1 text-sm font-semibold text-slate-900">{drawer.publish_policy === "pre_audit" ? "提交预审 · submissions/my-device" : drawer.publish_policy === "post_audit" ? "发布后复核 · main" : "直接发布 · main"}</p></div>
            </div>
            <pre className="mt-4 overflow-x-auto rounded-xl bg-slate-950 p-4 text-xs leading-6 text-slate-100">{commands}</pre>
          </>
        )}
        <p className="mt-3 text-xs leading-5 text-slate-500">预审抽屉使用 submissions/my-device 分支。发生冲突后查看同步输出，再运行 <code>python packages/drawer-git-sync/sync.py --root ./drawer-sync resolve 文件名 local|remote|merge</code>。merge 需要先把人工合并结果保存回原文件。</p>
        <p className="mt-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs leading-5 text-amber-900">同步状态由本机 Git CLI 显示。当前 Web 接口不采集目录绑定、最后同步时间或运行心跳，因此命令生成不代表本机已连接。</p>
      </Card></details>
    </div>
  );
}

const integrations = [
  { key: "hermes", name: "Hermes + 飞书", tag: "全能助手", description: "在 Web 显式授权后连接飞书私聊或群聊，使用提醒、技能、个人记忆和文档版本能力。", action: "配置助手", icon: Bot },
  { key: "byo-hermes", name: "自备 Hermes Agent", tag: "MCP + SSE", description: "个人服务器主动连接中枢，不开放入站端口，并使用独立的助手状态目录。", action: "查看接入方式", icon: Bot },
  { key: "workbuddy", name: "WorkBuddy", tag: "MCP", description: "通过 MCP 连接知识任务工具。每个凭证限制在指定抽屉并由服务端重新检查权限。", action: "查看连接方式", icon: Plug },
  { key: "muse", name: "Muse", tag: "MCP + SSE", description: "使用通用 MCP 与事件流接入。自行部署的客户端需在 Web 授权台绑定独立凭证。", action: "查看连接方式", icon: Sparkles },
  { key: "doubao", name: "豆包", tag: "手动导出", description: "仅接收你主动导出的 Markdown 或文本文件，不读取会话、浏览器 Cookie 或账号凭证。", action: "查看连接方式", icon: Download },
] as const;

export function EcosystemPanel({ capabilities, onOpenAssistants }: {
  capabilities: SystemCapabilities | null;
  onOpenAssistants: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const [guideKey, setGuideKey] = useState<(typeof integrations)[number]["key"] | null>(null);
  const endpoint = typeof window === "undefined" ? "/api/v1/mcp" : window.location.origin + "/api/v1/mcp";
  const copyEndpoint = async () => {
    setCopied(await copyToClipboard(endpoint));
    window.setTimeout(() => setCopied(false), 1800);
  };

  return (
    <div className="space-y-5">
      <PageHeader icon={Plug} title="生态连接中心"
        description="按客户端查看能做什么、适合谁以及如何连接。连接外部工具与授权资料范围是两步操作，未勾选授权的一律拦截。" />
      <Card className="border-blue-100 bg-blue-50/50 p-4 text-xs leading-6 text-slate-700">
        <span className="font-semibold text-slate-900">接入顺序（3 步）：</span>
        1. 选择下方你要用的客户端 → 2. 在「授权台」为该客户端单独生成凭证，并勾选允许访问的抽屉与能力 → 3. 在客户端填入接入地址。
        <span className="font-medium text-blue-800"> 注意：客户端连上不等于自动获得资料或代办权限，随时可在授权台关闭或吊销。</span>
      </Card>
      <div className="grid gap-3 sm:grid-cols-2">
        {integrations.map(({ key, name, tag, description, action, icon: Icon }) => (
          <Card key={name} className="p-5">
            <div className="flex items-start gap-3">
              <span className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-slate-50 text-slate-700">
                <Icon className="h-5 w-5" />
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-sm font-semibold text-slate-900">{name}</h2><Badge tone="blue">{tag}</Badge>
                </div>
                <p className="mt-2 text-xs leading-5 text-slate-500">{description}</p>
                <Button className="mt-4" size="sm" variant={key === "hermes" ? "primary" : "outline"}
                  onClick={() => key === "hermes" ? onOpenAssistants() : setGuideKey(key)}>
                  {action}{key !== "hermes" && <ArrowUpRight className="h-3.5 w-3.5" />}
                </Button>
              </div>
            </div>
          </Card>
        ))}
      </div>
      <details className="rounded-2xl border border-slate-200 bg-white p-4">
        <summary className="cursor-pointer text-sm font-semibold text-slate-800">
          专业人员接入参数 · MCP 服务地址与实时事件流
        </summary>
        <div className={capabilities?.channel_runtime_enabled ? "mt-3 border-t border-emerald-200 pt-3" : "mt-3 border-t border-slate-100 pt-3"}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-sm font-semibold text-slate-900">MCP 服务地址</h2>
              <p className="mt-1 text-xs text-slate-500">连接前先创建独立凭证，并在授权台逐项勾选能力和抽屉范围。</p>
            </div>
            <Button size="sm" variant="outline" onClick={() => void copyEndpoint()}>
              {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}{copied ? "已复制" : "复制地址"}
            </Button>
          </div>
          <code className="mt-3 block overflow-x-auto rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">{endpoint}</code>
          <p className="mt-3 text-xs text-slate-500">飞书助手连接状态以「我的助手」中的实际通道状态为准。本页不会把协议配置展示为第三方在线连接。</p>
        </div>
      </details>
      {guideKey && (() => {
        const guide = integrations.find((item) => item.key === guideKey)!;
        const stream = typeof window === "undefined" ? "/api/v1/events/stream" : window.location.origin + "/api/v1/events/stream";
        const body = guideKey === "workbuddy"
          ? `MCP 地址\n${endpoint}\n\n授权范围\nharness:run\nkb:search\n\n环境变量请保存在本机密钥管理器\nDRAWER_HUB_URL=<中枢根地址>\nDRAWER_AGENT_TOKEN=<该客户端的独立凭证>\nDRAWER_ID=<授权抽屉 UUID>\n\n本机命令\npython plugins/workbuddy-connector/workbuddy.py`
          : guideKey === "muse"
            ? `MCP 地址\n${endpoint}\n事件流\n${stream}\n\n为该客户端创建独立凭证，并在授权台勾选需要的抽屉和能力。`
            : guideKey === "byo-hermes"
              ? `MCP 地址\n${endpoint}\n\n事件流\n${stream}\n\n个人服务器设置 DRAWER_AGENT_TOKEN、DRAWER_HUB_URL 和 DRAWER_ID。凭证只保存在本机密钥管理器，并在 Web 授权台限定到目标抽屉。Hermes 通过 HTTPS 主动出站连接。每个租户和助手使用独立状态目录。`
              : `中转目录只接收你主动导出的 Markdown 或纯文本。\n\n启动监听\npython agent-kit/doubao-sync/inbox.py <专用目录>\n\n上传范围由该凭证的抽屉白名单和上传权限决定。`;
        return <Modal label={`${guide.name}连接方式`} onClose={() => setGuideKey(null)} className="max-w-2xl p-5">
          <div className="flex items-start justify-between gap-3"><div><h2 className="text-base font-semibold text-slate-900">{guide.name}连接方式</h2><p className="mt-1 text-xs text-slate-500">只使用独立凭证，服务端会再次校验抽屉 ACL。</p></div><CloseButton onClick={() => setGuideKey(null)} /></div>
          <pre className="mt-4 whitespace-pre-wrap rounded-xl bg-slate-950 p-4 text-xs leading-6 text-slate-100">{body}</pre>
          <div className="mt-4 flex justify-end gap-2"><Button variant="outline" size="sm" onClick={() => void copyToClipboard(body)}>复制说明</Button><Button size="sm" onClick={() => setGuideKey(null)}>完成</Button></div>
        </Modal>;
      })()}
    </div>
  );
}
