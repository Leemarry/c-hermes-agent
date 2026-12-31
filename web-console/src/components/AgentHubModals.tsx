"use client";
import React, { useEffect, useState } from "react";
import { ArrowRight, Check, Copy, KeyRound, ShieldAlert } from "lucide-react";
import { NotificationPreferencesCard } from "@/components/NotificationPreferencesCard";
import { Button, CloseButton, Field, MenuSelect, Modal, Textarea, copyToClipboard, useToast, type IconType } from "@/components/ui";
import { api } from "@/lib/api";
import type { DelegatablePermission, PermissionRequestItem } from "@/lib/types";
function ModalHead({ icon: Icon, title, hint, onClose }: { icon?: IconType; title: string; hint: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div className="flex items-center gap-2">
        {Icon && <span className="ui-page-icon"><Icon className="h-4 w-4" strokeWidth={1.75} /></span>}
        <div><h3 className="ui-title">{title}</h3><p className="ui-subtitle mt-0.5">{hint}</p></div>
      </div>
      <CloseButton onClick={onClose} />
    </div>
  );
}
export function NotificationPrefsModal({ token, onClose }: { token: string; onClose: () => void }) {
  return (
    <Modal onClose={onClose} label="接收与转推偏好" className="max-w-3xl p-5">
      <ModalHead title="接收与转推偏好" hint="控制站内提醒、外部助手转推、飞书私聊主动推送与邮箱通知，不需要跳离当前页面。" onClose={onClose} />
      <div className="mt-4"><NotificationPreferencesCard token={token} /></div>
    </Modal>
  );
}
const FEISHU_SETUP_CMD = `# 在服务器部署目录 .env 中添加（至少 32 位随机字符）
HERMES_AGENT_KEY=<你的32位以上随机密钥>
ENABLE_CHANNEL_RUNTIME=true
# 启动统一的 hermes-agent 服务（含官方通道插件）
docker compose --profile hermes-agent up -d`;
export function FeishuSetupModal({ onClose, onUseExternal, onOpenChannelsAdmin }: {
  onClose: () => void;
  onUseExternal?: () => void;
  onOpenChannelsAdmin?: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const copyCmd = async () => {
    if (await copyToClipboard(FEISHU_SETUP_CMD)) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  };
  return (
    <Modal onClose={onClose} label="飞书机器人开通说明" className="max-w-lg p-5">
      <ModalHead title="飞书机器人开通说明" hint="由部署人员开启一次服务后，每个员工即可在此页直接扫码绑定。" onClose={onClose} />
      <pre className="mt-4 overflow-x-auto whitespace-pre-wrap rounded-xl bg-[#111112] p-3.5 text-xs leading-6 text-[#f5f5f7]">{FEISHU_SETUP_CMD}</pre>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
        <Button size="sm" variant="outline" onClick={() => void copyCmd()} icon={copied ? <Check className="h-3.5 w-3.5" strokeWidth={1.75} /> : <Copy className="h-3.5 w-3.5" strokeWidth={1.75} />}>
          {copied ? "已复制命令" : "复制开通命令"}
        </Button>
        <div className="flex flex-wrap gap-2">
          {onUseExternal && <Button size="sm" variant="outline" onClick={() => { onClose(); onUseExternal(); }}>先用外部接入 (MCP)</Button>}
          {onOpenChannelsAdmin && <Button size="sm" variant="primary-soft" onClick={() => { onClose(); onOpenChannelsAdmin(); }}>打开通道管理 <ArrowRight className="h-3.5 w-3.5" strokeWidth={1.75} /></Button>}
          <Button size="sm" onClick={onClose}>知道了</Button>
        </div>
      </div>
    </Modal>
  );
}
export function PermissionRequestModal({ token, defaultPermissionKey, onClose, onSubmitted }: {
  token: string;
  defaultPermissionKey?: string;
  onClose: () => void;
  onSubmitted?: (item: PermissionRequestItem) => void;
}) {
  const toast = useToast();
  const [catalog, setCatalog] = useState<DelegatablePermission[]>([]);
  const [permKey, setPermKey] = useState(defaultPermissionKey || "");
  const [reason, setReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    api.listDelegatablePermissions(token)
      .then((rows) => { if (!active) return; setCatalog(rows); if (!defaultPermissionKey && rows[0]) setPermKey(rows[0].key); })
      .catch((err) => active && setError((err as Error).message || "加载可申请权限失败"))
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, [token, defaultPermissionKey]);
  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!permKey || submitting) return;
    setSubmitting(true); setError("");
    try {
      const created = await api.createPermissionRequest(token, permKey, reason.trim());
      toast.success(`已提交「${created.permission_label}」申请，等待总监管审批`);
      onSubmitted?.(created);
      onClose();
    } catch (err) {
      setError((err as Error).message || "提交申请失败");
    } finally { setSubmitting(false); }
  };
  const selected = catalog.find((item) => item.key === permKey);
  return (
    <Modal onClose={onClose} label="申请功能权限" className="max-w-lg p-5">
      <ModalHead icon={KeyRound} title="向总监管申请功能权限" hint="审批通过后自动生效，无需再手动配置。" onClose={onClose} />
      <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-3">
        {loading ? <p className="text-xs text-[#8e8e93]">正在加载可申请权限…</p> : (
          <Field label="需要开通的功能">
            <MenuSelect label="需要开通的功能" value={permKey} onChange={setPermKey} menuWidth={300} options={catalog.map((item) => ({ value: item.key, label: item.label, hint: item.desc }))} />
          </Field>
        )}
        {selected && <p className="rounded-xl bg-[#f7f7f8] px-3 py-2 text-xs text-[#666668]">{selected.desc}</p>}
        <Field label="申请说明（可选）">
          <Textarea rows={2} value={reason} onChange={(e) => setReason(e.target.value)} placeholder="例如：负责部门通道接入，需要查看投递日志" />
        </Field>
        <p className="flex items-center gap-1.5 text-[11px] text-amber-700">
          <ShieldAlert className="h-3.5 w-3.5 shrink-0" strokeWidth={1.75} />
          模型密钥与角色权限管理属于总监管专属红线，不在此申请范围内。
        </p>
        {error && <p className="rounded-xl bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" size="sm" onClick={onClose}>取消</Button>
          <Button type="submit" size="sm" loading={submitting} disabled={!permKey || loading}>提交申请</Button>
        </div>
      </form>
    </Modal>
  );
}
