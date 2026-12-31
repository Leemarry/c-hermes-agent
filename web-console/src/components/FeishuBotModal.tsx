"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { QrCode, RefreshCw } from "lucide-react";
import { AiMark, Badge, Button, CloseButton, Field, Input, Modal } from "@/components/ui";
import { api } from "@/lib/api";
import type { ChannelBinding, FeishuChat, FeishuCommand, FeishuResult, StewardMount } from "@/lib/types";
interface Props { token: string; mount: StewardMount; bindings: ChannelBinding[]; onClose: () => void; onSelect: (chat: FeishuChat) => void; }
const ICON = "h-4 w-4";
export function FeishuBotModal({ token, mount, bindings, onClose, onSelect }: Props) {
  const [result, setResult] = useState<FeishuResult | null>(null);
  const [busy, setBusy] = useState<FeishuCommand["action"] | null>(null);
  const [error, setError] = useState("");
  const [manual, setManual] = useState(false);
  const [unlink, setUnlink] = useState(false);
  const [filter, setFilter] = useState("");
  const generation = useRef(0);
  const run = useCallback(async (command: FeishuCommand) => {
    const current = ++generation.current;
    setBusy(command.action);
    setError("");
    try {
      const data = await api.manageFeishu(token, mount.id, command);
      if (current !== generation.current) return;
      setResult((prev) => (data.state === "waiting" && data.session_id === prev?.session_id ? { ...data, qr_png: data.qr_png ?? prev.qr_png } : data));
      setManual(false);
      setUnlink(false);
      if (data.state === "linked" && command.action !== "chats") {
        setBusy("chats");
        const groups = await api.manageFeishu(token, mount.id, { action: "chats" });
        if (current === generation.current) setResult(groups);
      }
    } catch (err) {
      if (current !== generation.current) return;
      if (command.action === "poll" || command.action === "confirm" || command.action === "cancel") setResult(null);
      setError((err as Error).message || "操作失败，请重试");
    } finally {
      if (current === generation.current) setBusy(null);
    }
  }, [token, mount.id]);
  useEffect(() => { void run({ action: "status" }); return () => { generation.current++; }; }, [run]);
  useEffect(() => {
    if (result?.state !== "waiting" || !result.session_id || busy) return;
    const session_id = result.session_id;
    const handle = window.setTimeout(() => void run({ action: "poll", session_id }), Math.max(2, result.interval ?? 5) * 1000);
    return () => window.clearTimeout(handle);
  }, [result, busy, run]);
  const close = () => {
    if (busy === "confirm" || busy === "unlink") return;
    generation.current++;
    if (result?.session_id) void api.manageFeishu(token, mount.id, { action: "cancel", session_id: result.session_id }).catch(() => {});
    onClose();
  };
  const busyAny = !!busy;
  const locked = busy === "confirm" || busy === "unlink";
  return (
    <Modal label="飞书群机器人" className="max-h-[90vh] max-w-lg space-y-4 overflow-y-auto p-6" onClose={close}>
      <div className="flex items-center justify-between gap-2">
        <div>
          <h3 className="flex items-center gap-2 text-lg font-semibold text-[#111112]"><AiMark className={ICON} />飞书群机器人</h3>
          <p className="mt-0.5 text-xs text-[#8e8e93]">{mount.name} · {mount.status === "active" ? "挂载已启用" : "挂载已停用，启用后才能响应"}</p>
        </div>
        <CloseButton onClick={close} disabled={locked} />
      </div>
      {error && <p role="alert" className="rounded-xl bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      {!result && (busy ? <p role="status" className="text-sm text-[#8e8e93]">正在读取连接状态…</p> : <Button onClick={() => void run({ action: "status" })}>重新检查</Button>)}
      {result?.state === "idle" && (
        <>
          <p className="text-sm text-[#666668]">关联飞书应用机器人后，可选择它已加入的群。群自定义 Webhook 不支持接收提问。</p>
          {!manual ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <Button icon={<QrCode className={ICON} strokeWidth={1.75} />} loading={busy === "scan"} disabled={busyAny} onClick={() => void run({ action: "scan" })}>扫码新建</Button>
              <Button variant="outline" disabled={busyAny} onClick={() => { setManual(true); setError(""); }}>关联已有机器人</Button>
            </div>
          ) : (
            <form className="space-y-3" autoComplete="off" onSubmit={(e) => {
              e.preventDefault();
              const fields = new FormData(e.currentTarget);
              const secret = e.currentTarget.elements.namedItem("app_secret") as HTMLInputElement;
              secret.value = "";
              void run({ action: "verify", app_id: String(fields.get("app_id")).trim(), app_secret: String(fields.get("app_secret")).trim() });
            }}>
              <p className="text-xs leading-5 text-[#8e8e93]">在飞书开放平台的「凭证与基础信息」中查看。请确认应用已启用机器人能力，并停用同一应用的其他长连接。</p>
              <Field label="App ID"><Input name="app_id" required maxLength={100} placeholder="cli_…" disabled={busyAny} /></Field>
              <Field label="App Secret"><Input name="app_secret" type="password" autoComplete="new-password" required maxLength={256} disabled={busyAny} /></Field>
              <div className="flex gap-2">
                <Button type="submit" loading={busyAny}>验证机器人</Button>
                <Button variant="outline" disabled={busyAny} onClick={() => { setManual(false); setError(""); }}>返回</Button>
              </div>
            </form>
          )}
        </>
      )}
      {result?.state === "waiting" && (
        <div className="space-y-2 text-center">
          <p className="text-sm text-[#515154]">用飞书手机端扫码，按提示创建机器人</p>
          {result.qr_png && <img className="mx-auto" width={240} height={240} alt="飞书新建机器人二维码" src={"data:image/png;base64," + result.qr_png} />}
          <p className="text-xs text-[#8e8e93]">等待飞书确认，二维码约 {result.expires_in} 秒后过期</p>
        </div>
      )}
      {(result?.state === "ready" || result?.state === "linked") && (
        <div className="rounded-xl border border-black/[0.06] px-3 py-2.5">
          <div className="flex items-center justify-between gap-2">
            <strong className="text-sm text-[#111112]">{result.bot_name}</strong>
            <Badge tone={result.online ? "green" : "amber"}>{result.state === "ready" ? "身份已验证" : result.online ? "长连接在线" : "已关联，长连接未就绪"}</Badge>
          </div>
          <p className="mt-1 text-xs text-[#8e8e93]">{result.app_id}</p>
        </div>
      )}
      {result?.state === "ready" && <p className="text-sm text-[#666668]">确认后将保存凭据并启动长连接。已启用且授权给该挂载的飞书群将可通过 @ 机器人检索资料。</p>}
      {result?.session_id && (
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={busyAny && busy !== "poll"} onClick={() => void run({ action: "cancel", session_id: result.session_id! })}>取消</Button>
          {result.state === "ready" && <Button loading={busy === "confirm"} disabled={busyAny} onClick={() => void run({ action: "confirm", session_id: result.session_id! })}>确认关联</Button>}
        </div>
      )}
      {result?.state === "linked" && (unlink ? (
        <>
          <p className="text-sm text-[#515154]">解除关联会断开长连接并清除保存的飞书凭据。飞书应用和群授权配置会保留。</p>
          <div className="flex gap-2">
            <Button variant="danger" loading={busyAny} onClick={() => void run({ action: "unlink" })}>确认解除关联</Button>
            <Button variant="outline" disabled={busyAny} onClick={() => setUnlink(false)}>取消</Button>
          </div>
        </>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <h4 className="text-sm font-semibold text-[#111112]">选择机器人所在的群</h4>
            <Button variant="outline" size="xs" loading={busyAny} icon={<RefreshCw className="h-3.5 w-3.5" strokeWidth={1.75} />} onClick={() => void run({ action: "chats" })}>刷新群列表</Button>
          </div>
          <p className="text-xs leading-5 text-[#8e8e93]">在飞书群设置中添加机器人后刷新。订阅长连接事件 im.message.receive_v1 并发布应用。请在群绑定中勾选响应挂载、抽屉和启用开关，再到 AI 授权台确认知识检索权限。</p>
          {result.chats.length > 0 && <Input aria-label="搜索飞书群" placeholder="搜索群名或群 ID" value={filter} onChange={(e) => setFilter(e.target.value)} />}
          <div className="max-h-56 space-y-1 overflow-auto">
            {!busy && !error && !result.chats.length && <p className="text-sm text-[#8e8e93]">机器人还没有加入可选的群。</p>}
            {result.chats.filter((chat) => (chat.name + chat.chat_id).includes(filter.trim())).map((chat) => {
              const exists = bindings.some((b) => b.platform === "feishu_group" && b.external_chat_id === chat.chat_id);
              return (
                <div className="ui-row flex items-center justify-between gap-2 px-2 py-1.5" key={chat.chat_id}>
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-[#111112]">{chat.name}</p>
                    <p className="break-all text-xs text-[#8e8e93]">{chat.chat_id}</p>
                  </div>
                  <Button size="xs" disabled={busyAny} onClick={() => onSelect(chat)}>{exists ? "编辑绑定" : "选择群"}</Button>
                </div>
              );
            })}
          </div>
          <Button variant="danger-outline" size="xs" disabled={busyAny} onClick={() => setUnlink(true)}>解除关联</Button>
        </>
      ))}
    </Modal>
  );
}
