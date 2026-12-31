"use client";
import React, { useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Link2 } from "lucide-react";
import { Badge, Card, Spinner, btnClass } from "@/components/ui";
import { api } from "@/lib/api";
import type { ExternalIdentityLink } from "@/lib/types";
import {
  completeFeishuCallback,
  formatVerifiedAt,
  identityPlatformLabel,
  maskExternalId,
  type CompleteConnectOutcome,
} from "@/components/identityLinkLogic";
const TOKEN_STORAGE_KEY = "dh_jwt";
type CallbackPhase = "loading" | "success" | "error" | "unauthenticated";
export default function FeishuIdentityCallbackPage() {
  const [phase, setPhase] = useState<CallbackPhase>("loading");
  const [message, setMessage] = useState<string | null>(null);
  const [link, setLink] = useState<ExternalIdentityLink | null>(null);
  const searchRef = useRef<string | null>(null);
  const outcomeRef = useRef<Promise<CompleteConnectOutcome> | null>(null);
  useEffect(() => {
    let active = true;
    if (searchRef.current === null) {
      searchRef.current = window.location.search;
      try {
        window.history.replaceState({}, "", window.location.pathname);
      } catch {
        // History API unavailable: still avoid persisting the one-time code anywhere else.
      }
    }
    const search = searchRef.current || "";
    if (!outcomeRef.current) {
      let token = "";
      try {
        token = window.localStorage.getItem(TOKEN_STORAGE_KEY) || "";
      } catch {
        token = "";
      }
      outcomeRef.current = completeFeishuCallback(api, token, search);
    }
    outcomeRef.current
      .then((outcome) => {
        if (!active) return;
        if (outcome.ok && outcome.link) {
          setLink(outcome.link);
          setMessage(null);
          setPhase("success");
          return;
        }
        setMessage(outcome.error || "完成飞书身份绑定失败");
        setPhase(outcome.unauthenticated ? "unauthenticated" : "error");
      })
      .catch(() => {
        if (!active) return;
        setMessage("完成飞书身份绑定失败，请返回工作台重新发起连接。");
        setPhase("error");
      });
    return () => {
      active = false;
    };
  }, []);
  return (
    <main className="mx-auto min-h-screen max-w-xl p-6">
      <Card className="p-8">
        <div className="flex items-center gap-2 font-semibold text-slate-900">
          <Link2 className="h-4 w-4 text-blue-600" /> 飞书身份绑定
        </div>
        {phase === "loading" && (
          <div role="status" className="mt-4 flex items-center gap-3">
            <Spinner className="h-4 w-4 text-blue-600" />
            <div>
              <h1 className="font-bold text-slate-900">正在校验飞书授权并绑定身份…</h1>
              <p className="mt-1 text-sm text-slate-600">授权码仅使用一次，请勿关闭或刷新页面。</p>
            </div>
          </div>
        )}
        {phase === "success" && link && (
          <div role="status" className="mt-4">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              <h1 className="font-bold text-emerald-700">飞书身份绑定成功</h1>
            </div>
            <div className="m3 flex flex-wrap items-center gap-2 rounded-lg border border-slate-200 p-3">
              <Badge tone="sky">{identityPlatformLabel(link.platform)}</Badge>
              <code className="rounded bg-slate-100 px-1.5 text-[11px] text-slate-600">{maskExternalId(link.external_user_id)}</code>
              <Badge tone="green">已验证</Badge>
              <span className="text-[11px] text-slate-500">{formatVerifiedAt(link.verified_at)}</span>
            </div>
            <p className="mt-2 text-sm text-slate-600"> 返回工作台后可在「AI Agent 开放连接与 Web 显式授权台 → 我的通道身份绑定」查看或解除绑定；外部身份 ID 已脱敏展示。 </p>
            <div className="mt-4">
              <a href="/" className={btnClass("primary", "md")}> 返回工作台 </a>
            </div>
          </div>
        )}
        {(phase === "error" || phase === "unauthenticated") && (
          <div role="alert" className="mt-4">
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 text-red-600" />
              <h1 className="font-bold text-red-700"> {phase === "unauthenticated" ? "需要先登录工作台" : "飞书身份绑定失败"} </h1>
            </div>
            <p className="mt-2 text-sm text-slate-600">{message}</p>
            <p className="mt-1 text-xs text-slate-500"> {phase === "unauthenticated" ? "请返回工作台登录后，在「AI 授权与推送台」重新点击「一键连接我的飞书」。" : "授权码有效期很短且只能使用一次，请返回工作台重新发起连接。"} </p>
            <div className="mt-4">
              <a href="/" className={btnClass("outline", "md")}> 返回工作台 </a>
            </div>
          </div>
        )}
        <p className="mt-2 text-xs text-slate-500">
          回调地址：<code className="font-medium">/identity/feishu/callback</code>；页面不会展示或保存授权码 code 与 state。
        </p>
      </Card>
    </main>
  );
}
