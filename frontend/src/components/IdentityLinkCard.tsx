"use client";
import React, { useCallback, useEffect, useState } from "react";
import { Link2, RefreshCw, ShieldAlert, Trash2, Unlink } from "lucide-react";
import { Badge, Button, Card, EmptyState, Modal, Skeleton, useToast } from "@/components/ui";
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
  onStart: () => void;
  onRefresh: () => void;
  onRequestUnlink: (link: ExternalIdentityLink) => void;
}

export function IdentityLinkPanel({
  links,
  loading,
  error,
  busy,
  onStart,
  onRefresh,
  onRequestUnlink,
}: IdentityLinkPanelProps) {
  const starting = busy === "start";
  return (
    <Card className="p-5">
      <div className="f fw is jb gap-4">
        <div>
          <h3 className="f ic g2 f6 c9">
            <Link2 className="hx wx cb" /> 我的通道身份绑定
          </h3>
          <p className="m1 tx c5">
            绑定您本人的飞书身份后，飞书私聊（feishu_dm）等个人通道可据此识别「本人」并做权限校验；绑定前仍须在 Web 授权台显式确认 AI 委托范围。
          </p>
        </div>
        <div className="f fw ic g2">
          <Button
            variant="outline"
            size="sm"
            icon={<RefreshCw className="hy wy" />}
            onClick={onRefresh}
            disabled={loading || busy !== null}
          >
            刷新
          </Button>
          <Button
            variant="primary"
            size="md"
            icon={<Link2 className="h3 w3" />}
            loading={starting}
            onClick={onStart}
            disabled={loading || busy !== null}
          >
            {starting ? "正在准备飞书授权…" : "一键连接我的飞书"}
          </Button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="m3 f fw ic jb g2 r2 b border-red-200 y2 tm text-red-700"
        >
          <span className="f ic g2">
            <ShieldAlert className="h3 w3" /> {error}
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
        <EmptyState icon={Link2}>
          <p className="tm">尚未绑定任何外部身份；点击右上角「一键连接我的飞书」完成 OAuth 授权。</p>
        </EmptyState>
      ) : (
        <div className="m3 space-y-2">
          {links.map((link) => (
            <div key={link.id} className="f fw ic jb g2 r2 b b2 p-3">
              <div className="f fw ic g2">
                <Badge tone="sky">{identityPlatformLabel(link.platform)}</Badge>
                <code className="rd s1 p1 t1 c6" title="外部身份 ID（已脱敏展示）">
                  {maskExternalId(link.external_user_id)}
                </code>
                <Badge tone={link.verified_at ? "green" : "amber"}>
                  {link.verified_at ? "已验证" : "未验证"}
                </Badge>
                <span className="t1 c5">{formatVerifiedAt(link.verified_at)}</span>
              </div>
              <Button
                variant="danger-outline"
                size="xs"
                icon={<Unlink className="hy wy" />}
                loading={busy === `unlink-${link.id}`}
                disabled={busy !== null}
                onClick={() => onRequestUnlink(link)}
              >
                解除绑定
              </Button>
            </div>
          ))}
        </div>
      )}

      <p className="m2 tx c5">
        回调地址：<code className="fm">{FEISHU_CALLBACK_PATH}</code>；授权码仅使用一次，不保存在浏览器中。解除绑定后该外部身份立即失效且不会被他人抢占。
      </p>
    </Card>
  );
}

export function IdentityLinkCard({ token }: { token: string }) {
  const toast = useToast();
  const [links, setLinks] = useState<ExternalIdentityLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmUnlink, setConfirmUnlink] = useState<ExternalIdentityLink | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    const outcome = await loadIdentityLinks(api, token);
    if (outcome.ok) {
      setLinks(outcome.links);
      setError(null);
    } else {
      setError(outcome.error);
    }
    setLoading(false);
  }, [token]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const handleStart = async () => {
    if (busy) return;
    setBusy("start");
    try {
      const outcome = await startFeishuConnect(api, token);
      if (outcome.ok && outcome.authorizeUrl) {
        window.location.assign(outcome.authorizeUrl);
        return;
      }
      setError(outcome.error);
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
        toast.success("已解除外部身份绑定");
        await refresh();
      } else {
        setError(outcome.error);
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
                解除后该外部身份立刻失效，引用它的个人通道将拒绝鉴权；该外部 ID 保留占位，不会被其他人重新绑定。需要时可重新「一键连接我的飞书」。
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
