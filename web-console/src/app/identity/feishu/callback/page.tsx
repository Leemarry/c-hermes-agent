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
        <div className="f ic g2 f6 c9">
          <Link2 className="hx wx cb" /> 飞书身份绑定
        </div>

        {phase === "loading" && (
          <div role="status" className="m4 f ic g3">
            <Spinner className="hx wx cb" />
            <div>
              <h1 className="f7 c9">正在校验飞书授权并绑定身份…</h1>
              <p className="m1 tm c6">授权码仅使用一次，请勿关闭或刷新页面。</p>
            </div>
          </div>
        )}

        {phase === "success" && link && (
          <div role="status" className="m4">
            <div className="f ic g2">
              <CheckCircle2 className="hx wx text-emerald-600" />
              <h1 className="f7 text-emerald-700">飞书身份绑定成功</h1>
            </div>
            <div className="m3 f fw ic g2 r2 b b2 p-3">
              <Badge tone="sky">{identityPlatformLabel(link.platform)}</Badge>
              <code className="rd s1 p1 t1 c6">{maskExternalId(link.external_user_id)}</code>
              <Badge tone="green">已验证</Badge>
              <span className="t1 c5">{formatVerifiedAt(link.verified_at)}</span>
            </div>
            <p className="m2 tm c6">
              返回工作台后可在「AI Agent 开放连接与 Web 显式授权台 → 我的通道身份绑定」查看或解除绑定；外部身份 ID
              已脱敏展示。
            </p>
            <div className="m4">
              <a href="/" className={btnClass("primary", "md")}>
                返回工作台
              </a>
            </div>
          </div>
        )}

        {(phase === "error" || phase === "unauthenticated") && (
          <div role="alert" className="m4">
            <div className="f ic g2">
              <AlertCircle className="hx wx text-red-600" />
              <h1 className="f7 text-red-700">
                {phase === "unauthenticated" ? "需要先登录工作台" : "飞书身份绑定失败"}
              </h1>
            </div>
            <p className="m2 tm c6">{message}</p>
            <p className="m1 tx c5">
              {phase === "unauthenticated"
                ? "请返回工作台登录后，在「AI 授权与推送台」重新点击「一键连接我的飞书」。"
                : "授权码有效期很短且只能使用一次，请返回工作台重新发起连接。"}
            </p>
            <div className="m4">
              <a href="/" className={btnClass("outline", "md")}>
                返回工作台
              </a>
            </div>
          </div>
        )}

        <p className="m2 tx c5">
          回调地址：<code className="fm">/identity/feishu/callback</code>；页面不会展示或保存授权码 code 与 state。
        </p>
      </Card>
    </main>
  );
}
