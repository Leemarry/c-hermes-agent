"use client";
import React, { useEffect, useState } from "react";
import { CheckCircle2, Copy, Laptop, Plus, ShieldCheck, Trash2 } from "lucide-react";
import { Badge, Button, Card, EmptyState, copyToClipboard, useToast } from "@/components/ui";
import { api } from "@/lib/api";
import type { DesktopWorkerDeviceItem } from "@/lib/types";

export const DESKTOP_SETUP_WIZARD_STEPS = [
  {
    step: 1,
    title: "第 1 步 · 配对绑定电脑",
    detail: "在此为每台办公电脑生成独立一次性设备令牌，桌面端仅主动加密出站连云端，不开放本地端口。",
  },
  {
    step: 2,
    title: "第 2 步 · 选定单个工作目录",
    detail: "在桌面端执行环境体检并仅选择一个专用工作文件夹（默认并强制禁止全盘、主目录与系统目录）。",
  },
  {
    step: 3,
    title: "第 3 步 · 写文件与命令逐次确认",
    detail: "AI 每次请求写文件、保存截图标注或执行命令，桌面端必弹原生确认窗显示工作目录与详情，点「允许」才放行。",
  },
] as const;

export function DesktopBridgePanel({ token }: { token: string }) {
  const toast = useToast();
  const [devices, setDevices] = useState<DesktopWorkerDeviceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [pairing, setPairing] = useState(false);
  const [deviceName, setDeviceName] = useState("");
  const [platform, setPlatform] = useState<"windows" | "macos" | "linux">("windows");
  const [rootLabel, setRootLabel] = useState("");
  const [issuedToken, setIssuedToken] = useState<string | null>(null);

  const loadDevices = async () => {
    setLoading(true);
    try {
      const res = await api.listDesktopDevices(token);
      setDevices(Array.isArray(res.devices) ? res.devices : []);
    } catch (err) {
      toast.error((err as Error).message || "加载桌面设备列表失败");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadDevices();
  }, [token]);

  const handlePair = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = deviceName.trim();
    if (!cleaned) {
      toast.error("请输入设备名称，例如：办公室 Windows 主力机");
      return;
    }
    setPairing(true);
    try {
      const res = await api.pairDesktopDevice(token, {
        device_name: cleaned,
        platform,
        allowed_root_label: rootLabel.trim(),
        workspace_mode: "single_dir_whitelist",
        require_confirm_write: true,
        require_confirm_exec: true,
      });
      setIssuedToken(res.device_token);
      setDeviceName("");
      setRootLabel("");
      toast.success(`已配对桌面设备「${res.device.device_name}」`);
      await loadDevices();
    } catch (err) {
      toast.error((err as Error).message || "配对桌面设备失败");
    } finally {
      setPairing(false);
    }
  };

  const handleRevoke = async (device: DesktopWorkerDeviceItem) => {
    try {
      await api.revokeDesktopDevice(token, device.id);
      toast.success(`已立即吊销「${device.device_name}」的桌面桥接令牌`);
      await loadDevices();
    } catch (err) {
      toast.error((err as Error).message || "吊销设备失败");
    }
  };

  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Laptop className="h-4 w-4 text-[#0071e3]" strokeWidth={1.75} />
          <h2 className="text-sm font-semibold text-[#111112]">桌面端安全出站桥接（多电脑绑定）</h2>
          <Badge tone="blue">单目录白名单 · 强制原生确认</Badge>
        </div>
        <Badge tone="green">零入站端口</Badge>
      </div>

      <div className="rounded-xl border border-emerald-200 bg-emerald-50/70 px-3.5 py-2.5 text-xs leading-5 text-emerald-950">
        <div className="flex items-center gap-1.5 font-semibold">
          <ShieldCheck className="h-4 w-4 text-emerald-700" strokeWidth={1.75} />
          安全反超红线（强制生效，不可关闭）
        </div>
        <p className="mt-1">
          默认且仅允许「单目录白名单」并内置 10 层路径护栏（自动拦截绝对路径、`..`、软链逃逸、系统目录与 `.env`/私钥）；所有写文件、截图标注保存与终端命令必须弹出桌面原生确认窗（显示工作目录、命令/目标文件、`拒绝 / 允许`），绝不默认全盘访问或自动放行。
        </p>
      </div>

      <div className="grid gap-2.5 sm:grid-cols-3">
        {DESKTOP_SETUP_WIZARD_STEPS.map((item) => (
          <div key={item.step} className="rounded-xl border border-black/[0.06] bg-[#fafafa] p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-[#111112]">
              <CheckCircle2 className="h-3.5 w-3.5 text-[#0071e3]" strokeWidth={1.75} />
              {item.title}
            </div>
            <p className="mt-1 text-[11px] leading-5 text-[#666668]">{item.detail}</p>
          </div>
        ))}
      </div>

      <form onSubmit={handlePair} className="grid gap-2.5 sm:grid-cols-4">
        <input
          aria-label="桌面设备名称"
          className="ui-input ui-input-sm"
          placeholder="设备名称（如：财务部主力机）"
          value={deviceName}
          onChange={(e) => setDeviceName(e.target.value)}
        />
        <select
          aria-label="操作系统平台"
          className="ui-input ui-input-sm"
          value={platform}
          onChange={(e) => setPlatform(e.target.value as "windows" | "macos" | "linux")}
        >
          <option value="windows">Windows 桌面端</option>
          <option value="macos">macOS 桌面端</option>
          <option value="linux">Linux 桌面端</option>
        </select>
        <input
          aria-label="授权单目录备注"
          className="ui-input ui-input-sm"
          placeholder="单目录备注（如：Q2复盘工作区）"
          value={rootLabel}
          onChange={(e) => setRootLabel(e.target.value)}
        />
        <Button type="submit" size="sm" variant="primary" loading={pairing} icon={<Plus className="h-3.5 w-3.5" />}>
          配对新电脑
        </Button>
      </form>

      {issuedToken && (
        <div className="space-y-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold">一次性设备令牌（仅显示这一次，请直接填入桌面端）</span>
            <div className="flex items-center gap-2">
              <Button
                size="xs"
                variant="outline"
                icon={<Copy className="h-3.5 w-3.5" />}
                onClick={async () => {
                  const ok = await copyToClipboard(issuedToken);
                  toast.success(ok ? "已复制一次性设备令牌" : "复制失败");
                }}
              >
                复制令牌
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setIssuedToken(null)}>隐藏</Button>
            </div>
          </div>
          <code className="block break-all rounded-lg bg-white/80 px-2.5 py-1.5 font-mono text-[11px]">{issuedToken}</code>
        </div>
      )}

      {loading ? (
        <p className="text-xs text-[#8e8e93]">正在加载已绑定电脑…</p>
      ) : devices.length === 0 ? (
        <EmptyState icon={Laptop} className="py-6 text-xs">
          <span>还没有绑定桌面端电脑。配对后可通过单目录白名单与原生确认弹窗安全协同。</span>
        </EmptyState>
      ) : (
        <ul className="divide-y divide-black/[0.05]">
          {devices.map((dev) => (
            <li key={dev.id} className="flex flex-wrap items-center justify-between gap-2 py-2.5 text-xs">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-[#111112]">{dev.device_name}</span>
                  <Badge tone="gray">{dev.platform}</Badge>
                  <Badge tone={dev.status === "active" ? "green" : "gray"}>
                    {dev.status === "active" ? "已绑定" : "已吊销"}
                  </Badge>
                  {dev.allowed_root_label && <Badge tone="blue">白名单：{dev.allowed_root_label}</Badge>}
                </div>
                <p className="mt-0.5 text-[11px] text-[#8e8e93]">
                  策略：单目录白名单 · 写文件强制确认 · 命令强制确认
                  {dev.last_seen_at ? ` · 最近在线 ${new Date(dev.last_seen_at).toLocaleString()}` : " · 尚未连线"}
                </p>
              </div>
              {dev.status === "active" && (
                <Button size="xs" variant="outline" icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => void handleRevoke(dev)}>
                  吊销
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
