import type { Asset, Drawer } from "@/lib/types";

export function canMoveAsset(asset: Pick<Asset, "created_by" | "publish_status">, drawer: Pick<Drawer, "capabilities">, userId: string) {
  if (asset.publish_status === "pending_stage1" || asset.publish_status === "pending_stage2") return false;
  return drawer.capabilities.includes("edit_any") || (drawer.capabilities.includes("edit_own") && asset.created_by === userId);
}
