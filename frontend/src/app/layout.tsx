import type { Metadata } from "next";
import "./globals.css";
import { ToastProvider } from "@/components/ui";
export const metadata: Metadata = {
title: "企业抽屉式知识协同中枢 | Drawer & LLM Wiki Hub",
description: "白盒文件柜、可组合协同抽屉、最源头血缘溯源与 Web 授权 AI 协同中枢",
};
export default function RootLayout({ children }: { children: React.ReactNode }) {
return (
<html lang="zh-CN">
<body className="min-h-screen antialiased"><ToastProvider>{children}</ToastProvider></body>
</html>
);
}