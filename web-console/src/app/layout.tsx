import type { Metadata } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/ui";
export const metadata: Metadata = {
  title: "知识抽屉 · 团队工作台",
  description: "整理团队资料，查找文件和历史版本，与同事协作。",
};
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen antialiased">
        <ToastProvider>{children}</ToastProvider>
      </body>
    </html>
  );
}
