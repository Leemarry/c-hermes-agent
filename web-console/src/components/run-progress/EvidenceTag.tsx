"use client";
import React from "react";
import { cn } from "@/components/ui";
import { evidenceTierMeta, type EvidenceTier } from "./runProgressLogic";

const TONE_CLS: Record<EvidenceTier, string> = {
  verified: "bg-emerald-500/12 text-emerald-700",
  derived: "bg-[#0071e3]/10 text-[#0062c4]",
  inferred: "bg-amber-500/14 text-amber-800",
  unknown: "bg-black/[0.055] text-[#6e6e73]",
};

/** 四分级证据标签：原文 / 推导 / 推断 / 未知。文字常显，不靠颜色单独表意。 */
export function EvidenceTag({
  tier,
  className,
  showHint = false,
}: {
  tier: EvidenceTier | string | null | undefined;
  className?: string;
  showHint?: boolean;
}) {
  const meta = evidenceTierMeta(tier);
  return (
    <span
      data-evidence-tier={meta.id}
      title={meta.hint}
      className={cn("inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium", TONE_CLS[meta.id], className)}
    >
      <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-current opacity-70" />
      {meta.label}
      {showHint && <span className="font-normal opacity-80">· {meta.hint}</span>}
    </span>
  );
}
