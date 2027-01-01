"use client";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link2, RefreshCw, ShieldAlert, Trash2, Unlink } from "lucide-react";
import { Badge, Button, Card, EmptyState, Modal, Skeleton, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { ExternalIdentityLink } from "@/lib/types";
import { formatVerifiedAt, identityPlatformLabel, loadIdentityLinks, maskExternalId, unlinkIdentity } from "./identityLinkLogic";
export interface IdentityLinkPanelProps {
  links: ExternalIdentityLink[]; loading: boolean; error: string | null; busy: string | null; forbidden?: boolean;
  onRefresh: () => void; onRequestUnlink: (link: ExternalIdentityLink) => void;
}
const ICON = "h-3.5 w-3.5";
export function IdentityLinkPanel({
  links, loading, error, busy, forbidden = false, onRefresh, onRequestUnlink,
}: IdentityLinkPanelProps) {
  const denied = Boolean(forbidden);
  return (
    <Card className="p-5" aria-busy={loading || undefined}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-sm font-semibold text-[#111112]"><Link2 className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} /> 我的通道身份绑定</h3>
          <p className="mt-1 text-xs leading-5 text-[#8e8e93]">只在用飞书私聊助手时需要绑定，方便助手识别你。到「我的助手 → 飞书机器人」生成 6 位配对码，在飞书私聊里发送「/bind 配对码」即可认领。接入群机器人请到助手的通道设置。绑定后仍需单独确认助手权限。</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" icon={<RefreshCw className={`${ICON} ${loading ? "animate-spin" : ""}`} strokeWidth={1.75} />} onClick={onRefresh} disabled={loading || busy !== null}>刷新</Button>
          <span role="status" className="text-xs text-[#8e8e93]">{loading ? "正在检查飞书私聊…" : "使用 6 位配对码绑定"}</span>
        </div>
      </div>
      {error && (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-red-200 px-3 py-2 text-sm text-red-700">
          <span className="flex items-center gap-2">
            <ShieldAlert className={ICON} strokeWidth={1.75} />
            <span>{denied ? `权限不足：${error}（仅员工本人登录工作台会话可管理身份绑定，助手的连接密钥无权修改。）` : error}</span>
          </span>
          <Button variant="outline" size="xs" icon={<RefreshCw className={ICON} strokeWidth={1.75} />} onClick={onRefresh}>重试</Button>
        </div>
      )}
      {loading && links.length === 0 ? (
        <div className="mt-3 space-y-2">
          <Skeleton className="h-10 w-full rounded-lg" />
          <Skeleton className="h-10 w-full rounded-lg" />
        </div>
      ) : links.length === 0 ? (
        error ? null : (
          <EmptyState icon={Link2}><p className="text-sm">尚未绑定任何外部身份；到「我的助手 → 飞书机器人」生成 6 位配对码，在飞书私聊中发送「/bind 配对码」即可绑定。</p></EmptyState>
        )
      ) : (
        <div className="mt-3 divide-y divide-black/[0.05]">
          {links.map((link) => (
            <div key={link.id} className="ui-row flex flex-wrap items-center justify-between gap-2 px-2 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone="sky">{identityPlatformLabel(link.platform)}</Badge>
                <code className="rounded-md bg-black/[0.04] px-1.5 py-0.5 text-[11px] text-[#666668]" title="外部身份 ID（已脱敏展示）">{maskExternalId(link.external_user_id)}</code>
                <Badge tone={link.verified_at ? "green" : "amber"}>{link.verified_at ? "已验证" : "未验证"}</Badge>
                <span className="text-[11px] text-[#8e8e93]">{formatVerifiedAt(link.verified_at)}</span>
              </div>
              <Button variant="danger-outline" size="xs" icon={<Unlink className={ICON} strokeWidth={1.75} />} loading={busy === `unlink-${link.id}`} disabled={busy !== null || denied} onClick={() => onRequestUnlink(link)}>解除绑定</Button>
            </div>
          ))}
        </div>
      )}
      <details className="mt-2 text-xs text-[#8e8e93]">
        <summary>了解配对与解绑</summary>
        配对码 5 分钟内有效且只能使用一次；解除绑定后该外部身份立即失效且不会被他人抢占。
      </details>
    </Card>
  );
}
export function IdentityLinkCard({ token }: { token: string }) {
  const toast = useToast();
  const [links, setLinks] = useState<ExternalIdentityLink[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmUnlink, setConfirmUnlink] = useState<ExternalIdentityLink | null>(null);
  const request = useRef(0);
  const refresh = useCallback(async () => {
    setLoading(true); setError(null);
    const current = ++request.current;
    const outcome = await loadIdentityLinks(api, token);
    if (current !== request.current) return;
    if (outcome.ok) { setLinks(outcome.links); setError(null); setForbidden(false); }
    else { setError(outcome.error); setForbidden(outcome.forbidden); if (outcome.forbidden) setLinks([]); }
    setLoading(false);
  }, [token]);
  useEffect(() => { void refresh(); return () => { request.current++; }; }, [refresh]);
  const handleUnlinkConfirm = async () => {
    if (!confirmUnlink || busy) return;
    const target = confirmUnlink;
    setBusy(`unlink-${target.id}`);
    try {
      const outcome = await unlinkIdentity(api, token, target.id);
      setConfirmUnlink(null);
      if (outcome.ok) {
        setError(null); setForbidden(false);
        toast.success("已解除外部身份绑定");
        await refresh();
      } else {
        setError(outcome.error); setForbidden(outcome.forbidden);
        toast.error(outcome.error || "解除外部身份绑定失败");
      }
    } finally { setBusy(null); }
  };
  return (
    <>
      <IdentityLinkPanel links={links} loading={loading} error={error} busy={busy} forbidden={forbidden} onRefresh={() => void refresh()} onRequestUnlink={setConfirmUnlink} />
      {confirmUnlink && <Modal label="确认解除外部身份绑定" className="max-w-sm p-6" onClose={() => { if (!busy) setConfirmUnlink(null); }}>
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 className="h-5 w-5" strokeWidth={1.75} /></span>
          <div>
            <h4 className="font-semibold text-[#111112]">解除【{identityPlatformLabel(confirmUnlink.platform)}】身份绑定？</h4>
            <p className="mt-1 text-xs leading-relaxed text-[#8e8e93]">解除后该外部身份立刻失效，引用它的个人通道将拒绝鉴权；该外部 ID 保留占位，不会被其他人重新绑定。需要时可到「我的助手 → 飞书机器人」重新生成 6 位配对码绑定。</p>
          </div>
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="outline" disabled={busy !== null} onClick={() => setConfirmUnlink(null)}>取消</Button>
          <Button variant="danger" loading={busy === `unlink-${confirmUnlink.id}`} onClick={() => void handleUnlinkConfirm()}>确认解除</Button>
        </div>
      </Modal>}
    </>
  );
}
