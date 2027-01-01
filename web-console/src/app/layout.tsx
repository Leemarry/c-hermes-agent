import type { Metadata } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/ui";
export const metadata: Metadata = { title: "知识空间 · 团队工作台", description: "整理团队资料，查找文件和历史版本，与同事协作。", applicationName: "知识空间", manifest: "/manifest.webmanifest", };
export const viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#ffffff" };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen antialiased">
        <ToastProvider>{children}</ToastProvider>
        <script src="/sw-register.js" defer />
      </body>
    </html>
  );
}
