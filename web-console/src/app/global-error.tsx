"use client";
export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="zh-CN">
      <body style={{ margin: 0, background: "#fafafa", color: "#1d1d1f", fontFamily: "system-ui, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif" }}>
        <div style={{ minHeight: "100vh", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 14, padding: "0 24px", textAlign: "center", }} >
          <span aria-hidden="true" style={{ display: "flex", width: 44, height: 44, alignItems: "center", justifyContent: "center", borderRadius: 16, background: "rgba(0,0,0,.055)", fontWeight: 700, }} >
            !
          </span>
          <h1 style={{ margin: 0, fontSize: 20, letterSpacing: "-0.02em" }}>工作台暂时无法加载</h1>
          <p style={{ margin: 0, maxWidth: 420, fontSize: 13, lineHeight: 1.7, color: "#6e6e73" }}> 应用根组件遇到异常。你的数据没有丢失，请点击重新加载；如果问题持续存在，请联系企业管理员。 </p>
          {error?.digest && <p style={{ margin: 0, fontSize: 11, color: "#86868b" }}>错误编号：{error.digest}</p>}
          <div style={{ display: "flex", gap: 8, marginTop: 6 }}>
            <button type="button" onClick={reset} style={{ height: 36, padding: "0 18px", borderRadius: 999, border: 0, background: "#0071e3", color: "#fff", fontSize: 13, fontWeight: 600, cursor: "pointer", }} >
              重新加载
            </button>
            <a href="/" style={{ display: "inline-flex", alignItems: "center", height: 36, padding: "0 18px", borderRadius: 999, border: "1px solid rgba(0,0,0,.09)", background: "#fff", color: "#1d1d1f", fontSize: 13, textDecoration: "none", }} >
              返回首页
            </a>
          </div>
        </div>
      </body>
    </html>
  );
}
