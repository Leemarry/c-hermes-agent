import type { ExternalIdentityLink } from "@/lib/types";
import { errorStatus, formatHeartbeat, isForbiddenError, platformLabel } from "./stewardCenterLogic";
export const FEISHU_DM_PLATFORM = "feishu_dm";
export interface IdentityLinkApi {
  listMyIdentityLinks(token: string): Promise<ExternalIdentityLink[]>;
  unlinkIdentityLink(token: string, id: string): Promise<void>;
}
export interface IdentityLinksOutcome { ok: boolean; forbidden: boolean; error: string | null; links: ExternalIdentityLink[]; }
export interface UnlinkOutcome { ok: boolean; forbidden: boolean; error: string | null; }
export function identityPlatformLabel(platform: string): string {
  return platformLabel(platform as ExternalIdentityLink["platform"]);
}
export function maskExternalId(value: string): string {
  const trimmed = (value || "").trim();
  if (trimmed.length <= 10) return trimmed;
  return `${trimmed.slice(0, 6)}…${trimmed.slice(-4)}`;
}
export function formatVerifiedAt(value: string | null): string {
  if (!value) return "未验证（不可用于私聊鉴权）";
  return `已验证 · ${formatHeartbeat(value)}`;
}
export function connectedFeishuLink(links: ExternalIdentityLink[]): ExternalIdentityLink | null {
  return links.find((link) => link.platform === FEISHU_DM_PLATFORM && !!link.verified_at) || null;
}
export async function loadIdentityLinks(apiClient: IdentityLinkApi, token: string): Promise<IdentityLinksOutcome> {
  try {
    const links = await apiClient.listMyIdentityLinks(token);
    return { ok: true, forbidden: false, error: null, links: Array.isArray(links) ? links.slice() : [], };
  } catch (err) {
    const message = (err as Error)?.message || "加载我的通道身份绑定失败";
    return { ok: false, forbidden: isForbiddenError(message, errorStatus(err)), error: message, links: [], };
  }
}
export async function unlinkIdentity(
  apiClient: IdentityLinkApi,
  token: string,
  linkId: string,
): Promise<UnlinkOutcome> {
  try {
    await apiClient.unlinkIdentityLink(token, linkId);
    return { ok: true, forbidden: false, error: null };
  } catch (err) {
    const message = (err as Error)?.message || "解除外部身份绑定失败";
    return { ok: false, forbidden: isForbiddenError(message, errorStatus(err)), error: message, };
  }
}
