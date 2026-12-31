import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { pages } from "./index";
import "./app.css";

const TABS: { key: string; label: string }[] = [
  { key: "dashboard", label: "经营概览" },
  { key: "devices", label: "设备台账" },
  { key: "tickets", label: "报修工单" },
  { key: "inspections", label: "巡检记录" },
  { key: "therapists", label: "技师档案" },
];

function App() {
  const [token, setToken] = useState(() => localStorage.getItem("massage_store_token") || "");
  const [tab, setTab] = useState("dashboard");
  useEffect(() => {
    localStorage.setItem("massage_store_token", token);
  }, [token]);
  const ActivePage = pages[tab];
  return (
    <main className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
      <header className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">按摩门店管理</h1>
        <input
          className="w-72 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          placeholder="粘贴登录 Token"
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
      </header>
      <nav className="flex flex-wrap gap-2">
        {TABS.map((item) => (
          <button
            key={item.key}
            className={`rounded-lg px-3 py-2 text-sm ${
              tab === item.key ? "bg-slate-900 text-white" : "bg-white text-slate-700 shadow-sm"
            }`}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </button>
        ))}
      </nav>
      {token ? (
        ActivePage ? (
          <ActivePage token={token} />
        ) : null
      ) : (
        <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">
          请先填写登录 Token。
        </div>
      )}
    </main>
  );
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
