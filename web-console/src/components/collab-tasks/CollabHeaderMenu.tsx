"use client";
import React, { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { MoreHorizontal } from "lucide-react";
import { cn } from "@/components/ui";

export type HeaderMenuAction = {
  key: string;
  label: string;
  icon: React.ReactNode;
  onSelect: () => void;
  className?: string;
};

export function HeaderMoreMenu({ actions, label = "更多操作" }: { actions: HeaderMenuAction[]; label?: string }) {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ right: number; top: number } | null>(null);
  const [mounted, setMounted] = useState(false);
  const btnRef = useRef<HTMLButtonElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => { const t = e.target as Node | null; if (t && !btnRef.current?.contains(t) && !popRef.current?.contains(t)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("pointerdown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("pointerdown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);
  if (actions.length === 0) return null;
  const toggle = () => {
    if (!open && btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      setPos({ right: Math.max(8, window.innerWidth - r.right), top: r.bottom + 6 });
    }
    setOpen((p) => !p);
  };
  return (
    <>
      <button ref={btnRef} type="button" className="ui-icon-btn h-9 w-9" aria-label={label} title={label} aria-haspopup="menu" aria-expanded={open} onClick={toggle}>
        <MoreHorizontal className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />
      </button>
      {mounted && open && pos && createPortal(
        <div ref={popRef} role="menu" aria-label={label} className="ui-menu collab-menu-pop fixed z-[70] w-[190px]" style={{ right: pos.right, top: pos.top }}>
          {actions.map((a) => (
            <button key={a.key} type="button" role="menuitem" className={cn("ui-menu-item collab-menu-item", a.className)} onClick={() => { setOpen(false); a.onSelect(); }}>
              <span className="collab-menu-item-icon" aria-hidden="true">{a.icon}</span>{a.label}
            </button>
          ))}
        </div>, document.body,
      )}
    </>
  );
}
