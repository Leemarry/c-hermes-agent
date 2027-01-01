import type { Metadata } from "next";
import { CollabTasksWorkspace } from "@/components/collab-tasks/CollabTasksWorkspace";
import { SpaceStandaloneShell } from "@/components/collab-tasks/SpaceStandaloneShell";

export const metadata: Metadata = {
  title: "协作任务 · 知识空间",
  description: "用看板、连线图和列表推进协作目标，AI 的计划变更先对比再确认。",
};

/**
 * 协作空间任务页（独立深链，不往 src/app/page.tsx 堆代码）：
 * 与工作台内嵌协作办公页共用同一套细页头和内嵌任务工作区，数据全部来自真实 Kernel 接口。
 */
export default async function CollabTasksPage({ params }: { params: Promise<{ drawerId: string }> }) {
  const { drawerId } = await params;
  return (
    <SpaceStandaloneShell drawerId={drawerId} active="tasks">
      <CollabTasksWorkspace drawerId={drawerId} embedded />
    </SpaceStandaloneShell>
  );
}
