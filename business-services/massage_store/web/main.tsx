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

function App() {
  const [token, setToken] = useState(() => localStorage.getItem("massage_store_token") || "");
  const [tab, setTab] = useState("dashboard");

  useEffect(() => {
    localStorage.setItem("massage_store_token", token);
  }, [token]);

  const active = TABS.find((item) => item.key === tab) ?? TABS[0];
  const ActivePage = pages[tab];

  return (
    <main className="ms-shell">
      <header className="ms-topbar">
        <div className="ms-brand">
          <span className="ms-brand-mark" aria-hidden="true">按</span>
          <div className="min-w-0">
            <h1 className="ms-brand-title">按摩门店管理</h1>
            <p className="ms-brand-sub">独立业务服务 · 设备运维与门店经营</p>
          </div>
        </div>
        <label className="sr-only" htmlFor="ms-token">登录 Token</label>
        <input
          id="ms-token"
          type="password"
          autoComplete="off"
          className="ms-token-input"
          placeholder="粘贴登录 Token"
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
      </header>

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
        {token ? (
          ActivePage ? (
            <ActivePage token={token} />
          ) : (
            <div className="ms-empty">该模块尚未注册。</div>
          )
        ) : (
          <div className="ms-empty">请先在右上角填写登录 Token，然后查看「{active.label}」。</div>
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
