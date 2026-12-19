"use client";
import React, { useEffect, useState } from "react";
import { BookOpen, Bot, CheckCircle2, FileText, MessageSquare, ShieldCheck, Sparkles, Users } from "lucide-react";
import { Badge, Button, Card, EmptyState, Skeleton, cn } from "@/components/ui";
import { api } from "@/lib/api";
import type { AgentHubItem } from "@/lib/types";
import { rolePreset } from "@/components/agentHubLogic";

interface ChatPanelProps {
  token?: string;
  agents?: AgentHubItem[];
  loading?: boolean;
  onGoAssistants?: () => void;
}

const QUICK_PROMPTS = [
  "帮我总结最近更新的资料",
  "在知识库中查一下报销标准",
  "有哪些待我审批的事项？",
];

export function ChatPanel({ token, agents: agentsProp, loading: loadingProp = false, onGoAssistants }: ChatPanelProps) {
  const [agents, setAgents] = useState<AgentHubItem[]>(agentsProp || []);
  const [loading, setLoading] = useState(loadingProp);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(agentsProp?.[0]?.id || null);

  useEffect(() => {
    if (agentsProp) {
      setAgents(agentsProp);
      setSelectedId((current) => (agentsProp.some((agent) => agent.id === current) ? current : agentsProp[0]?.id || null));
      setLoading(loadingProp);
      return;
    }
    if (!token) {
      setLoading(false);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .listAgentHub(token)
      .then((rows) => {
        if (cancelled) return;
        setAgents(rows);
        setSelectedId((current) => (rows.some((agent) => agent.id === current) ? current : rows[0]?.id || null));
      })
      .catch((err) => {
        if (!cancelled) setError((err as Error).message || "加载助手列表失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, agentsProp, loadingProp]);

  const selected = agents.find((agent) => agent.id === selectedId) || agents[0] || null;
  const selectedRole = selected?.persona?.role_preset || "default";

  return (
    <div className="ui-fade-in space-y-5">
      <Card className="p-5">
        <div className="f fw is jb gap-3">
          <div>
            <h2 className="f ic g2 text-lg f7 c9">
              <MessageSquare className="h-5 w-5 cb" /> 对话
            </h2>
            <p className="m1 tm c6">
              与你的专属助手对话，回答将附带抽屉、LLM Wiki 与原始文件的引用溯源卡片。
            </p>
          </div>
          <Badge tone="amber">待接入</Badge>
        </div>
        <div role="status" className="mt-4 r3 b border-amber-200 ba50 p-3 tm text-amber-900">
          <div className="f ic g2 f6">
            <BookOpen className="hx wx s0" /> 站内单聊接口待接入
          </div>
          <p className="m1 tx">
            当前版本仅保留「对话」入口、助手列表与引用溯源版式，不会发送消息，也不会伪造 AI 回复；单聊接口完成接入后将在这里直接启用。
          </p>
        </div>
      </Card>

      <div className="gd gc gap-5 lg:grid-cols-[280px_minmax(0,1fr)]">
        <Card className="p-4">
          <div className="f ic jb gap-2">
            <h3 className="f6 c9">我的助手</h3>
            <Badge tone="gray">{agents.length} 个</Badge>
          </div>
          <div className="mt-3 space-y-2">
            {loading ? (
              <>
                <Skeleton className="h-12 wf r2" />
                <Skeleton className="h-12 wf r2" />
              </>
            ) : error ? (
              <div role="alert" className="r2 br50 p-3 tx text-red-700">{error}</div>
            ) : agents.length === 0 ? (
              <div className="space-y-3 py-4 tcc">
                <p className="tx c5">还没有可用助手</p>
                {onGoAssistants && (
                  <Button size="sm" onClick={onGoAssistants} icon={<Bot className="hx wx" />}>
                    去「我的助手」新建
                  </Button>
                )}
              </div>
            ) : (
              agents.map((agent) => {
                const active = selected?.id === agent.id;
                const preset = rolePreset(agent.persona?.role_preset || "default");
                return (
                  <button
                    key={agent.id}
                    type="button"
                    aria-pressed={active}
                    onClick={() => setSelectedId(agent.id)}
                    className={cn(
                      "f wf ic g3 r3 b p3 tl ta d1",
                      active ? "border-blue-300 bg-blue-50" : "b2 hover:border-blue-200 hbb"
                    )}
                  >
                    <span className="f h-9 w-9 s0 ic jc r2 bg-slate-900 tx cw">
                      <Bot className="hx wx" />
                    </span>
                    <span className="min-w-0 f1">
                      <span className="block truncate f6 c9">{agent.name}</span>
                      <span className="mt-0.5 block tx c5">{preset.label}</span>
                    </span>
                  </button>
                );
              })
            )}
          </div>
          <div className="mt-4 border-t b1 pt-3">
            <button
              type="button"
              disabled
              title="Agent 群聊为二期预留能力，当前版本暂不开放"
              className="f wf ic g2 r2 b border-dashed b2 p3 tl tx c4 disabled:opacity-70"
            >
              <Users className="hx wx" /> Agent 群聊 <Badge tone="gray">二期预留</Badge>
            </button>
          </div>
        </Card>

        <div className="space-y-4">
          <Card className="flex min-h-[360px] flex-col p-5">
            <div className="f ic jb gap-2 border-b b1 pb-3">
              <div className="f ic g2">
                <span className="f h-8 w-8 ic jc r2 bg-blue-600 tx cw"><Sparkles className="hx wx" /></span>
                <div>
                  <div className="f6 c9">{selected ? selected.name : "站内单聊"}</div>
                  <div className="tx c5">
                    {selected ? `${rolePreset(selectedRole).label} · 站内单聊待接入` : "选择助手后开始（待接入）"}
                  </div>
                </div>
              </div>
              <Badge tone="gray">待接入</Badge>
            </div>

            {selected ? (
              <div className="f flex-1 flex-col ic jc gap-3 py-10 tcc">
                <MessageSquare className="h-8 w-8 c4" />
                <p className="f6 c7">已选择【{selected.name}】</p>
                <p className="tx c5">
                  对话后端接口待接入，本页不会发送消息或展示假回复。接入后将在此展示带引用的对话内容。
                </p>
              </div>
            ) : (
              <EmptyState icon={MessageSquare}>
                {loading ? "正在读取助手…" : "暂无可用助手，前往「我的助手」新建后即可在这里对话"}
              </EmptyState>
            )}

            <div className="mt-4 border-t b1 pt-4">
              <div className="mb-2 tx f6 c5">快捷提问（待接入后可用）</div>
              <div className="f fw g2">
                {QUICK_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    disabled
                    title="站内单聊接口待接入"
                    className="rf b b2 s50 p3 py-1 tx c5 disabled:opacity-70"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
              <div className="mt-3 f fw g2">
                <input
                  disabled
                  aria-label="站内单聊输入框（待接入）"
                  placeholder="站内单聊待接入，暂不可发送消息"
                  className="ui-input f1"
                />
                <Button disabled>发送</Button>
              </div>
            </div>
          </Card>

          <Card className="p-4">
            <h3 className="f ic g2 tm f6 c9">
              <FileText className="hx wx cb" /> 引用溯源卡片（待接入）
            </h3>
            <p className="m1 tx c5">
              对话接入后，每条回答都会展示命中的抽屉、Wiki 知识页与最源头文件指纹，便于白盒核对来源。
            </p>
            <div className="mt-3 gd gc gap-2 sm:grid-cols-3">
              {["抽屉来源", "Wiki 引用", "原始上传人"].map((label) => (
                <div key={label} className="f ic g2 r2 b border-dashed b2 p3 tx c4">
                  <ShieldCheck className="hx wx" /> {label}
                </div>
              ))}
            </div>
            <div className="mt-3 f ic g2 tx c5">
              <CheckCircle2 className="hx wx text-emerald-500" /> 当前为明确占位状态，不会产生任何伪造成功记录。
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
