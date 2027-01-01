import type { Metadata } from "next";
import { CollabTasksWorkspace } from "@/components/collab-tasks/CollabTasksWorkspace";

export const metadata: Metadata = {
  title: "协作任务 · 知识空间",
  description: "用看板、连线图和列表推进协作目标，AI 的计划变更先对比再确认。",
};

/**
 * 协作空间任务页（独立子路由，不往 src/app/page.tsx 堆代码）：
 * /spaces/{drawerId}/tasks 进入三视图工作区，数据全部来自真实 Kernel 接口（不再有演示数据开关）。
 */
export default async function CollabTasksPage({ params }: { params: Promise<{ drawerId: string }> }) {
  const { drawerId } = await params;
  return <CollabTasksWorkspace drawerId={drawerId} />;
}
