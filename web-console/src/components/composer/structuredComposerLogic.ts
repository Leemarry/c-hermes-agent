/**
 * 聊天输入框结构化 Mention / Command 纯逻辑：
 * - 触发识别（@ 提及 / 斜杠命令，只在行首或空白后的触发符生效）
 * - 候选过滤与分组排序
 * - 结构化片段（普通文本 + 不可拆 Token）到发送数据 / 可读正文的序列化
 * - 默认斜杠命令（统一超级输入框与协作空间群聊共用）
 *
 * 触发 AI 只认这里产出的结构化数据，不靠正文正则猜。
 */

export type ComposerTrigger = "@" | "/";
export type ComposerTokenKind = "assistant" | "member" | "file" | "skill" | "command";

export interface ComposerCandidate {
  id: string;
  trigger: ComposerTrigger;
  kind: ComposerTokenKind;
  label: string;
  description?: string;
  keywords?: readonly string[];
  /** 仅斜杠命令/技能：选中后是否明确唤起 AI；缺省 true。 */
  invokesAssistant?: boolean;
  /** 发给 Harness 的补充指令：只进入模型 prompt，不进入消息正文展示。 */
  instruction?: string;
}

export interface ComposerTokenSummary {
  id: string;
  kind: ComposerTokenKind;
  label: string;
  trigger: ComposerTrigger;
  invokesAssistant?: boolean;
}

export interface ComposerTextPart {
  type: "text";
  text: string;
}
export interface ComposerTokenPart {
  type: "token";
  token: ComposerTokenSummary;
}
export type ComposerSerializedPart = ComposerTextPart | ComposerTokenPart;

export interface ComposerInputValue {
  /** 可读正文：Token 以 `@标签` / `/标签` 回写，用于消息展示与后端 content_text。 */
  text: string;
  /** 结构化 @ 提及（助手 / 成员 / 文件）。 */
  mentions: ComposerTokenSummary[];
  /** 结构化 / 命令或技能。 */
  commands: ComposerTokenSummary[];
  /** 是否选中了 @助手 这个结构化 Token。 */
  assistantMentioned: boolean;
  /** 是否应唤起 AI：@助手 或 任意默认唤起 AI 的斜杠命令/技能。 */
  invokesAssistant: boolean;
}

export const EMPTY_COMPOSER_VALUE: ComposerInputValue = Object.freeze({
  text: "",
  mentions: Object.freeze([]) as unknown as ComposerTokenSummary[],
  commands: Object.freeze([]) as unknown as ComposerTokenSummary[],
  assistantMentioned: false,
  invokesAssistant: false,
});

export interface TriggerQuery {
  trigger: ComposerTrigger;
  query: string;
  /** 触发符在“光标前文本”中的起始下标（含在寻找替换范围时使用）。 */
  start: number;
  end: number;
}

const MAX_TRIGGER_QUERY = 40;
const TRIGGER_BEFORE_CARET = /(^|[\s\u00a0])([@/])([^\s@/]{0,40})$/;

/**
 * 从光标前的文本里找正在输入的触发词：
 * - `@` 或 `/` 必须位于文本开头或空白之后（邮箱 a@b、链接 http:// 都不会误触发）
 * - 触发符后到光标之间不能有空白，也不能再出现触发符
 */
export function findTriggerBeforeCaret(beforeText: string): TriggerQuery | null {
  if (!beforeText) return null;
  const match = TRIGGER_BEFORE_CARET.exec(beforeText);
  if (!match) return null;
  const trigger = match[2] as ComposerTrigger;
  const query = match[3] || "";
  if (query.length > MAX_TRIGGER_QUERY) return null;
  const start = match.index + match[1].length;
  return { trigger, query, start, end: beforeText.length };
}

const KIND_ORDER: Record<ComposerTokenKind, number> = {
  assistant: 0,
  member: 1,
  file: 2,
  command: 3,
  skill: 4,
};

export function candidateKey(candidate: Pick<ComposerCandidate, "trigger" | "kind" | "id">): string {
  return `${candidate.trigger}:${candidate.kind}:${candidate.id}`;
}

/** 过滤并排序候选：标签前缀命中优先，其次包含命中，再其次描述 / 关键词命中。 */
export function filterCandidates(
  candidates: readonly ComposerCandidate[],
  trigger: ComposerTrigger,
  query: string,
  limit = 9,
): ComposerCandidate[] {
  const needle = (query || "").trim().toLowerCase();
  const scored: Array<{ candidate: ComposerCandidate; score: number; index: number }> = [];
  for (let index = 0; index < candidates.length; index += 1) {
    const candidate = candidates[index];
    if (!candidate || candidate.trigger !== trigger) continue;
    const label = (candidate.label || "").toLowerCase();
    if (!needle) {
      scored.push({ candidate, score: 1, index });
      continue;
    }
    let score = 0;
    if (label.startsWith(needle)) score = 4;
    else if (label.includes(needle)) score = 3;
    else if ((candidate.id || "").toLowerCase().includes(needle)) score = 2;
    else if ((candidate.description || "").toLowerCase().includes(needle)) score = 1;
    else if ((candidate.keywords || []).some((keyword) => String(keyword).toLowerCase().includes(needle))) score = 1;
    if (score > 0) scored.push({ candidate, score, index });
  }
  scored.sort((left, right) => {
    if (right.score !== left.score) return right.score - left.score;
    const order = (KIND_ORDER[left.candidate.kind] ?? 9) - (KIND_ORDER[right.candidate.kind] ?? 9);
    if (order !== 0) return order;
    return left.index - right.index;
  });
  return scored.slice(0, Math.max(0, limit)).map((entry) => entry.candidate);
}

export function kindLabel(kind: ComposerTokenKind): string {
  switch (kind) {
    case "assistant":
      return "助手";
    case "member":
      return "成员";
    case "file":
      return "文件";
    case "skill":
      return "技能";
    default:
      return "命令";
  }
}

function normalizeToken(token: ComposerTokenSummary): ComposerTokenSummary {
  const trigger: ComposerTrigger = token.trigger === "/" ? "/" : "@";
  const kind: ComposerTokenKind = ["assistant", "member", "file", "skill", "command"].includes(token.kind)
    ? token.kind
    : trigger === "/"
      ? "command"
      : "member";
  const summary: ComposerTokenSummary = {
    id: String(token.id || "").slice(0, 160),
    kind,
    label: String(token.label || "").slice(0, 160),
    trigger,
  };
  if (trigger === "/" && token.invokesAssistant === false) summary.invokesAssistant = false;
  return summary;
}

/** 把编辑器里的文本片段与 Token 片段组装为统一发送值。 */
export function buildComposerValue(parts: readonly ComposerSerializedPart[]): ComposerInputValue {
  let text = "";
  const mentions: ComposerTokenSummary[] = [];
  const commands: ComposerTokenSummary[] = [];
  const seen = new Set<string>();
  for (const part of parts) {
    if (!part) continue;
    if (part.type === "text") {
      text += part.text || "";
      continue;
    }
    const token = normalizeToken(part.token);
    text += `${token.trigger}${token.label}`;
    const key = candidateKey(token);
    if (seen.has(key)) continue;
    seen.add(key);
    if (token.trigger === "@") mentions.push(token);
    else commands.push(token);
  }
  const assistantMentioned = mentions.some((token) => token.kind === "assistant");
  const invokesAssistant = assistantMentioned || commands.some((token) => token.invokesAssistant !== false);
  return { text, mentions, commands, assistantMentioned, invokesAssistant };
}

/** 外部传入纯文本（如受控值清空 / 语音追加）时，构造对应的无 Token 值。 */
export function valueFromPlainText(text: string): ComposerInputValue {
  const plain = String(text || "").replace(/\r\n?/g, "\n");
  return { text: plain, mentions: [], commands: [], assistantMentioned: false, invokesAssistant: false };
}

export function insertTextAtValue(value: ComposerInputValue, plainText: string): ComposerInputValue {
  return valueFromPlainText((value.text || "") + plainText);
}

export interface AssistantCandidateOptions {
  label?: string;
  description?: string;
}

/** 默认的 @助手 候选（id 固定为 assistant，后端 / 测试都按这个识别）。 */
export function assistantCandidate(options: AssistantCandidateOptions = {}): ComposerCandidate {
  return {
    id: "assistant",
    trigger: "@",
    kind: "assistant",
    label: options.label || "助手",
    description: options.description || "让 AI 参与本轮协作：拆解任务、生成确认卡",
    keywords: ["ai", "助手", "assistant"],
    invokesAssistant: true,
  };
}

/**
 * 默认斜杠命令：选中即明确唤起 AI；SpaceChatWorkspace 会把对应的 instruction
 * 作为补充指令传给 Harness，正文里只展示用户看到的 `/命令`。
 */
export const DEFAULT_SLASH_COMMANDS: readonly ComposerCandidate[] = [
  {
    id: "breakdown",
    trigger: "/",
    kind: "command",
    label: "拆解目标",
    description: "让助手把当前协作目标拆成可执行任务，并给出依赖关系",
    keywords: ["拆分", "任务", "拆解", "plan"],
    invokesAssistant: true,
    instruction: "请把当前协作目标拆解成可执行任务，并为任务补全负责人建议、优先级与前后依赖关系。",
  },
  {
    id: "progress-report",
    trigger: "/",
    kind: "command",
    label: "进度汇报",
    description: "汇总当前任务进度、风险与下一步，生成汇报",
    keywords: ["周报", "汇报", "进度", "report"],
    invokesAssistant: true,
    instruction: "请汇总当前协作空间的真实任务进度、已完成项、阻塞风险与下一步行动，生成一份可直接发给团队成员的进度汇报。",
  },
  {
    id: "retrospect",
    trigger: "/",
    kind: "command",
    label: "复盘卡点",
    description: "分析当前卡点并给出调整建议与计划变更提案",
    keywords: ["复盘", "卡点", "风险", "retro"],
    invokesAssistant: true,
    instruction: "请复盘当前协作空间的主要卡点与偏差，给出具体可执行的调整建议，并形成计划变更提案等待确认。",
  },
];

export function slashCommandCandidate(id: string): ComposerCandidate | null {
  return DEFAULT_SLASH_COMMANDS.find((command) => command.id === id) ?? null;
}
