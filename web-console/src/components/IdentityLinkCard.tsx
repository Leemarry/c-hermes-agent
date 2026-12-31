"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link2, RefreshCw, ShieldAlert, Trash2, Unlink } from "lucide-react";
import { Badge, Button, Card, EmptyState, Modal, Skeleton, cn, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { ExternalIdentityLink } from "@/lib/types";
import {
  FEISHU_CALLBACK_PATH,
  formatVerifiedAt,
  identityPlatformLabel,
  loadIdentityLinks,
  maskExternalId,
  startFeishuConnect,
  unlinkIdentity,
} from "./identityLinkLogic";

export interface IdentityLinkPanelProps {
  links: ExternalIdentityLink[];
  loading: boolean;
  error: string | null;
  busy: string | null;
  forbidden?: boolean;
  oauthEnabled?: boolean | null;
  onStart: () => void;
  onRefresh: () => void;
  onRequestUnlink: (link: ExternalIdentityLink) => void;
}

export function IdentityLinkPanel({
  links,
  loading,
  error,
  busy,
  forbidden = false,
  oauthEnabled = null,
  onStart,
  onRefresh,
  onRequestUnlink,
}: IdentityLinkPanelProps) {
  const starting = busy === "start";
  const denied = Boolean(forbidden);
  return (
    <Card className="p-5" aria-busy={loading || undefined}>
      <div className="f fw is jb gap-4">
        <div>
          <h3 className="f ic g2 f6 c9">
            <Link2 className="hx wx cb" /> 我的通道身份绑定
          </h3>
          <p className="m1 tx c5">
            只在用飞书私聊助手时需要绑定，方便助手识别你。接入群机器人请到助手的通道设置。绑定后仍需单独确认助手权限。
          </p>
        </div>
        <div className="f fw ic g2">
          <Button
            variant="outline"
            size="sm"
            icon={<RefreshCw className={cn("hy wy", loading && "animate-spin")} />}
            onClick={onRefresh}
            disabled={loading || busy !== null}
          >
            刷新
          </Button>
          {oauthEnabled ? (
            <Button
              variant="primary"
              size="md"
              icon={<Link2 className="h3 w3" />}
              loading={starting}
              onClick={onStart}
              disabled={loading || busy !== null || denied}
              title={denied ? "当前登录会话无权管理身份绑定，请使用员工本人登录工作台" : undefined}
            >
              {starting ? "正在准备飞书授权…" : "一键连接我的飞书"}
            </Button>
          ) : (
            <span role="status" className="tx c5">
              {loading
                ? "正在检查飞书私聊…"
                : oauthEnabled === false
                  ? "未配 OAuth：可到「我的助手 → 飞书机器人」生成 6 位配对码认领私聊"
                  : "暂时无法检查飞书私聊，请刷新"}
            </span>
          )}
        </div>
      </div>

      {error && (
        <div role="alert" className="m3 f fw ic jb g2 r2 b border-red-200 y2 tm text-red-700">
          <span className="f ic g2">
            <ShieldAlert className="h3 w3" />
            <span>
              {denied ? `权限不足：${error}（仅员工本人登录工作台会话可管理身份绑定，AI Agent 凭证无权修改。）` : error}
            </span>
          </span>
          <Button variant="outline" size="xs" icon={<RefreshCw className="hy wy" />} onClick={onRefresh}>
            重试
          </Button>
        </div>
      )}

      {loading && links.length === 0 ? (
        <div className="m3 v2">
          <Skeleton className="h-10 wf r2" />
          <Skeleton className="h-10 wf r2" />
        </div>
      ) : links.length === 0 ? (
        error || !oauthEnabled ? null : (
          <EmptyState icon={Link2}>
            <p className="tm">尚未绑定任何外部身份；点击右上角「一键连接我的飞书」验证本人身份。</p>
          </EmptyState>
        )
      ) : (
        <div className="m3 space-y-2">
          {links.map((link) => (
            <div key={link.id} className="f fw ic jb g2 r2 b b2 p-3">
              <div className="f fw ic g2">
                <Badge tone="sky">{identityPlatformLabel(link.platform)}</Badge>
                <code className="rd s1 p1 t1 c6" title="外部身份 ID（已脱敏展示）">
                  {maskExternalId(link.external_user_id)}
                </code>
                <Badge tone={link.verified_at ? "green" : "amber"}>{link.verified_at ? "已验证" : "未验证"}</Badge>
                <span className="t1 c5">{formatVerifiedAt(link.verified_at)}</span>
              </div>
              <Button
                variant="danger-outline"
                size="xs"
                icon={<Unlink className="hy wy" />}
                loading={busy === `unlink-${link.id}`}
                disabled={busy !== null || denied}
                onClick={() => onRequestUnlink(link)}
              >
                解除绑定
              </Button>
            </div>
          ))}
        </div>
      )}

      {oauthEnabled && (
        <details className="m2 tx c5">
          <summary>了解授权与解绑</summary>
          回调地址：<code className="fm">{FEISHU_CALLBACK_PATH}</code>
          ；授权码仅使用一次，不保存在浏览器中。解除绑定后该外部身份立即失效且不会被他人抢占。
        </details>
      )}
    </Card>
  );
}

export function IdentityLinkCard({ token }: { token: string }) {
  const toast = useToast();
  const [links, setLinks] = useState<ExternalIdentityLink[]>([]);
  const [oauthEnabled, setOauthEnabled] = useState<boolean | null>(null);
  const request = useRef(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmUnlink, setConfirmUnlink] = useState<ExternalIdentityLink | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    const current = ++request.current;
    const [outcome, enabled] = await Promise.all([
      loadIdentityLinks(api, token),
      api.systemCapabilities(token).then(
        (caps) => (typeof caps?.feishu_oauth_enabled === "boolean" ? caps.feishu_oauth_enabled : null),
        (err) => (err?.status === 503 ? false : null),
      ),
    ]);
    if (current !== request.current) return;
    setOauthEnabled(enabled);
    if (outcome.ok) {
      setLinks(outcome.links);
      setError(null);
      setForbidden(false);
    } else {
      setError(outcome.error);
      setForbidden(outcome.forbidden);
      if (outcome.forbidden) setLinks([]);
    }
    setLoading(false);
  }, [token]);

  useEffect(() => {
    void refresh();
    return () => {
      request.current++;
    };
  }, [refresh]);

  const handleStart = async () => {
    if (busy || forbidden || !oauthEnabled || loading) return;
    setBusy("start");
    setError(null);
    try {
      const outcome = await startFeishuConnect(api, token);
      if (outcome.unavailable) {
        setOauthEnabled(false);
        return;
      }
      if (outcome.ok && outcome.authorizeUrl) {
        window.location.assign(outcome.authorizeUrl);
        return;
      }
      setError(outcome.error);
      setForbidden(outcome.forbidden);
      toast.error(outcome.error || "发起飞书授权失败");
    } finally {
      setBusy(null);
    }
  };

  const handleUnlinkConfirm = async () => {
    if (!confirmUnlink || busy) return;
    const target = confirmUnlink;
    setBusy(`unlink-${target.id}`);
    try {
      const outcome = await unlinkIdentity(api, token, target.id);
      setConfirmUnlink(null);
      if (outcome.ok) {
        setError(null);
        setForbidden(false);
        toast.success("已解除外部身份绑定");
        await refresh();
      } else {
        setError(outcome.error);
        setForbidden(outcome.forbidden);
        toast.error(outcome.error || "解除外部身份绑定失败");
      }
    } finally {
      setBusy(null);
    }
  };

  return (
    <>
      <IdentityLinkPanel
        links={links}
        loading={loading}
        error={error}
        busy={busy}
        forbidden={forbidden}
        oauthEnabled={oauthEnabled}
        onStart={() => void handleStart()}
        onRefresh={() => void refresh()}
        onRequestUnlink={setConfirmUnlink}
      />
      {confirmUnlink && (
        <Modal
          label="确认解除外部身份绑定"
          className="max-w-sm r4 bw p-6"
          onClose={() => {
            if (!busy) setConfirmUnlink(null);
          }}
        >
          <div className="f is g3">
            <div className="f h-10 w-10 s0 ic jc rf br50 text-red-600">
              <Trash2 className="h-5 w-5" />
            </div>
            <div>
              <h4 className="f7 c9">解除【{identityPlatformLabel(confirmUnlink.platform)}】身份绑定？</h4>
              <p className="m1 tx lr c5">
                解除后该外部身份立刻失效，引用它的个人通道将拒绝鉴权；该外部 ID
                保留占位，不会被其他人重新绑定。需要时可重新「一键连接我的飞书」。
              </p>
            </div>
          </div>
          <div className="mt-5 f justify-end g2">
            <Button variant="outline" disabled={busy !== null} onClick={() => setConfirmUnlink(null)}>
              取消
            </Button>
            <Button
              variant="danger"
              loading={busy === `unlink-${confirmUnlink.id}`}
              onClick={() => void handleUnlinkConfirm()}
            >
              确认解除
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}
