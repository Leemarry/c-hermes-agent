"use client";
import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { GovernanceHistoryItem, InsightRun } from "@/lib/types";
/** 动态 / 点子共用的现有真实数据源：主动洞察巡检结果 + 治理 / Wiki 候选历史（接口失败时静默降级为空列表）。 */
export function useWorkspaceFeedExtras(token: string, refreshKey: number) {
  const [insightRuns, setInsightRuns] = useState<InsightRun[]>([]);
  const [governance, setGovernance] = useState<GovernanceHistoryItem[]>([]);
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    setLoading(true);
    Promise.allSettled([api.listInsightRuns(token, { limit: 12 }), api.listGovernanceHistory(token, 16)])
      .then(([insightRes, govRes]) => {
        if (cancelled) return;
        if (insightRes.status === "fulfilled") {
          const value = insightRes.value;
          setInsightRuns(Array.isArray(value?.items) ? value.items : Array.isArray(value?.runs) ? value.runs : []);
        }
        if (govRes.status === "fulfilled" && Array.isArray(govRes.value)) {
          setGovernance(govRes.value);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token, refreshKey]);
  return { insightRuns, governance, loading };
}
