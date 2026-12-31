import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { pages } from "./index";
import "./app.css";

const TABS: { key: string; label: string; hint: string }[] = [
  { key: "dashboard", label: "经营概览", hint: "门店、设备与巡检汇总" },
  { key: "devices", label: "设备台账", hint: "门店设备状态与档案" },
  { key: "tickets", label: "报修工单", hint: "故障报修与处理进度" },
  { key: "inspections", label: "巡检记录", hint: "开店、闭店巡检明细" },
  { key: "therapists", label: "技师档案", hint: "技师信息与排班" },
];

function readInitialToken(): string {
  if (typeof window === "undefined") return "";
  const hash = window.location.hash || "";
  if (hash.startsWith("#token=")) {
    const hashToken = decodeURIComponent(hash.slice(7).split("&")[0] || "").trim();
    window.history.replaceState(null, "", window.location.pathname + window.location.search);
    if (hashToken) {
      localStorage.setItem("massage_store_token", hashToken);
      return hashToken;
    }
  }
  return (localStorage.getItem("dh_jwt") || localStorage.getItem("massage_store_token") || "").trim();
}

function detectEmbedded(): boolean {
  if (typeof window === "undefined") return false;
  if (new URLSearchParams(window.location.search).get("embed") === "1") return true;
  try {
    return window.self !== window.top;
  } catch {
    return true;
  }
}

function App() {
  const [token, setToken] = useState(readInitialToken);
  const [manualToken, setManualToken] = useState("");
  const [authExpired, setAuthExpired] = useState(false);
  const [tab, setTab] = useState("dashboard");
  const isEmbed = detectEmbedded();

  useEffect(() => {
    const syncToken = () => {
      const next = (localStorage.getItem("dh_jwt") || localStorage.getItem("massage_store_token") || "").trim();
      setToken(next);
      setAuthExpired(false);
    };
    const handleExpired = () => setAuthExpired(true);
    window.addEventListener("storage", syncToken);
    window.addEventListener("ms:auth-expired", handleExpired);
    return () => {
      window.removeEventListener("storage", syncToken);
      window.removeEventListener("ms:auth-expired", handleExpired);
    };
  }, []);

  const applyManualToken = () => {
    const next = manualToken.trim();
    if (!next) return;
    localStorage.setItem("massage_store_token", next);
    setToken(next);
    setAuthExpired(false);
  };

  const active = TABS.find((item) => item.key === tab) ?? TABS[0];
  const ActivePage = pages[tab];

  return (
    <main className={`ms-shell ${isEmbed ? "ms-shell-embed" : ""}`}>
      {!isEmbed && (
        <header className="ms-topbar">
          <div className="ms-brand">
            <span className="ms-brand-mark" aria-hidden="true">按</span>
            <div className="min-w-0">
              <h1 className="ms-brand-title">按摩门店管理</h1>
              <p className="ms-brand-sub">独立业务服务 · 设备运维与门店经营</p>
            </div>
          </div>
          <a href="/" className="ms-back-link">返回工作台</a>
        </header>
      )}

      <nav className="ms-tabs" aria-label="业务模块">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            aria-current={tab === item.key ? "page" : undefined}
            className={`ms-tab ${tab === item.key ? "ms-tab-active" : ""}`}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </button>
        ))}
      </nav>

      <section className="ms-content" aria-label={active.label}>
        {token && !authExpired ? (
          ActivePage ? (
            <ActivePage token={token} />
          ) : (
            <div className="ms-empty">该模块尚未注册。</div>
          )
        ) : (
          <div className="ms-empty space-y-3">
            <p>{authExpired ? "登录已过期，请返回工作台重新登录。" : "请先在工作台登录，再查看「" + active.label + "」。"}</p>
            {!isEmbed && (
              <div className="flex flex-col items-center gap-2">
                <a href="/" className="ms-back-link">返回工作台登录</a>
                <details className="text-xs text-[var(--ms-muted)]">
                  <summary className="cursor-pointer">调试模式：手动填写 Token</summary>
                  <div className="mt-2 flex items-center gap-2">
                    <label className="sr-only" htmlFor="ms-token">登录 Token</label>
                    <input
                      id="ms-token"
                      type="password"
                      autoComplete="off"
                      className="ms-token-input"
                      placeholder="粘贴登录 Token"
                      value={manualToken}
                      onChange={(event) => setManualToken(event.target.value)}
                    />
                    <button type="button" className="ms-tab ms-tab-active" onClick={applyManualToken}>确认</button>
                  </div>
                </details>
              </div>
            )}
          </div>
        )}
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
