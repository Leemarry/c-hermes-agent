import type { Metadata } from "next";
import { SpaceChatWorkspace } from "@/components/space-chat/SpaceChatWorkspace";
import { SpaceStandaloneShell } from "@/components/collab-tasks/SpaceStandaloneShell";

export const metadata: Metadata = {
  title: "空间轻群聊 · 知识空间",
  description: "绑定协作空间的轻量群聊，支持文字、文件引用、回复、@助手、计划确认卡与报告预览卡。",
};

/** 协作空间轻群聊页（独立深链，不修改 src/app/page.tsx）：与工作台内嵌协作办公页共用同一细页头壳。 */
export default async function SpaceChatPage({
  params,
  searchParams,
}: {
  params: Promise<{ drawerId: string }>;
  searchParams: Promise<{ runId?: string | string[] }>;
}) {
  const { drawerId } = await params;
  const query = await searchParams;
  const runId = Array.isArray(query.runId) ? query.runId[0] : query.runId;
  return (
    <SpaceStandaloneShell drawerId={drawerId} active="chat">
      <SpaceChatWorkspace drawerId={drawerId} initialRunId={runId || null} embedded />
    </SpaceStandaloneShell>
  );
}
