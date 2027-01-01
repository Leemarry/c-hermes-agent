"use client";
import React, { useEffect, useRef, useState } from "react";
import { Crop, Monitor, Upload } from "lucide-react";
import { Button, CloseButton, Modal } from "@/components/ui";

interface Rect { x: number; y: number; w: number; h: number; }

export interface ScreenshotCropModalProps {
  onClose: () => void;
  onCapture: (file: File, previewUrl: string) => void;
}

/**
 * 截图裁剪弹窗：支持屏幕抓取（getDisplayMedia）或选择/粘贴本地图片后拖拽框选裁剪，
 * 输出裁剪后的 PNG File 挂入输入框草稿。无外网依赖、零隐私越权。
 */
export function ScreenshotCropModal({ onClose, onCapture }: ScreenshotCropModalProps) {
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [rect, setRect] = useState<Rect | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const ownedUrlRef = useRef<string | null>(null);

  const replaceImageUrl = (next: string | null) => {
    if (ownedUrlRef.current && ownedUrlRef.current !== next) URL.revokeObjectURL(ownedUrlRef.current);
    ownedUrlRef.current = next;
    setImageUrl(next);
    setRect(null);
  };

  useEffect(() => () => { if (ownedUrlRef.current) URL.revokeObjectURL(ownedUrlRef.current); }, []);

  const handleFile = (file?: File | null) => {
    if (!file || !file.type.startsWith("image/")) {
      setError("请选择图片文件（PNG / JPG / WebP）");
      return;
    }
    setError(null);
    replaceImageUrl(URL.createObjectURL(file));
  };

  const captureScreen = async () => {
    setError(null);
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getDisplayMedia) {
      setError("当前浏览器不支持直接抓屏，请选择本地图片或按 Ctrl+V 粘贴截图");
      return;
    }
    let stream: MediaStream | null = null;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
      const video = document.createElement("video");
      video.srcObject = stream;
      video.muted = true;
      await video.play();
      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth || 1280;
      canvas.height = video.videoHeight || 720;
      const ctx = canvas.getContext("2d");
      if (!ctx) throw new Error("画布不可用");
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
      if (!blob) throw new Error("导出截图失败");
      replaceImageUrl(URL.createObjectURL(blob));
    } catch {
      setError("已取消抓屏或未授权，也可以选择本地图片进行裁剪");
    } finally {
      stream?.getTracks().forEach((track) => track.stop());
    }
  };

  const pointOnImage = (event: React.PointerEvent<HTMLDivElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(bounds.width, event.clientX - bounds.left)),
      y: Math.max(0, Math.min(bounds.height, event.clientY - bounds.top)),
    };
  };

  const confirmCrop = async () => {
    const img = imgRef.current;
    if (!img) return;
    const dispW = img.clientWidth || img.naturalWidth;
    const dispH = img.clientHeight || img.naturalHeight;
    const scaleX = img.naturalWidth / Math.max(1, dispW);
    const scaleY = img.naturalHeight / Math.max(1, dispH);
    const crop = rect && rect.w >= 8 && rect.h >= 8
      ? { x: rect.x * scaleX, y: rect.y * scaleY, w: rect.w * scaleX, h: rect.h * scaleY }
      : { x: 0, y: 0, w: img.naturalWidth, h: img.naturalHeight };
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(crop.w));
    canvas.height = Math.max(1, Math.round(crop.h));
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      setError("裁剪失败，请重试");
      return;
    }
    ctx.drawImage(img, crop.x, crop.y, crop.w, crop.h, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) {
      setError("生成 PNG 失败，请重试");
      return;
    }
    const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
    const file = new File([blob], `screenshot-${stamp}.png`, { type: "image/png" });
    onCapture(file, URL.createObjectURL(blob));
    onClose();
  };

  return (
    <Modal
      label="截图裁剪"
      className="max-w-2xl p-5"
      onClose={onClose}
    >
      <div
        className="space-y-3"
        onPaste={(event) => {
          const item = Array.from(event.clipboardData?.items ?? []).find((it) => it.type.startsWith("image/"));
          if (item) handleFile(item.getAsFile());
        }}
      >
        <div className="flex items-center justify-between gap-2">
          <h3 className="flex items-center gap-1.5 text-base font-semibold text-[var(--ink-primary)]">
            <Crop className="h-4 w-4 text-[var(--brand)]" strokeWidth={1.75} aria-hidden="true" />
            截图裁剪
          </h3>
          <CloseButton onClick={onClose} />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Button variant="outline" size="xs" icon={<Monitor className="h-3.5 w-3.5" />} onClick={() => void captureScreen()}>
            抓取屏幕
          </Button>
          <Button variant="outline" size="xs" icon={<Upload className="h-3.5 w-3.5" />} onClick={() => fileRef.current?.click()}>
            选择图片
          </Button>
          <span className="text-[11px] text-[var(--ink-tertiary)]">也支持直接 Ctrl+V 粘贴截图；在画面上拖拽框选区域</span>
          <input ref={fileRef} type="file" accept="image/*" className="hidden" onChange={(event) => handleFile(event.target.files?.[0])} />
        </div>

        {error && <p role="alert" className="rounded-xl bg-amber-50 px-3 py-1.5 text-xs text-amber-800">{error}</p>}

        {imageUrl ? (
          <div className="flex justify-center overflow-hidden rounded-xl border border-[var(--line-soft)] bg-[var(--fill-subtle)] p-2">
            <div
              className="relative inline-block cursor-crosshair select-none touch-none"
              onPointerDown={(event) => {
                const p = pointOnImage(event);
                setDragStart(p);
                setRect({ x: p.x, y: p.y, w: 0, h: 0 });
              }}
              onPointerMove={(event) => {
                if (!dragStart) return;
                const p = pointOnImage(event);
                setRect({
                  x: Math.min(dragStart.x, p.x),
                  y: Math.min(dragStart.y, p.y),
                  w: Math.abs(p.x - dragStart.x),
                  h: Math.abs(p.y - dragStart.y),
                });
              }}
              onPointerUp={() => setDragStart(null)}
            >
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img ref={imgRef} src={imageUrl} alt="待裁剪截图" draggable={false} className="max-h-[55vh] w-auto rounded-lg" />
              {rect && rect.w > 2 && rect.h > 2 && (
                <div
                  className="pointer-events-none absolute border-2 border-[var(--brand)] bg-[var(--brand)]/15"
                  style={{ left: rect.x, top: rect.y, width: rect.w, height: rect.h }}
                />
              )}
            </div>
          </div>
        ) : (
          <div className="flex h-44 items-center justify-center rounded-xl border border-dashed border-[var(--line)] bg-[var(--fill-subtle)]/50 text-xs text-[var(--ink-tertiary)]">
            点击上方「抓取屏幕」或「选择图片」，或直接粘贴截图
          </div>
        )}

        <div className="flex items-center justify-end gap-2">
          <Button variant="ghost" size="sm" onClick={onClose}>取消</Button>
          <Button variant="primary" size="sm" disabled={!imageUrl} onClick={() => void confirmCrop()}>
            {rect && rect.w >= 8 && rect.h >= 8 ? "使用选中区域" : "使用整张图片"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
