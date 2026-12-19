"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { Bot, QrCode, RefreshCw } from "lucide-react";
import { Badge, Button, CloseButton, Field, Input, Modal } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentHubItem, FeishuChat, FeishuCommand, FeishuResult } from "@/lib/types";

export type AgentFeishuMode = "menu" | "scan" | "manual" | "chats";

interface Props {
  token: string;
  agent: AgentHubItem;
  initialMode?: AgentFeishuMode;
  onClose: () => void;
  onChanged?: () => void | Promise<void>;
}

export function AgentFeishuModal({ token, agent, initialMode = "menu", onClose, onChanged }: Props) {
  const [result, setResult] = useState<FeishuResult | null>(null);
  const [busy, setBusy] = useState<FeishuCommand["action"] | null>(null);
  const [error, setError] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [manual, setManual] = useState(false);
  const [unlink, setUnlink] = useState(false);
  const [filter, setFilter] = useState("");
  const generation = useRef(0);
  const autoHandled = useRef(false);

  const onChangedRef = useRef(onChanged);
  onChangedRef.current = onChanged;
  const notifyChanged = useCallback(() => {
    const fn = onChangedRef.current;
    if (!fn) return;
    void Promise.resolve(fn()).catch(() => {});
  }, []);

  const run = useCallback(
    async (command: FeishuCommand) => {
      const current = ++generation.current;
      setBusy(command.action);
      setError("");
      setUnavailable(false);
      try {
        const data = await api.bindAgentChannel(token, agent.mount_id, "feishu", command);
        if (current !== generation.current) return;
        setResult((prev) =>
          data.state === "waiting" && data.session_id === prev?.session_id
            ? { ...data, qr_png: data.qr_png ?? prev.qr_png }
            : data
        );
        setManual(false);
        setUnlink(false);
        if (data.state === "linked" && command.action !== "chats") {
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
        if (
          command.action === "confirm" ||
          command.action === "cancel" ||
          (command.action === "poll" && /失效|过期|已变化/.test(apiError.message || ""))
        ) {
          setResult(null);
        }
        setError(apiError.message || "操作失败，请重试");
      } finally {
        if (current === generation.current) setBusy(null);
      }
    },
    [token, agent.mount_id, notifyChanged]
  );

  useEffect(() => {
    void run({ action: "status" });
    return () => {
      generation.current++;
    };
  }, [run]);

  useEffect(() => {
    if (!result || busy || initialMode === "menu" || autoHandled.current) return;
    autoHandled.current = true;
    if (initialMode === "scan" && result.state === "idle") {
      void run({ action: "scan" });
    } else if (initialMode === "manual" && result.state === "idle") {
      setManual(true);
    } else if (initialMode === "chats" && result.state === "linked") {
      void run({ action: "chats" });
    }
  }, [result, busy, initialMode, run]);

  useEffect(() => {
    if (result?.state !== "waiting" || !result.session_id || busy) return;
    const sessionId = result.session_id;
    const handle = window.setTimeout(
      () => void run({ action: "poll", session_id: sessionId }),
      Math.max(2, result.interval ?? 5) * 1000
    );
    return () => window.clearTimeout(handle);
  }, [result, busy, run]);

  const close = () => {
    if (busy === "confirm" || busy === "unlink") return;
    generation.current++;
    if (result?.session_id) {
      void api
        .bindAgentChannel(token, agent.mount_id, "feishu", { action: "cancel", session_id: result.session_id })
        .catch(() => {});
    }
    onClose();
  };

  const visibleChats: FeishuChat[] = (result?.chats || []).filter((chat) =>
    `${chat.name} ${chat.chat_id}`.toLowerCase().includes(filter.trim().toLowerCase())
  );

  return (
    <Modal label="飞书机器人" className="max-h-[90vh] max-w-lg space-y-4 oa r4 bw p-6" onClose={close}>
      <div className="f ic jb g2">
        <div>
          <h3 className="f ic g2 text-lg f7 c9">
            <Bot className="h-5 w-5 cb" /> 飞书机器人
          </h3>
          <p className="m1 tx c5">
            {agent.name} · 只作用于当前助手，不影响其他助手
          </p>
        </div>
        <CloseButton onClick={close} disabled={busy === "confirm" || busy === "unlink"} />
      </div>

      {unavailable ? (
        <div role="status" className="space-y-3 r3 s50 p-4 tm c6">
          <div className="f ic g2 f6">
            <Bot className="hx wx" /> 飞书机器人通道待管理员开通
          </div>
          <p className="tx c5">管理员完成 HERMES_FEISHU_KEY 与飞书接入服务配置后，这里会自动开放扫码新建与关联已有机器人。</p>
        </div>
      ) : error ? (
        <p role="alert" className="r2 br50 p-3 tm text-red-700">{error}</p>
      ) : null}

      {!unavailable && !result && (busy ? (
        <p role="status" className="tx c5">正在读取连接状态…</p>
      ) : (
        <Button onClick={() => void run({ action: "status" })}>重新检查</Button>
      ))}

      {!unavailable && result?.state === "idle" && (
        <>
          <p className="tm c6">
            关联飞书应用机器人后，可选择它已加入的群。扫码新建或关联已有机器人都会通过当前助手的独立通道完成绑定。
          </p>
          {!manual ? (
            <div className="grid gap-3 sm:grid-cols-2">
              <Button
                icon={<QrCode className="hx wx" />}
                loading={busy === "scan"}
                disabled={!!busy}
                onClick={() => void run({ action: "scan" })}
              >
                扫码新建
              </Button>
              <Button
                variant="outline"
                disabled={!!busy}
                onClick={() => {
                  setManual(true);
                  setError("");
                }}
              >
                关联已有机器人
              </Button>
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
                void run({
                  action: "verify",
                  app_id: String(fields.get("app_id")).trim(),
                  app_secret: String(fields.get("app_secret")).trim(),
                });
              }}
            >
              <p className="tx c5">
                在飞书开放平台的「凭证与基础信息」中查看。请确认应用已启用机器人能力，并停用同一应用的其他长连接。
              </p>
              <Field label="App ID">
                <Input name="app_id" required maxLength={100} placeholder="cli_…" disabled={!!busy} autoComplete="off" />
              </Field>
              <Field label="App Secret">
                <Input name="app_secret" type="password" autoComplete="new-password" required maxLength={256} disabled={!!busy} />
              </Field>
              <div className="f g2">
                <Button type="submit" loading={!!busy}>验证机器人</Button>
                <Button
                  variant="outline"
                  disabled={!!busy}
                  onClick={() => {
                    setManual(false);
                    setError("");
                  }}
                >
                  返回
                </Button>
              </div>
            </form>
          )}
        </>
      )}

      {!unavailable && result?.state === "waiting" && (
        <div className="space-y-2 tcc">
          <p className="tm c7">用飞书手机端扫码，按提示创建机器人</p>
          {result.qr_png && (
            <img
              className="mx-auto"
              width={240}
              height={240}
              alt="飞书新建机器人二维码"
              src={"data:image/png;base64," + result.qr_png}
            />
          )}
          <p className="tx c5">等待飞书确认，二维码约 {result.expires_in} 秒后过期</p>
        </div>
      )}

      {!unavailable && (result?.state === "ready" || result?.state === "linked") && (
        <div className="r3 s50 p-3">
          <div className="f ic jb g2">
            <strong className="tm c9">{result.bot_name}</strong>
            <Badge tone={result.online ? "green" : "amber"}>
              {result.state === "ready" ? "身份已验证" : result.online ? "长连接在线" : "已关联，长连接未就绪"}
            </Badge>
          </div>
          <p className="m1 tx c5">{result.app_id}</p>
        </div>
      )}

      {!unavailable && result?.state === "ready" && (
        <p className="tm c6">确认后将把凭据加密保存到后端并启动长连接；前端不会回显 App Secret。</p>
      )}

      {!unavailable && result?.session_id && (
        <div className="f g2 justify-end">
          <Button
            variant="outline"
            disabled={!!busy && busy !== "poll"}
            onClick={() => void run({ action: "cancel", session_id: result.session_id! })}
          >
            取消
          </Button>
          {result.state === "ready" && (
            <Button
              loading={busy === "confirm"}
              disabled={!!busy}
              onClick={() => void run({ action: "confirm", session_id: result.session_id! })}
            >
              确认关联
            </Button>
          )}
        </div>
      )}

      {!unavailable && result?.state === "linked" && (unlink ? (
        <>
          <p className="tm c7">解除关联会断开长连接并清除当前助手保存的飞书凭据。飞书应用和群授权配置会保留。</p>
          <div className="f g2">
            <Button variant="danger" loading={!!busy} onClick={() => void run({ action: "unlink" })}>
              确认解除关联
            </Button>
            <Button variant="outline" disabled={!!busy} onClick={() => setUnlink(false)}>
              取消
            </Button>
          </div>
        </>
      ) : (
        <>
          <div className="f ic jb g2">
            <h4 className="f6 c9">机器人已加入的群</h4>
            <Button
              variant="outline"
              size="xs"
              loading={!!busy}
              icon={<RefreshCw className="hy wy" />}
              onClick={() => void run({ action: "chats" })}
            >
              刷新群列表
            </Button>
          </div>
          <p className="tx c5">
            群↔抽屉白名单、唯一主播报者与投递日志请在管理后台「通道与日志」配置；群聊不会读取任何人的个人私有抽屉。
          </p>
          {result.chats.length > 0 && (
            <Input
              aria-label="搜索飞书群"
              placeholder="搜索群名或群 ID"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          )}
          <div className="max-h-56 space-y-2 oa">
            {!busy && !error && !result.chats.length && <p className="tm c5">机器人还没有加入可选的群。</p>}
            {visibleChats.map((chat) => (
              <div className="f ic jb g2 r2 b b2 p-3" key={chat.chat_id}>
                <div className="min-w-0">
                  <p className="tm f6 truncate">{chat.name}</p>
                  <p className="tx c5 break-all">{chat.chat_id}</p>
                </div>
                <Badge tone="green">机器人已加入</Badge>
              </div>
            ))}
          </div>
          {!unlink && (
            <Button variant="danger-outline" size="xs" disabled={!!busy} onClick={() => setUnlink(true)}>
              解除关联
            </Button>
          )}
        </>
      ))}
    </Modal>
  );
}
