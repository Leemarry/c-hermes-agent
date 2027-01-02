"use client";
import React from "react";
import { CloseButton, Button, Modal } from "@/components/ui";
import type {
  CollabFlowTemplate, CollabGoal, CollabTask, CollabUserOption,
  FlowTemplateApplyPayload, GoalCreatePayload, GoalGraph, GoalStatus, GoalUpdatePayload,
  TaskCreatePayload, TaskDeliverableSubmitPayload, TaskOutputFormat, TaskReviewAction, TaskUpdatePayload,
} from "@/lib/collab-tasks-api";
import type { HarnessRunSummary } from "@/lib/space-chat-api";
import { AiBreakdownModal } from "./AiBreakdownModal";
import { ManageTemplatesModal, SaveAsTemplateModal } from "./FlowTemplatePanel";
import { CreateGoalModal, CreateTaskModal, EditGoalModal, type SkillOption } from "./TaskCreateModals";
import { TaskDetailModal } from "./TaskDetailModal";

export type WorkspaceModal = "none" | "goal" | "task" | "editGoal" | "archive" | "breakdown" | "saveTemplate" | "manageTemplates";

export function CollabWorkspaceModals({
  modal, setModal, goal, detailTask, tasks, edges, users, pickableUsers, nonMemberIds, skills,
  templates, unlockedIds, hasEditCapability, effectiveCanEdit, runByTaskId,
  onCloseDetail, onUpdate, onDelete, onAddEdge, onDeleteEdge,
  onTriggerAiRun, onCancelAiRun, onSubmitDeliverable, onReviewTask, onPreviewDeliverable,
  onCreateGoal, onCreateTask, onSaveGoal, onStartBreakdown,
  onSaveAsTemplate, onApplyTemplate, onDeleteTemplate, onArchiveGoal,
}: {
  modal: WorkspaceModal;
  setModal: (m: WorkspaceModal) => void;
  goal: CollabGoal | null;
  detailTask: CollabTask | null;
  tasks: CollabTask[];
  edges: GoalGraph["edges"];
  users: CollabUserOption[];
  pickableUsers: CollabUserOption[];
  nonMemberIds: Set<string>;
  skills: SkillOption[];
  templates: CollabFlowTemplate[];
  unlockedIds: string[];
  hasEditCapability: boolean;
  effectiveCanEdit: boolean;
  runByTaskId: Map<string, HarnessRunSummary>;
  onCloseDetail: () => void;
  onUpdate: (taskId: string, payload: TaskUpdatePayload) => Promise<boolean>;
  onDelete: (taskId: string) => Promise<boolean>;
  onAddEdge: (fromTaskId: string, toTaskId: string) => Promise<boolean>;
  onDeleteEdge: (edgeId: string) => Promise<boolean>;
  onTriggerAiRun: (taskId: string, outputFormat?: TaskOutputFormat) => Promise<boolean>;
  onCancelAiRun: (runId: string) => Promise<boolean>;
  onSubmitDeliverable: (taskId: string, payload: TaskDeliverableSubmitPayload) => Promise<boolean>;
  onReviewTask: (taskId: string, action: TaskReviewAction, note?: string) => Promise<boolean>;
  onPreviewDeliverable: (assetId: string, title?: string | null) => void;
  onCreateGoal: (payload: GoalCreatePayload) => Promise<boolean>;
  onCreateTask: (payload: TaskCreatePayload) => Promise<boolean>;
  onSaveGoal: (payload: GoalUpdatePayload) => Promise<boolean>;
  onStartBreakdown: (instruction: string) => Promise<boolean>;
  onSaveAsTemplate: (name: string, note: string) => Promise<boolean>;
  onApplyTemplate: (templateId: string, payload: FlowTemplateApplyPayload) => Promise<boolean>;
  onDeleteTemplate: (templateId: string) => Promise<boolean>;
  onArchiveGoal: (status: GoalStatus) => void;
}) {
  return (
    <>
      {detailTask && (
        <TaskDetailModal
          key={detailTask.id}
          task={detailTask}
          tasks={tasks}
          edges={edges}
          users={users}
          skills={skills}
          unlocked={unlockedIds.includes(detailTask.id)}
          canEdit={effectiveCanEdit}
          activeRun={runByTaskId.get(detailTask.id) ?? null}
          onClose={onCloseDetail}
          onUpdate={onUpdate}
          onDelete={onDelete}
          onAddEdge={onAddEdge}
          onDeleteEdge={onDeleteEdge}
          onTriggerAiRun={onTriggerAiRun}
          onCancelAiRun={onCancelAiRun}
          onSubmitDeliverable={onSubmitDeliverable}
          onReviewTask={onReviewTask}
          onPreviewDeliverable={onPreviewDeliverable}
        />
      )}
      {modal === "goal" && hasEditCapability && <CreateGoalModal onClose={() => setModal("none")} onCreate={onCreateGoal} />}
      {modal === "task" && goal && effectiveCanEdit && <CreateTaskModal users={pickableUsers} nonMemberIds={nonMemberIds} skills={skills} onClose={() => setModal("none")} onCreate={onCreateTask} />}
      {modal === "editGoal" && goal && effectiveCanEdit && <EditGoalModal key={goal.id} goal={goal} users={users} onClose={() => setModal("none")} onSave={onSaveGoal} />}
      {modal === "breakdown" && goal && effectiveCanEdit && <AiBreakdownModal goalTitle={goal.title} onClose={() => setModal("none")} onStart={onStartBreakdown} />}
      {modal === "saveTemplate" && goal && hasEditCapability && (
        <SaveAsTemplateModal goalTitle={goal.title} templateCount={templates.length} onClose={() => setModal("none")} onSave={onSaveAsTemplate} />
      )}
      {modal === "manageTemplates" && hasEditCapability && (
        <ManageTemplatesModal templates={templates} canEdit={hasEditCapability} onClose={() => setModal("none")} onApply={onApplyTemplate} onDelete={onDeleteTemplate} />
      )}
      {modal === "archive" && goal && hasEditCapability && (
        <Modal label="确认归档目标" className="max-w-md p-5" onClose={() => setModal("none")}>
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-base font-semibold text-[var(--ink-primary)]">归档目标「{goal.title}」？</h3>
            <CloseButton onClick={() => setModal("none")} />
          </div>
          <p className="mt-2 text-[13px] leading-6 text-[var(--ink-secondary)]">归档后目标和任务会变成只读：不能再新建、编辑、删除任务，也不能处理提案或让 AI 拆解；随时可以恢复。</p>
          <div className="mt-4 flex items-center justify-end gap-2">
            <Button variant="ghost" size="sm" onClick={() => setModal("none")}>取消</Button>
            <Button variant="danger" size="sm" onClick={() => { setModal("none"); onArchiveGoal("archived"); }}>确认归档</Button>
          </div>
        </Modal>
      )}
    </>
  );
}
