"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Copy, KeyRound, QrCode, RefreshCw } from "lucide-react";
import { AiMark, Badge, Button, CloseButton, Field, Input, Modal, copyToClipboard } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentHubItem, FeishuChat, FeishuCommand, FeishuResult } from "@/lib/types";
export type AgentFeishuMode = "menu" | "scan" | "manual" | "chats";
interface Props {
  token: string; agent: AgentHubItem; platform?: "feishu" | "weixin"; initialMode?: AgentFeishuMode; onClose: () => void;
  onChanged?: () => void | Promise<void>; onConfigureGroup?: (chat: FeishuChat, mountId: string) => void; onOpenChannelsAdmin?: () => void;
}
export function AgentFeishuModal({ token, agent, platform = "feishu", initialMode = "menu", onClose, onChanged, onConfigureGroup, onOpenChannelsAdmin }: Props) {
  const isWeixin = platform === "weixin";
  const channelTitle = isWeixin ? "个人微信" : "飞书机器人";
  const [result, setResult] = useState<FeishuResult | null>(null);
  const [busy, setBusy] = useState<FeishuCommand["action"] | null>(null);
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [manual, setManual] = useState(false);
  const [unlink, setUnlink] = useState(false);
  const [filter, setFilter] = useState("");
  const [pairCode, setPairCode] = useState<{ code: string; command: string; expires_in: number } | null>(null);
  const [pairBusy, setPairBusy] = useState(false);
  const [pairError, setPairError] = useState("");
  const [pairCopied, setPairCopied] = useState(false);
  const generation = useRef(0);
  const autoHandled = useRef(false);
  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  const notifyChanged = useCallback(() => { void Promise.resolve(onChangedRef.current?.()).catch(() => {}); }, []);
  const run = useCallback(
    async (command: FeishuCommand) => {
      const current = ++generation.current;
      setBusy(command.action);
      setError("");
      setUnavailable(false);
      try {
        const data = await api.bindAgentChannel(token, agent.mount_id, platform, command);
        if (current !== generation.current) return;
        setResult((prev) => (data.state === "waiting" && data.session_id === prev?.session_id ? { ...data, qr_png: data.qr_png ?? prev.qr_png } : data));
        setManual(false);
        setUnlink(false);
        if (!isWeixin && data.state === "linked" && command.action !== "chats") {
          setBusy("chats");
          const groups = await api.bindAgentChannel(token, agent.mount_id, "feishu", { action: "chats" });
          if (current === generation.current) setResult(groups);
        }
        if (!["status", "poll", "chats"].includes(command.action)) notifyChanged();
      } catch (err) {
        if (current !== generation.current) return;
        const apiError = err as Error & { status?: number };
        if (apiError.status === 503) {
          setUnavailable(true);
          setResult(null);
          return;
        }
        if (command.action === "confirm" || command.action === "cancel" || (command.action === "poll" && /失效|过期|已变化/.test(apiError.message || ""))) setResult(null);
        setError(apiError.message || "操作失败，请重试");
      } finally {
        if (current === generation.current) setBusy(null);
      }
    },
    [token, agent.mount_id, platform, isWeixin, notifyChanged],
  );
  useEffect(() => { void run({ action: "status" }); return () => { generation.current++; }; }, [run]);
  useEffect(() => {
    if (!result || busy || initialMode === "menu" || autoHandled.current) return;
    autoHandled.current = true;
    if (initialMode === "scan" && result.state === "idle") void run({ action: "scan" });
    else if (initialMode === "manual" && result.state === "idle") setManual(true);
    else if (initialMode === "chats" && result.state === "linked") void run({ action: "chats" });
  }, [result, busy, initialMode, run]);
  useEffect(() => {
    if (result?.state !== "waiting" || !result.session_id || busy) return;
    const sessionId = result.session_id;
    const handle = window.setTimeout(() => void run({ action: "poll", session_id: sessionId }), Math.max(2, result.interval ?? 5) * 1000);
    return () => window.clearTimeout(handle);
  }, [result, busy, run]);
  const close = () => {
    if (busy === "confirm" || busy === "unlink") return;
    generation.current++;
    if (result?.session_id) void api.bindAgentChannel(token, agent.mount_id, platform, { action: "cancel", session_id: result.session_id }).catch(() => {});
    onClose();
  };
  const visibleChats = (result?.chats || []).filter((chat) => `${chat.name} ${chat.chat_id}`.toLowerCase().includes(filter.trim().toLowerCase()));
  const generatePairCode = async () => {
    setPairBusy(true);
    setPairError("");
    setPairCopied(false);
    try { setPairCode(await api.createFeishuPairCode(token, agent.mount_id)); }
    catch (err) { setPairError((err as Error).message || "生成配对码失败，请重试"); }
    finally { setPairBusy(false); }
  };
  const copyPairCmd = async () => {
    if (pairCode && (await copyToClipboard(pairCode.command))) {
      setPairCopied(true);
      window.setTimeout(() => setPairCopied(false), 1800);
    }
  };
  return (
    <Modal label={channelTitle} className="max-h-[90vh] max-w-lg space-y-4 overflow-auto p-6" onClose={close}>
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-2 text-lg font-bold tracking-tight text-[#111112]">
            <AiMark className="h-5 w-5 text-[#0071e3]" /> {channelTitle}
          </h3>
          <p className="mt-1 text-xs text-[#666668]">{agent.name} · 只作用于当前助手，不影响其他助手</p>
        </div>
        <CloseButton onClick={close} disabled={busy === "confirm" || busy === "unlink"} />
      </div>
      {unavailable ? (
        <div role="status" className="space-y-2">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#111112]">
            <AiMark className="h-4 w-4" /> {channelTitle}通道待管理员开通
          </div>
          <p className="text-xs text-[#666668]">管理员启动统一的 hermes-agent 服务后，这里会自动开放扫码绑定。</p>
          {onOpenChannelsAdmin && (
            <Button size="xs" variant="primary-soft" onClick={() => { onOpenChannelsAdmin(); close(); }}>
              前往通道配置查看说明 <ArrowRight className="h-3 w-3" strokeWidth={1.75} />
            </Button>
          )}
        </div>
      ) : error ? (
        <p role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>
      ) : null}
      {!unavailable && !result && (busy
        ? <p role="status" className="text-xs text-[#666668]">正在读取连接状态…</p>
        : <Button onClick={() => void run({ action: "status" })}>重新检查</Button>)}
      {!unavailable && result?.state === "idle" && (
        <>
          <p className="text-sm leading-relaxed text-[#3a3a3c]">
            {isWeixin ? "使用个人微信扫下方二维码（官方 weixin 插件 · 腾讯 iLink Bot API），确认后自动绑定当前账号私聊。" : "关联飞书应用机器人后，可选择它已加入的群。扫码新建或关联已有机器人都会通过当前助手的独立通道完成绑定。"}
          </p>
          {isWeixin ? (
            <Button icon={<QrCode className="h-4 w-4" strokeWidth={1.75} />} loading={busy === "scan"} disabled={!!busy} onClick={() => void run({ action: "scan" })}> 扫码登录个人微信 </Button>
          ) : !manual ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <Button icon={<QrCode className="h-4 w-4" strokeWidth={1.75} />} loading={busy === "scan"} disabled={!!busy} onClick={() => void run({ action: "scan" })}> 扫码新建 </Button>
              <Button variant="outline" disabled={!!busy} onClick={() => { setManual(true); setError(""); }}> 关联已有机器人 </Button>
            </div>
          ) : (
            <form
              className="space-y-3"
              autoComplete="off"
              onSubmit={(e) => {
                e.preventDefault();
                const fields = new FormData(e.currentTarget);
                const secret = e.currentTarget.elements.namedItem("app_secret") as HTMLInputElement;
                secret.value = "";
                void run({ action: "verify", app_id: String(fields.get("app_id")).trim(), app_secret: String(fields.get("app_secret")).trim() });
              }}
            >
              <p className="text-xs text-[#666668]">在飞书开放平台的「凭证与基础信息」中查看。请确认应用已启用机器人能力，并停用同一应用的其他长连接。</p>
              <Field label="App ID">
                <Input name="app_id" required maxLength={100} placeholder="cli_…" disabled={!!busy} autoComplete="off" />
              </Field>
              <Field label="App Secret">
                <Input name="app_secret" type="password" autoComplete="new-password" required maxLength={256} disabled={!!busy} />
              </Field>
              <div className="flex gap-2">
                <Button type="submit" loading={!!busy}>验证机器人</Button>
                <Button variant="outline" disabled={!!busy} onClick={() => { setManual(false); setError(""); }}>返回</Button>
              </div>
            </form>
          )}
        </>
      )}
      {!unavailable && result?.state === "waiting" && (
        <div className="space-y-2 text-center">
          <p className="text-sm text-[#3a3a3c]">{isWeixin ? "用手机微信扫描二维码并在微信内确认" : "用飞书手机端扫码，按提示创建机器人"}</p>
          {result.qr_png && (
            <img className="mx-auto rounded-2xl" width={240} height={240} alt={isWeixin ? "个人微信登录二维码" : "飞书新建机器人二维码"} src={"data:image/png;base64," + result.qr_png} />
          )}
          <p className="text-xs text-[#666668]">{isWeixin ? "等待微信确认" : "等待飞书确认"}，二维码约 {result.expires_in} 秒后过期</p>
        </div>
      )}
      {!unavailable && (result?.state === "ready" || result?.state === "linked") && (
        <div className="flex items-center justify-between gap-2 rounded-2xl border border-black/[0.06] px-4 py-3">
          <div className="min-w-0">
            <strong className="block truncate text-sm text-[#111112]">{result.bot_name}</strong>
            <p className="mt-0.5 truncate text-xs text-[#8e8e93]">{result.app_id}</p>
          </div>
          <Badge tone={result.online ? "green" : "amber"}> {result.state === "ready" ? "身份已验证" : result.online ? "长连接在线" : "已关联，长连接未就绪"} </Badge>
        </div>
      )}
      {!unavailable && result?.state === "ready" && (
        <p className="text-sm text-[#3a3a3c]">确认后将把凭据加密保存到后端并启动长连接；前端不会回显 App Secret。</p>
      )}
      {!unavailable && result?.session_id && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={!!busy && busy !== "poll"} onClick={() => void run({ action: "cancel", session_id: result.session_id! })}>取消</Button>
          {result.state === "ready" && (
            <Button loading={busy === "confirm"} disabled={!!busy} onClick={() => void run({ action: "confirm", session_id: result.session_id! })}>确认关联</Button>
          )}
        </div>
      )}
      {!unavailable && result?.state === "linked" && (unlink ? (
        <>
          <p className="text-sm leading-relaxed text-[#3a3a3c]"> {isWeixin ? "解除关联会断开长连接并清除当前助手保存的个人微信凭据。" : "解除关联会断开长连接并清除当前助手保存的飞书凭据。飞书应用和群授权配置会保留。"} </p>
          <div className="flex gap-2">
            <Button variant="danger" loading={!!busy} onClick={() => void run({ action: "unlink" })}>确认解除关联</Button>
            <Button variant="outline" disabled={!!busy} onClick={() => setUnlink(false)}>取消</Button>
          </div>
        </>
      ) : isWeixin ? (
        <div className="space-y-3">
          <p className="text-sm leading-relaxed text-[#3a3a3c]">已成功绑定个人微信！现在可以直接在微信里给这个助手发消息，它会按你当前的抽屉权限检索并回复。</p>
          <Button variant="danger-outline" size="xs" disabled={!!busy} onClick={() => setUnlink(true)}>解除关联</Button>
        </div>
      ) : (
        <>
          <div className="space-y-2 border-t border-black/[0.06] pt-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h4 className="flex items-center gap-1.5 text-sm font-semibold text-[#111112]">
                  <KeyRound className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 飞书私聊认领（6 位配对码）
                </h4>
                <p className="mt-0.5 text-xs text-[#666668]">不用配 OAuth、不用新建 Token：生成配对码后发给机器人一次，就能直接用大模型私聊。</p>
              </div>
              <Button size="xs" loading={pairBusy} onClick={() => void generatePairCode()}>{pairCode ? "重新生成" : "生成 6 位配对码"}</Button>
            </div>
            {pairError && <p role="alert" className="text-xs text-red-600">{pairError}</p>}
            {pairCode && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-black/[0.03] px-3.5 py-2.5">
                <div>
                  <div className="font-mono text-base font-bold tracking-wider text-[#111112]">{pairCode.command}</div>
                  <div className="text-[11px] text-[#8e8e93]">请在 5 分钟内在飞书私聊发给「{result.bot_name || agent.name}」，仅生效一次。</div>
                </div>
                <Button size="xs" variant="outline" icon={pairCopied ? <Check className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void copyPairCmd()}>
                  {pairCopied ? "已复制" : "复制口令"}
                </Button>
              </div>
            )}
          </div>
          <div className="flex items-center justify-between gap-2">
            <h4 className="text-sm font-semibold text-[#111112]">机器人已加入的群</h4>            <Button variant="outline" size="xs" loading={!!busy} icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void run({ action: "chats" })}> 刷新群列表 </Button>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[#666668]">
            <span>其他员工私聊或群聊回复需先在「管理后台 → 通道配置」配置授权与抽屉白名单；群聊绝不会读取任何人的个人私有抽屉。</span>
            {onOpenChannelsAdmin && (
              <Button size="xs" variant="outline" onClick={() => { onOpenChannelsAdmin(); close(); }}>
                前往通道配置 <ArrowRight className="h-3 w-3" strokeWidth={1.75} />
              </Button>
            )}
          </div>
          {result.chats.length > 0 && (
            <Input aria-label="搜索飞书群" placeholder="搜索群名或群 ID" value={filter} onChange={(e) => setFilter(e.target.value)} />
          )}
          <div className="max-h-56 space-y-1 overflow-auto">
            {!busy && !error && !result.chats.length && <p className="text-sm text-[#666668]">机器人还没有加入可选的群。</p>}
            {visibleChats.map((chat) => (
              <div className="ui-row flex items-center justify-between gap-2 px-2 py-2.5" key={chat.chat_id}>
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium text-[#111112]">{chat.name}</p>
                  <p className="break-all text-xs text-[#8e8e93]">{chat.chat_id}</p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Badge tone="green">机器人已加入</Badge>
                  {onConfigureGroup && (
                    <Button variant="outline" size="xs" onClick={() => { onConfigureGroup(chat, agent.mount_id); close(); }}> 去配置群白名单 </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
          <Button variant="danger-outline" size="xs" disabled={!!busy} onClick={() => setUnlink(true)}>解除关联</Button>
        </>
      ))}
    </Modal>
  );
}
