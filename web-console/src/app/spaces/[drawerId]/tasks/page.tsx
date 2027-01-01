import type { Metadata } from "next";
import { CollabTasksWorkspace } from "@/components/collab-tasks/CollabTasksWorkspace";

export const metadata: Metadata = {
  title: "协作任务 · 知识抽屉",
  description: "用看板、连线图和列表推进协作目标，AI 的计划变更先对比再确认。",
};

/**
 * 协作空间任务页（独立子路由，不往 src/app/page.tsx 堆代码）：
 * /spaces/{drawerId}/tasks 进入三视图工作区；离线验收可加 ?mock=1 使用演示数据。
 */
export default async function CollabTasksPage({
  params,
  searchParams,
}: {
  params: Promise<{ drawerId: string }>;
  searchParams: Promise<{ mock?: string | string[] }>;
}) {
  const { drawerId } = await params;
  const query = await searchParams;
  const mockValue = Array.isArray(query.mock) ? query.mock[0] : query.mock;
  return <CollabTasksWorkspace drawerId={drawerId} mock={mockValue === "1"} />;
}
