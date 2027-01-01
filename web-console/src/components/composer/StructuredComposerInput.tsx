"use client";
import React, {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import { AtSign, FileText, MessageSquare, Slash, User, Wrench } from "lucide-react";
import { cn } from "@/components/ui";
import {
  EMPTY_COMPOSER_VALUE,
  buildComposerValue,
  candidateKey,
  filterCandidates,
  findTriggerBeforeCaret,
  kindLabel,
  valueFromPlainText,
  type ComposerCandidate,
  type ComposerInputValue,
  type ComposerSerializedPart,
  type ComposerTokenKind,
  type ComposerTokenSummary,
  type ComposerTrigger,
} from "./structuredComposerLogic";

export interface StructuredComposerInputHandle {
  focus: () => void;
  clear: () => void;
  insertCandidate: (candidate: ComposerCandidate) => void;
  setPlainText: (text: string) => void;
  /** 在正文末尾追加纯文本（如语音听写结果），保留已有 Token。 */
  appendText: (text: string) => void;
  getValue: () => ComposerInputValue;
}

export interface StructuredComposerInputProps {
  /** @ 提及候选与 / 命令技能候选：全部在这里配置，组件不硬编码业务数据。 */
  candidates: readonly ComposerCandidate[];
  onValueChange?: (value: ComposerInputValue) => void;
  /** Enter（菜单关闭且非 Shift、非输入法组合中）触发；Shift+Enter 换行。 */
  onSubmit?: () => void;
  onKeyDown?: (event: React.KeyboardEvent<HTMLDivElement>) => void;
  ariaLabel: string;
  placeholder?: string;
  disabled?: boolean;
  className?: string;
  editorClassName?: string;
  /**
   * 外部受控纯文本：与编辑器当前正文不同时同步为纯文本（用于父组件清空 / 外部追加）。
   * 组件内部仍以 DOM + 结构化 Token 为准，避免受控 textarea 回写把 Token 冲掉。
   */
  plainText?: string;
}

interface SuggestionState {
  trigger: ComposerTrigger;
  query: string;
  left: number;
  top: number;
  width: number;
}

const TOKEN_SELECTOR = '[data-token="true"]';

function isTokenElement(node: Node | null): node is HTMLElement {
  return Boolean(
    node &&
      node.nodeType === Node.ELEMENT_NODE &&
      (node as HTMLElement).dataset &&
      (node as HTMLElement).dataset.token === "true",
  );
}

function tokenSummaryFromElement(element: HTMLElement): ComposerTokenSummary | null {
  const id = element.dataset.tokenId || "";
  const label = element.dataset.tokenLabel || "";
  if (!id || !label) return null;
  const trigger: ComposerTrigger = element.dataset.tokenTrigger === "/" ? "/" : "@";
  const rawKind = element.dataset.tokenKind || (trigger === "/" ? "command" : "member");
  const kind: ComposerTokenKind = ["assistant", "member", "file", "skill", "command"].includes(rawKind)
    ? (rawKind as ComposerTokenKind)
    : trigger === "/"
      ? "command"
      : "member";
  const token: ComposerTokenSummary = { id, kind, label, trigger };
  if (trigger === "/" && element.dataset.tokenInvokesAssistant === "false") token.invokesAssistant = false;
  return token;
}

/** 把 contenteditable DOM 序列化为「文本片段 + Token 片段」；Token 永远整块保留元数据。 */
function serializeEditorParts(root: HTMLElement): ComposerSerializedPart[] {
  if (root.childNodes.length === 1 && root.firstChild?.nodeName === "BR") return [];
  const parts: ComposerSerializedPart[] = [];
  const pushText = (value: string) => {
    if (!value) return;
    const last = parts[parts.length - 1];
    if (last && last.type === "text") last.text += value;
    else parts.push({ type: "text", text: value });
  };
  const walk = (node: Node) => {
    if (node.nodeType === Node.TEXT_NODE) {
      pushText((node.nodeValue || "").replace(/\u00a0/g, " "));
      return;
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return;
    const element = node as HTMLElement;
    if (element.dataset?.token === "true") {
      const token = tokenSummaryFromElement(element);
      if (token) parts.push({ type: "token", token });
      else pushText(element.textContent || "");
      return;
    }
    if (element.tagName === "BR") {
      pushText("\n");
      return;
    }
    const isBlock = element.tagName === "DIV" || element.tagName === "P";
    if (isBlock && parts.length > 0) pushText("\n");
    for (const child of Array.from(element.childNodes)) walk(child);
  };
  for (const child of Array.from(root.childNodes)) walk(child);
  return parts;
}

function createTokenElement(candidate: ComposerCandidate): HTMLElement {
  const element = document.createElement("span");
  element.setAttribute("contenteditable", "false");
  element.dataset.token = "true";
  element.dataset.tokenTrigger = candidate.trigger;
  element.dataset.tokenKind = candidate.kind;
  element.dataset.tokenId = candidate.id;
  element.dataset.tokenLabel = candidate.label;
  if (candidate.trigger === "/" && candidate.invokesAssistant === false) {
    element.dataset.tokenInvokesAssistant = "false";
  } else if (candidate.trigger === "/") {
    element.dataset.tokenInvokesAssistant = "true";
  }
  element.className = `ui-token ui-token-${candidate.kind}`;
  element.textContent = `${candidate.trigger}${candidate.label}`;
  return element;
}

function setSelectionRange(range: Range) {
  const selection = window.getSelection();
  if (!selection) return;
  selection.removeAllRanges();
  selection.addRange(range);
}

function placeCaretAtEnd(editor: HTMLElement) {
  const range = document.createRange();
  range.selectNodeContents(editor);
  range.collapse(false);
  setSelectionRange(range);
}

function renderPlainText(editor: HTMLElement, text: string) {
  editor.replaceChildren();
  const plain = String(text || "").replace(/\r\n?/g, "\n");
  if (!plain) return;
  const lines = plain.split("\n");
  lines.forEach((line, index) => {
    if (index > 0) editor.appendChild(document.createTextNode("\n"));
    if (line) editor.appendChild(document.createTextNode(line));
  });
}

function caretRectForSelection(editor: HTMLElement): DOMRect {
  const selection = window.getSelection();
  if (selection && selection.rangeCount > 0) {
    const range = selection.getRangeAt(0).cloneRange();
    let rect = range.getBoundingClientRect();
    if ((!rect || (rect.width === 0 && rect.height === 0)) && range.startContainer.nodeType === Node.TEXT_NODE) {
      const text = range.startContainer as Text;
      const offset = Math.min(range.startOffset, text.length);
      const measure = document.createRange();
      if (offset > 0) measure.setStart(text, offset - 1);
      else measure.setStart(text, 0);
      measure.setEnd(text, Math.min(offset, text.length));
      try {
        rect = measure.getBoundingClientRect();
      } catch {
        /* 极少数浏览器在空文本节点上 setEnd(0) 抛错，回退编辑器矩形 */
      }
    }
    if (rect && (rect.width > 0 || rect.height > 0)) return rect;
  }
  return editor.getBoundingClientRect();
}

function CandidateIcon({ kind }: { kind: ComposerTokenKind }) {
  if (kind === "assistant") return <MessageSquare className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />;
  if (kind === "member") return <User className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />;
  if (kind === "file") return <FileText className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />;
  if (kind === "skill") return <Wrench className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />;
  return <Slash className="h-4 w-4" strokeWidth={1.8} aria-hidden="true" />;
}

function findExistingToken(editor: HTMLElement, candidate: ComposerCandidate): HTMLElement | null {
  const key = candidateKey(candidate);
  for (const element of Array.from(editor.querySelectorAll<HTMLElement>(TOKEN_SELECTOR))) {
    if (candidateKey(tokenSummaryFromElement(element) || { id: "", kind: "member", label: "", trigger: "@" }) === key) {
      return element;
    }
  }
  return null;
}

function caretAfterToken(element: HTMLElement): Range {
  const range = document.createRange();
  const next = element.nextSibling;
  if (next && next.nodeType === Node.TEXT_NODE && (next.textContent || "").startsWith(" ")) {
    range.setStart(next, 1);
  } else {
    range.setStartAfter(element);
  }
  range.collapse(true);
  return range;
}

/**
 * 可复用的结构化聊天输入组件：
 * - 输入 `@` 弹出助手 / 成员 / 文件候选，输入 `/` 弹出命令 / 技能候选（可配置）
 * - 选中后成为 `contentEditable=false` 的原子块：不能改半个字，Backspace/Delete 整块删，方向键整块跳过
 * - 支持中文输入法组合、上下键 / Enter / Tab / 鼠标选择、Esc 关闭、点击外部收起、纯文本粘贴
 * - 输出结构化 ComposerInputValue（text + mentions + commands + invokesAssistant），不靠正文正则猜是否唤起 AI
 */
export const StructuredComposerInput = forwardRef<StructuredComposerInputHandle, StructuredComposerInputProps>(
  function StructuredComposerInput(
    {
      candidates,
      onValueChange,
      onSubmit,
      onKeyDown,
      ariaLabel,
      placeholder,
      disabled = false,
      className,
      editorClassName,
      plainText,
    },
    ref,
  ) {
    const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, "");
    const hintId = `ui-structured-hint-${reactId}`;
    const listboxId = `ui-structured-listbox-${reactId}`;
    const editorRef = useRef<HTMLDivElement | null>(null);
    const menuRef = useRef<HTMLDivElement | null>(null);
    const [snapshot, setSnapshot] = useState<ComposerInputValue>(() => valueFromPlainText(plainText ?? ""));
    const valueRef = useRef<ComposerInputValue>(snapshot);
    const [suggestion, setSuggestion] = useState<SuggestionState | null>(null);
    const suggestionRef = useRef<SuggestionState | null>(null);
    const [activeIndex, setActiveIndex] = useState(0);
    const activeIndexRef = useRef(0);
    activeIndexRef.current = activeIndex;
    const [mounted, setMounted] = useState(false);
    const composingRef = useRef(false);

    const candidatesRef = useRef(candidates);
    candidatesRef.current = candidates;
    const onValueChangeRef = useRef(onValueChange);
    onValueChangeRef.current = onValueChange;
    const onSubmitRef = useRef(onSubmit);
    onSubmitRef.current = onSubmit;
    const onKeyDownRef = useRef(onKeyDown);
    onKeyDownRef.current = onKeyDown;

    const emitChange = useCallback(() => {
      const editor = editorRef.current;
      if (!editor) return;
      const next = buildComposerValue(serializeEditorParts(editor));
      valueRef.current = next;
      setSnapshot(next);
      onValueChangeRef.current?.(next);
    }, []);

    const closeSuggestion = useCallback(() => {
      suggestionRef.current = null;
      setSuggestion(null);
      setActiveIndex(0);
    }, []);

    const refreshSuggestion = useCallback(() => {
      const editor = editorRef.current;
      if (!editor || composingRef.current) return;
      const selection = window.getSelection();
      if (
        !selection ||
        selection.rangeCount === 0 ||
        !selection.isCollapsed ||
        !selection.anchorNode ||
        !editor.contains(selection.anchorNode)
      ) {
        closeSuggestion();
        return;
      }
      const range = selection.getRangeAt(0);
      if (range.startContainer.nodeType !== Node.TEXT_NODE) {
        closeSuggestion();
        return;
      }
      const before = (range.startContainer.textContent || "").slice(0, range.startOffset);
      const triggerQuery = findTriggerBeforeCaret(before);
      if (!triggerQuery) {
        closeSuggestion();
        return;
      }
      const matched = filterCandidates(candidatesRef.current, triggerQuery.trigger, triggerQuery.query);
      if (matched.length === 0) {
        closeSuggestion();
        return;
      }
      const rect = caretRectForSelection(editor);
      const width = Math.min(320, Math.max(220, window.innerWidth - 16));
      const left = Math.max(8, Math.min(window.innerWidth - width - 8, rect.left));
      const estimatedHeight = Math.min(360, 48 + matched.length * 56 + 10);
      const spaceBelow = window.innerHeight - rect.bottom;
      const top =
        spaceBelow >= estimatedHeight + 12
          ? rect.bottom + 6
          : Math.max(8, rect.top - estimatedHeight - 6);
      const previous = suggestionRef.current;
      if (!previous || previous.trigger !== triggerQuery.trigger || previous.query !== triggerQuery.query) {
        setActiveIndex(0);
        activeIndexRef.current = 0;
      }
      const next: SuggestionState = {
        trigger: triggerQuery.trigger,
        query: triggerQuery.query,
        left,
        top,
        width,
      };
      suggestionRef.current = next;
      setSuggestion(next);
    }, [closeSuggestion]);

    const insertPlainTextAtCaret = useCallback((text: string) => {
      const editor = editorRef.current;
      if (!editor) return;
      editor.focus();
      const selection = window.getSelection();
      let range: Range;
      if (selection && selection.rangeCount > 0 && selection.anchorNode && editor.contains(selection.anchorNode)) {
        range = selection.getRangeAt(0).cloneRange();
      } else {
        range = document.createRange();
        range.selectNodeContents(editor);
        range.collapse(false);
      }
      range.deleteContents();
      const textNode = document.createTextNode(text);
      range.insertNode(textNode);
      const next = document.createRange();
      next.setStart(textNode, textNode.length);
      next.collapse(true);
      setSelectionRange(next);
    }, []);

    const insertCandidateAtSelection = useCallback(
      (candidate: ComposerCandidate) => {
        const editor = editorRef.current;
        if (!editor) return;
        editor.focus();
        const selection = window.getSelection();
        let range: Range;
        if (selection && selection.rangeCount > 0 && selection.anchorNode && editor.contains(selection.anchorNode)) {
          range = selection.getRangeAt(0).cloneRange();
          if (!range.collapsed) range.collapse(false);
        } else {
          range = document.createRange();
          range.selectNodeContents(editor);
          range.collapse(false);
        }
        const existing = findExistingToken(editor, candidate);
        if (existing) {
          // 重复选中同一候选：不重复插入 Token，但要把正在输入的 “@查询 / /查询” 清掉并落库更新正文。
          let removedTrigger = false;
          if (range.startContainer.nodeType === Node.TEXT_NODE) {
            const textNode = range.startContainer as Text;
            const before = textNode.data.slice(0, range.startOffset);
            const triggerQuery = findTriggerBeforeCaret(before);
            if (triggerQuery && triggerQuery.trigger === candidate.trigger) {
              const endOffset = range.startOffset;
              range.setStart(textNode, triggerQuery.start);
              range.setEnd(textNode, endOffset);
              range.deleteContents();
              removedTrigger = true;
            }
          }
          setSelectionRange(caretAfterToken(existing));
          closeSuggestion();
          if (removedTrigger) emitChange();
          return;
        }
        // 如果光标正在 “@查询” 或 “/查询” 里，选中候选时用 Token 替换整段触发词与查询。
        if (range.startContainer.nodeType === Node.TEXT_NODE) {
          const textNode = range.startContainer as Text;
          const before = textNode.data.slice(0, range.startOffset);
          const triggerQuery = findTriggerBeforeCaret(before);
          if (triggerQuery && triggerQuery.trigger === candidate.trigger) {
            const endOffset = range.startOffset;
            range.setStart(textNode, triggerQuery.start);
            range.setEnd(textNode, endOffset);
          }
        }
        if (!editor.contains(range.startContainer) && range.startContainer !== editor) {
          range = document.createRange();
          range.selectNodeContents(editor);
          range.collapse(false);
        }
        range.deleteContents();
        const token = createTokenElement(candidate);
        const trailingSpace = document.createTextNode(" ");
        const fragment = document.createDocumentFragment();
        fragment.appendChild(token);
        fragment.appendChild(trailingSpace);
        range.insertNode(fragment);
        const caret = document.createRange();
        caret.setStart(trailingSpace, 1);
        caret.collapse(true);
        setSelectionRange(caret);
        closeSuggestion();
        emitChange();
      },
      [closeSuggestion, emitChange],
    );

    const deleteTokenBeforeCaret = useCallback((editor: HTMLElement): boolean => {
      const selection = window.getSelection();
      if (!selection || !selection.isCollapsed || selection.rangeCount === 0) return false;
      const range = selection.getRangeAt(0);
      if (!editor.contains(range.startContainer)) return false;
      let token: HTMLElement | null = null;
      let spaceText: Text | null = null;
      let spacesBefore = 0;
      if (range.startContainer.nodeType === Node.TEXT_NODE) {
        const textNode = range.startContainer as Text;
        const before = textNode.data.slice(0, range.startOffset);
        if (!/^[ \u00a0]*$/.test(before)) return false;
        let previous: Node | null = textNode.previousSibling;
        while (previous && previous.nodeType === Node.TEXT_NODE && !(previous.textContent || "").length) {
          previous = previous.previousSibling;
        }
        if (isTokenElement(previous)) {
          token = previous;
          spaceText = textNode;
          spacesBefore = before.length;
        }
      } else if (range.startContainer === editor && range.startOffset > 0) {
        const previous = editor.childNodes[range.startOffset - 1];
        if (isTokenElement(previous)) token = previous;
      }
      if (!token) return false;
      const previousSibling = token.previousSibling;
      const caret = document.createRange();
      if (previousSibling) caret.setStartAfter(previousSibling);
      else caret.setStart(token.parentNode as Node, 0);
      caret.collapse(true);
      token.remove();
      if (spaceText && spacesBefore > 0) {
        spaceText.deleteData(0, spacesBefore);
      }
      if (spaceText && spaceText.data.length === 0 && spaceText.parentNode) spaceText.remove();
      setSelectionRange(caret);
      return true;
    }, []);

    const deleteTokenAfterCaret = useCallback((editor: HTMLElement): boolean => {
      const selection = window.getSelection();
      if (!selection || !selection.isCollapsed || selection.rangeCount === 0) return false;
      const range = selection.getRangeAt(0);
      if (!editor.contains(range.startContainer)) return false;
      let token: HTMLElement | null = null;
      if (range.startContainer.nodeType === Node.TEXT_NODE) {
        const textNode = range.startContainer as Text;
        if (range.startOffset < textNode.data.length) return false;
        let next: Node | null = textNode.nextSibling;
        while (next && next.nodeType === Node.TEXT_NODE && !(next.textContent || "").length) {
          next = next.nextSibling;
        }
        if (isTokenElement(next)) token = next;
      } else if (range.startContainer === editor) {
        const next = editor.childNodes[range.startOffset];
        if (isTokenElement(next)) token = next;
      }
      if (!token) return false;
      token.remove();
      return true;
    }, []);

    const moveCaretOverToken = useCallback((editor: HTMLElement, direction: "left" | "right"): boolean => {
      const selection = window.getSelection();
      if (!selection || !selection.isCollapsed || selection.rangeCount === 0) return false;
      const range = selection.getRangeAt(0);
      if (!editor.contains(range.startContainer)) return false;
      if (direction === "left") {
        let token: HTMLElement | null = null;
        if (range.startContainer.nodeType === Node.TEXT_NODE) {
          const textNode = range.startContainer as Text;
          const before = textNode.data.slice(0, range.startOffset);
          if (!/^[ \u00a0]*$/.test(before)) return false;
          let previous: Node | null = textNode.previousSibling;
          while (previous && previous.nodeType === Node.TEXT_NODE && !(previous.textContent || "").length) {
            previous = previous.previousSibling;
          }
          if (isTokenElement(previous)) token = previous;
        } else if (range.startContainer === editor && range.startOffset > 0) {
          const previous = editor.childNodes[range.startOffset - 1];
          if (isTokenElement(previous)) token = previous;
        }
        if (!token) return false;
        const target = document.createRange();
        if (token.previousSibling) target.setStartAfter(token.previousSibling);
        else target.setStart(token.parentNode as Node, 0);
        target.collapse(true);
        setSelectionRange(target);
        return true;
      }
      let token: HTMLElement | null = null;
      if (range.startContainer.nodeType === Node.TEXT_NODE) {
        const textNode = range.startContainer as Text;
        if (range.startOffset < textNode.data.length) return false;
        let next: Node | null = textNode.nextSibling;
        while (next && next.nodeType === Node.TEXT_NODE && !(next.textContent || "").length) {
          next = next.nextSibling;
        }
        if (isTokenElement(next)) token = next;
      } else if (range.startContainer === editor) {
        const next = editor.childNodes[range.startOffset];
        if (isTokenElement(next)) token = next;
      }
      if (!token) return false;
      setSelectionRange(caretAfterToken(token));
      return true;
    }, []);

    const handleInput = useCallback(() => {
      emitChange();
      if (!composingRef.current) refreshSuggestion();
    }, [emitChange, refreshSuggestion]);

    const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
      onKeyDownRef.current?.(event);
      if (event.defaultPrevented) return;
      if (event.nativeEvent.isComposing || composingRef.current || event.keyCode === 229) return;
      const editor = editorRef.current;
      if (!editor) return;
      const current = suggestionRef.current;
      if (current) {
        const matched = filterCandidates(candidatesRef.current, current.trigger, current.query);
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          if (matched.length > 0) {
            const delta = event.key === "ArrowDown" ? 1 : -1;
            const nextIndex = (activeIndexRef.current + delta + matched.length) % matched.length;
            setActiveIndex(nextIndex);
            activeIndexRef.current = nextIndex;
          }
          return;
        }
        if (event.key === "Enter" || event.key === "Tab") {
          event.preventDefault();
          const candidate = matched[Math.min(activeIndexRef.current, matched.length - 1)];
          if (candidate) insertCandidateAtSelection(candidate);
          return;
        }
        if (event.key === "Escape") {
          event.preventDefault();
          closeSuggestion();
          return;
        }
      }
      if (event.key === "Enter") {
        event.preventDefault();
        if (event.shiftKey) {
          insertPlainTextAtCaret("\n");
          emitChange();
          closeSuggestion();
        } else {
          onSubmitRef.current?.();
        }
        return;
      }
      if (event.key === "Backspace") {
        if (deleteTokenBeforeCaret(editor)) {
          event.preventDefault();
          emitChange();
          refreshSuggestion();
        }
        return;
      }
      if (event.key === "Delete") {
        if (deleteTokenAfterCaret(editor)) {
          event.preventDefault();
          emitChange();
          refreshSuggestion();
        }
        return;
      }
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        if (current) closeSuggestion();
        if (moveCaretOverToken(editor, event.key === "ArrowLeft" ? "left" : "right")) {
          event.preventDefault();
        }
      }
    };

    const handlePaste = (event: React.ClipboardEvent<HTMLDivElement>) => {
      event.preventDefault();
      const text = event.clipboardData.getData("text/plain");
      if (!text) return;
      insertPlainTextAtCaret(text.replace(/\r\n?/g, "\n"));
      emitChange();
      closeSuggestion();
    };

    const handleCompositionStart = () => {
      composingRef.current = true;
      closeSuggestion();
    };

    const handleCompositionEnd = () => {
      composingRef.current = false;
      emitChange();
      refreshSuggestion();
    };

    // 受控纯文本外部变更（清空 / 语音追加）同步到编辑器；正文相同则不打断当前 Token 与光标。
    useEffect(() => {
      const editor = editorRef.current;
      if (!editor || plainText === undefined) return;
      if (plainText === valueRef.current.text) return;
      renderPlainText(editor, plainText);
      if (document.activeElement === editor) placeCaretAtEnd(editor);
      emitChange();
    }, [plainText, emitChange]);

    useEffect(() => {
      setMounted(true);
      const editor = editorRef.current;
      if (editor && plainText) renderPlainText(editor, plainText);
      // 只在挂载时把初始受控文本落到 DOM；后续由 plainText 同步 effect 负责。
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    useEffect(() => {
      if (!suggestion) return;
      const onPointerDown = (event: PointerEvent) => {
        const target = event.target as Node | null;
        if (!target) return;
        if (editorRef.current?.contains(target) || menuRef.current?.contains(target)) return;
        closeSuggestion();
      };
      const onViewportChange = () => closeSuggestion();
      const onDocumentKey = (event: KeyboardEvent) => {
        if (event.key === "Escape") closeSuggestion();
      };
      document.addEventListener("pointerdown", onPointerDown, true);
      document.addEventListener("keydown", onDocumentKey);
      window.addEventListener("resize", onViewportChange);
      window.addEventListener("scroll", onViewportChange, true);
      return () => {
        document.removeEventListener("pointerdown", onPointerDown, true);
        document.removeEventListener("keydown", onDocumentKey);
        window.removeEventListener("resize", onViewportChange);
        window.removeEventListener("scroll", onViewportChange, true);
      };
    }, [suggestion, closeSuggestion]);

    useImperativeHandle(
      ref,
      () => ({
        focus: () => {
          const editor = editorRef.current;
          if (!editor) return;
          editor.focus();
          const selection = window.getSelection();
          if (!selection || selection.rangeCount === 0 || !selection.anchorNode || !editor.contains(selection.anchorNode)) {
            placeCaretAtEnd(editor);
          }
        },
        clear: () => {
          const editor = editorRef.current;
          if (editor) renderPlainText(editor, "");
          emitChange();
          closeSuggestion();
        },
        insertCandidate: (candidate: ComposerCandidate) => {
          insertCandidateAtSelection(candidate);
        },
        setPlainText: (text: string) => {
          const editor = editorRef.current;
          if (!editor) return;
          const wasFocused = document.activeElement === editor;
          renderPlainText(editor, text);
          if (wasFocused) placeCaretAtEnd(editor);
          emitChange();
        },
        appendText: (text: string) => {
          const editor = editorRef.current;
          if (!editor) return;
          const plain = String(text || "").replace(/\r\n?/g, "\n");
          if (!plain) return;
          const currentText = valueRef.current.text;
          const needsSpace = Boolean(currentText) && !/\s$/.test(currentText) && !/^\s/.test(plain);
          editor.focus();
          placeCaretAtEnd(editor);
          insertPlainTextAtCaret(`${needsSpace ? " " : ""}${plain}`);
          emitChange();
        },
        getValue: () => valueRef.current,
      }),
      [closeSuggestion, emitChange, insertCandidateAtSelection],
    );

    const matched = useMemo(
      () => (suggestion ? filterCandidates(candidates, suggestion.trigger, suggestion.query) : []),
      [candidates, suggestion],
    );
    const safeActiveIndex = matched.length > 0 ? Math.min(activeIndex, matched.length - 1) : 0;
    const isEmpty = snapshot.text.length === 0;

    return (
      <div className={cn("relative min-w-0", className)}>
        <div
          ref={editorRef}
          role="textbox"
          aria-multiline="true"
          aria-label={ariaLabel}
          aria-placeholder={placeholder}
          aria-describedby={hintId}
          aria-haspopup="listbox"
          aria-expanded={Boolean(suggestion && matched.length > 0)}
          aria-controls={suggestion && matched.length > 0 ? listboxId : undefined}
          aria-activedescendant={
            suggestion && matched.length > 0 ? `${listboxId}-option-${safeActiveIndex}` : undefined
          }
          contentEditable={!disabled}
          suppressContentEditableWarning
          spellCheck={false}
          tabIndex={disabled ? -1 : 0}
          onInput={handleInput}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          onCompositionStart={handleCompositionStart}
          onCompositionEnd={handleCompositionEnd}
          onBlur={() => {
            composingRef.current = false;
            closeSuggestion();
          }}
          onDrop={(event) => event.preventDefault()}
          className={cn(
            "ui-structured-editor ui-composer-input w-full whitespace-pre-wrap break-words outline-none",
            disabled && "pointer-events-none opacity-50",
            editorClassName,
          )}
        />
        {isEmpty && placeholder && (
          <span
            className="pointer-events-none absolute left-0 right-0 top-1.5 select-none truncate text-sm leading-6 text-[var(--ink-tertiary)]"
            aria-hidden="true"
          >
            {placeholder}
          </span>
        )}
        <span id={hintId} className="sr-only">
          输入 @ 提及助手、成员或文件；输入 / 选择命令或技能。上下方向键选择，Enter 或 Tab 插入，Esc 关闭。
        </span>

        {mounted &&
          suggestion &&
          matched.length > 0 &&
          createPortal(
            <div
              ref={menuRef}
              id={listboxId}
              role="listbox"
              aria-label={suggestion.trigger === "@" ? "提及候选" : "命令与技能候选"}
              className="ui-menu ui-enter-scale fixed z-[85] overflow-hidden rounded-2xl border border-[var(--line-soft)] bg-white p-1.5 shadow-xl"
              style={{ left: suggestion.left, top: suggestion.top, width: suggestion.width }}
              onMouseDown={(event) => event.preventDefault()}
            >
              <div className="flex items-center justify-between gap-2 px-2 pb-1 pt-0.5 text-[11px] text-[var(--ink-tertiary)]">
                <span className="font-semibold text-[var(--ink-secondary)]">
                  {suggestion.trigger === "@" ? "提及助手、成员或文件" : "选择命令或技能"}
                </span>
                <span className="shrink-0">↑↓ 选择 · Enter/Tab 插入 · Esc 关闭</span>
              </div>
              <div className="max-h-[300px] overflow-y-auto">
                {matched.map((candidate, index) => {
                  const active = index === safeActiveIndex;
                  return (
                    <button
                      key={candidateKey(candidate)}
                      id={`${listboxId}-option-${index}`}
                      type="button"
                      role="option"
                      aria-selected={active}
                      onMouseEnter={() => {
                        setActiveIndex(index);
                        activeIndexRef.current = index;
                      }}
                      onClick={() => insertCandidateAtSelection(candidate)}
                      className={cn(
                        "ui-menu-item w-full rounded-xl px-2 py-1.5 text-left",
                        active && "bg-[#0071e3]/8",
                      )}
                    >
                      <span
                        className={cn(
                          "flex h-7 w-7 shrink-0 items-center justify-center rounded-lg",
                          candidate.kind === "assistant" && "bg-[#0071e3]/10 text-[#0071e3]",
                          candidate.kind === "member" && "bg-slate-100 text-slate-600",
                          candidate.kind === "file" && "bg-amber-50 text-amber-700",
                          (candidate.kind === "command" || candidate.kind === "skill") &&
                            "bg-emerald-50 text-emerald-700",
                        )}
                        aria-hidden="true"
                      >
                        <CandidateIcon kind={candidate.kind} />
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-[var(--ink-primary)]">
                          {candidate.trigger}
                          {candidate.label}
                        </span>
                        {candidate.description && (
                          <span className="block truncate text-[11px] font-normal text-[var(--ink-tertiary)]">
                            {candidate.description}
                          </span>
                        )}
                      </span>
                      <span className="shrink-0 rounded-full bg-black/[0.04] px-1.5 py-0.5 text-[10px] font-medium text-[var(--ink-tertiary)]">
                        {kindLabel(candidate.kind)}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>,
            document.body,
          )}
      </div>
    );
  },
);

StructuredComposerInput.displayName = "StructuredComposerInput";

/** 供无障碍 / 占位图标复用的导出。 */
export const STRUCTURED_COMPOSER_TRIGGER_ICONS = { at: AtSign, slash: Slash };
