import type { ExternalIdentityLink, FeishuOAuthComplete, FeishuOAuthStart } from "@/lib/types";
import { errorStatus, formatHeartbeat, isForbiddenError, platformLabel } from "./stewardCenterLogic";

export const FEISHU_CALLBACK_PATH = "/identity/feishu/callback";
export const FEISHU_AUTH_HOSTS = ["accounts.feishu.cn", "open.feishu.cn"];
export const FEISHU_DM_PLATFORM = "feishu_dm";

export interface IdentityLinkApi {
  listMyIdentityLinks(token: string): Promise<ExternalIdentityLink[]>;
  startFeishuIdentityLink(token: string): Promise<FeishuOAuthStart>;
  completeFeishuIdentityLink(
    token: string,
    body: FeishuOAuthComplete
  ): Promise<ExternalIdentityLink>;
  unlinkIdentityLink(token: string, id: string): Promise<void>;
}

export interface IdentityLinksOutcome {
  ok: boolean;
  forbidden: boolean;
  error: string | null;
  links: ExternalIdentityLink[];
}

export interface StartConnectOutcome {
  unavailable?: boolean;
  ok: boolean;
  forbidden: boolean;
  error: string | null;
  authorizeUrl: string | null;
  expiresAt: string | null;
}

export interface CompleteConnectOutcome {
  ok: boolean;
  unauthenticated: boolean;
  forbidden: boolean;
  error: string | null;
  link: ExternalIdentityLink | null;
}

export interface UnlinkOutcome {
  ok: boolean;
  forbidden: boolean;
  error: string | null;
}

export type CallbackParams =
  | { ok: true; code: string; state: string }
  | { ok: false; error: string };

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

export function isFeishuAuthorizeUrl(value: string): boolean {
  if (!value) return false;
  try {
    const url = new URL(value);
    return (
      url.protocol === "https:" &&
      FEISHU_AUTH_HOSTS.includes(url.hostname) &&
      url.pathname.startsWith("/")
    );
  } catch {
    return false;
  }
}

export function parseCallbackParams(search: string): CallbackParams {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  if (params.get("error")) {
    return { ok: false, error: "飞书授权已取消或失败，请返回工作台重新发起连接。" };
  }
  const codes = params.getAll("code");
  const states = params.getAll("state");
  if (codes.length !== 1 || states.length !== 1) {
    return { ok: false, error: "缺少或重复的授权参数，请返回工作台重新发起连接。" };
  }
  const code = codes[0].trim();
  const state = states[0].trim();
  if (!code || code.length > 512) {
    return { ok: false, error: "授权码 code 缺失或格式无效，请重新发起连接。" };
  }
  if (state.length < 16 || state.length > 256) {
    return { ok: false, error: "授权状态 state 缺失或格式无效，请重新发起连接。" };
  }
  return { ok: true, code, state };
}

export function connectedFeishuLink(
  links: ExternalIdentityLink[]
): ExternalIdentityLink | null {
  return links.find((link) => link.platform === FEISHU_DM_PLATFORM && !!link.verified_at) || null;
}

export async function loadIdentityLinks(
  apiClient: IdentityLinkApi,
  token: string
): Promise<IdentityLinksOutcome> {
  try {
    const links = await apiClient.listMyIdentityLinks(token);
    return {
      ok: true,
      forbidden: false,
      error: null,
      links: Array.isArray(links) ? links.slice() : [],
    };
  } catch (err) {
    const message = (err as Error)?.message || "加载我的通道身份绑定失败";
    return {
      ok: false,
      forbidden: isForbiddenError(message, errorStatus(err)),
      error: message,
      links: [],
    };
  }
}

export async function startFeishuConnect(
  apiClient: IdentityLinkApi,
  token: string
): Promise<StartConnectOutcome> {
  try {
    const result = await apiClient.startFeishuIdentityLink(token);
    if (!result || !isFeishuAuthorizeUrl(result.authorize_url)) {
      return {
        ok: false,
        forbidden: false,
        error: "后端返回的飞书授权地址不在受信任域名内（*.feishu.cn），已拦截跳转。",
        authorizeUrl: null,
        expiresAt: null,
      };
    }
    return {
      ok: true,
      forbidden: false,
      error: null,
      authorizeUrl: result.authorize_url,
      expiresAt: result.expires_at || null,
    };
  } catch (err) {
    if (errorStatus(err) === 503) {
      return { ok: false, unavailable: true, forbidden: false, error: null, authorizeUrl: null, expiresAt: null };
    }
    const message = (err as Error)?.message || "发起飞书授权失败，请稍后重试";
    return {
      ok: false,
      forbidden: isForbiddenError(message, errorStatus(err)),
      error: message,
      authorizeUrl: null,
      expiresAt: null,
    };
  }
}

export async function completeFeishuCallback(
  apiClient: IdentityLinkApi,
  token: string,
  search: string
): Promise<CompleteConnectOutcome> {
  if (!token) {
    return {
      ok: false,
      unauthenticated: true,
      forbidden: false,
      error: "登录状态已失效，请先登录工作台后再连接飞书。",
      link: null,
    };
  }
  const parsed = parseCallbackParams(search);
  if (!parsed.ok) {
    return {
      ok: false,
      unauthenticated: false,
      forbidden: false,
      error: parsed.error,
      link: null,
    };
  }
  try {
    const link = await apiClient.completeFeishuIdentityLink(token, {
      code: parsed.code,
      state: parsed.state,
    });
    return {
      ok: true,
      unauthenticated: false,
      forbidden: false,
      error: null,
      link,
    };
  } catch (err) {
    const message = (err as Error)?.message || "完成飞书身份绑定失败，请重新发起连接";
    const forbidden = isForbiddenError(message, errorStatus(err));
    return {
      ok: false,
      unauthenticated: forbidden,
      forbidden,
      error: message,
      link: null,
    };
  }
}

export async function unlinkIdentity(
  apiClient: IdentityLinkApi,
  token: string,
  linkId: string
): Promise<UnlinkOutcome> {
  try {
    await apiClient.unlinkIdentityLink(token, linkId);
    return { ok: true, forbidden: false, error: null };
  } catch (err) {
    const message = (err as Error)?.message || "解除外部身份绑定失败";
    return {
      ok: false,
      forbidden: isForbiddenError(message, errorStatus(err)),
      error: message,
    };
  }
}
