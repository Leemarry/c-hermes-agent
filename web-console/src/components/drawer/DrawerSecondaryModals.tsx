"use client";
import React from "react";
import { Archive, FolderPlus, Trash2 } from "lucide-react";
import { Button, CloseButton, Field, Input, Modal, Select, Spinner, cn } from "@/components/ui";
import { api, formatBytes } from "@/lib/api";
import type { Asset, Collection, Drawer, PromoteCheckResult } from "@/lib/types";

const MODAL_CLS = "max-w-md r4 bw p-6";

export const TagChips = ({ tags, max, className }: { tags: string[]; max?: number; className?: string }) => (
  <div className={cn("flex flex-wrap gap-1", className)}>
    {(max ? tags.slice(0, max) : tags).map((tag) => (
      <span key={tag} className="rounded bg-black/[0.055] px-1.5 py-0.5 text-[11px] text-slate-700">#{tag}</span>
    ))}
  </div>
);

export const ModalHead = ({ title, label, disabled, onClose }: {
  title: React.ReactNode; label: string; disabled?: boolean; onClose: () => void;
}) => (
  <div className="flex items-center justify-between">
    <h4 className="font-bold text-slate-900">{title}</h4>
    <CloseButton onClick={onClose} disabled={disabled} label={label} />
  </div>
);

export function PreviewModal({ asset, previewText, previewTextLoading, previewImgLoaded, onImgLoad, onClose }: {
  asset: Asset; previewText: string | null; previewTextLoading: boolean; previewImgLoaded: boolean;
  onImgLoad: () => void; onClose: () => void;
}) {
  const meta = asset.extracted_metadata_json, vc = meta?.vision_compression;
  return (
    <Modal label={`预览 ${asset.title}`} onClose={onClose} className="flex max-h-[90vh] max-w-4xl flex-col overflow-hidden rounded-2xl bg-white">
      <div className="flex items-center justify-between border-b border-black/[0.06] px-5 py-3">
        <div>
          <h4 className="text-[15px] font-semibold text-slate-900">{asset.title}</h4>
          <p className="text-xs text-slate-500">v{asset.current_version_num} · {asset.mime_type}</p>
        </div>
        <CloseButton onClick={onClose} label="关闭预览" />
      </div>
      <div className="flex-1 overflow-auto bg-slate-50 p-5">
        {asset.mime_type.startsWith("image/") ? (
          <div className="space-y-4">
            <div className="relative flex min-h-[240px] items-center justify-center">
              {!previewImgLoaded && <div className="absolute inset-0 flex items-center justify-center"><Spinner className="h-6 w-6 text-slate-500" /></div>}
              <img src={api.assetPreviewUrl(asset)} alt={asset.title} onLoad={onImgLoad} className={cn("mx-auto max-h-[55vh] rounded-xl transition-opacity duration-300", previewImgLoaded ? "opacity-100" : "opacity-0")} />
            </div>
            {(meta?.vision_description || meta?.ocr_text || asset.tags_json.length > 0) && (
              <div className="space-y-2 border-t border-black/[0.06] pt-4 text-xs">
                <div className="font-semibold text-slate-800">AI 视觉理解与 OCR 提取结果（白盒可见）</div>
                {vc && <p className="text-[11px] text-emerald-700"><b>识图传输压缩：</b>原图 {vc.original_dimensions || "-"} ({formatBytes(vc.original_bytes)}) → 送视觉模型副本 {vc.vision_dimensions || "-"} ({formatBytes(vc.vision_bytes)})，MinIO 原图保持无损。</p>}
                {meta?.vision_description && <p className="text-slate-700"><b>画面内容：</b>{meta.vision_description}</p>}
                {meta?.ocr_text && <div className="whitespace-pre-wrap rounded-lg bg-slate-100 p-2.5 text-slate-800"><b>OCR 提取文字：</b>{meta.ocr_text}</div>}
                {asset.tags_json.length > 0 && <TagChips tags={asset.tags_json} />}
              </div>
            )}
          </div>
        ) : previewTextLoading ? <div className="flex items-center justify-center gap-2 py-16 text-sm text-slate-500"><Spinner className="h-5 w-5" /> 正在加载文本预览…</div>
          : previewText !== null ? <pre className="ui-fade-in whitespace-pre-wrap rounded-xl border border-black/[0.06] bg-white p-4 text-xs text-slate-800">{previewText}</pre>
          : asset.mime_type === "application/pdf" ? <iframe src={api.assetPreviewUrl(asset)} className="h-[70vh] w-full rounded-xl border border-black/[0.06]" title={asset.title} />
          : <div className="py-12 text-center text-sm text-slate-500">该格式暂不支持浏览器内嵌渲染，{asset.can_download ? "请点击下载原文件查看。" : "当前角色为仅预览权限。"}</div>}
      </div>
    </Modal>
  );
}

export function MoveAssetsModal({
  targets, busy, moveDrawerId, moveColId, moveCols, moveColsLoading,
  searchableDrawers, allAccessibleDrawers, onChangeDrawer, onChangeCol, onSubmit, onClose,
}: {
  targets: Asset[]; busy: string | null; moveDrawerId: string; moveColId: string;
  moveCols: Collection[]; moveColsLoading: boolean;
  searchableDrawers: Drawer[]; allAccessibleDrawers: Drawer[];
  onChangeDrawer: (id: string) => void; onChangeCol: (id: string) => void;
  onSubmit: () => void; onClose: () => void;
}) {
  return (
    <Modal label="移动文件到其他空间" onClose={() => { if (busy !== "move-assets") onClose(); }} className={MODAL_CLS}>
      <ModalHead title="移动到其他空间" label="关闭移动窗口" disabled={busy === "move-assets"} onClose={onClose} />
      <p className="mt-1 text-xs leading-relaxed text-slate-500">将移动 {targets.length} 个文件并保留原始血缘。原分享授权会失效。目标空间设有内容审批时，文件会进入待审状态。</p>
      <div className="mt-3 max-h-24 space-y-1 overflow-auto text-xs text-slate-600">{targets.map((a) => <div key={a.id} className="truncate">{a.title}</div>)}</div>
      <div className="space-y-3">
        <Field label="目标空间">
          <Select value={moveDrawerId} disabled={busy === "move-assets" || moveColsLoading} onChange={(e) => onChangeDrawer(e.target.value)}>
            <option value="">选择有写入权限的目标空间</option>
            {searchableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name}（{d.drawer_type}）</option>)}
          </Select>
        </Field>
        {allAccessibleDrawers.find((d) => d.id === moveDrawerId)?.publish_policy === "pre_audit" && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-800">目标空间需要审批。移动后文件进入待审队列，审批期间不能撤销，也不会参与知识库检索。</div>
        )}
        <Field label="目标子分类">
          <Select value={moveColId} disabled={!moveDrawerId || moveColsLoading || busy === "move-assets"} onChange={(e) => onChangeCol(e.target.value)}>
            {moveColsLoading ? <option value="">正在加载分类…</option> : <><option value="">未分类</option>{moveCols.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</>}
          </Select>
        </Field>
        <Button variant="primary" size="md" className="w-full" loading={busy === "move-assets"} disabled={!moveDrawerId || moveColsLoading || !targets.length} icon={<FolderPlus className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />} onClick={onSubmit}>确认移动</Button>
      </div>
    </Modal>
  );
}

export function PromoteAssetModal({
  target, busy, promoteDrawerId, promoteColId, promoteCols, promoteColsLoading,
  promoteCheck, promoteStrategy, promoteMsg, identicalDiffCol, searchableDrawers,
  onChangeDrawer, onChangeCol, onChangeStrategy, onChangeMsg, onSubmit, onClose,
}: {
  target: Asset; busy: string | null; promoteDrawerId: string; promoteColId: string;
  promoteCols: Collection[]; promoteColsLoading: boolean;
  promoteCheck: PromoteCheckResult | null;
  promoteStrategy: "smart" | "merge_version" | "keep_both" | "reclassify_if_identical";
  promoteMsg: string; identicalDiffCol: boolean | string; searchableDrawers: Drawer[];
  onChangeDrawer: (id: string) => void; onChangeCol: (id: string) => void;
  onChangeStrategy: (s: "smart" | "merge_version" | "keep_both" | "reclassify_if_identical") => void;
  onChangeMsg: (m: string) => void; onSubmit: () => void; onClose: () => void;
}) {
  return (
    <Modal label="投递分支快照" onClose={() => { if (busy !== "promote") onClose(); }} className={MODAL_CLS}>
      <ModalHead title="投递分支快照到公共/其他空间" label="关闭投递" disabled={busy === "promote"} onClose={onClose} />
      <p className="mt-1 text-xs leading-relaxed text-slate-500">文件《{target.title}》将作为独立分支快照流转，保留原始源头血缘，之后在原空间改草稿不会误覆盖公共版。</p>
      <div className="mt-4 space-y-3">
        <Field label="目标空间">
          <Select value={promoteDrawerId} disabled={busy === "promote"} onChange={(e) => onChangeDrawer(e.target.value)}>
            <option value="">-- 选择有上传权限的目标空间 --</option>
            {searchableDrawers.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.drawer_type})</option>)}
          </Select>
        </Field>
        {promoteCheck && promoteCheck.status !== "clear" && (
          <div className={cn("rounded-xl border p-3 text-xs leading-relaxed", promoteCheck.status === "origin_upgradeable" ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-amber-200 bg-amber-50 text-amber-800")}>
            {promoteCheck.status === "identical_exists" && (
              <div><b>防重复提醒：</b>目标空间已存在完全相同的《{promoteCheck.existing_title}》v{promoteCheck.existing_version_num}（位于【{promoteCheck.existing_collection_name || "未分类"}】）。{identicalDiffCol ? "当前修改了目标分类，点击下方按钮将仅移动现有文件分类，不新建重复卡片。" : "请勿重复投递；如需调整归类，可在下方选择不同子分类。"}</div>
            )}
            {promoteCheck.status === "origin_upgradeable" && <div><b>同源升版提示：</b>检测到目标空间已存在同源旧版 v{promoteCheck.existing_version_num}。本次投递将自动合并升版为 v{(promoteCheck.existing_version_num || 1) + 1} 并保留 Git Diff！</div>}
            {promoteCheck.status === "title_conflict" && (
              <div className="space-y-1.5">
                <div><b>同名不同源冲突：</b>目标空间已有同名《{promoteCheck.existing_title}》v{promoteCheck.existing_version_num}，请选择处理策略：</div>
                <div className="flex gap-3">
                  <label className="flex cursor-pointer items-center gap-1"><input type="radio" name="pstrat" checked={promoteStrategy === "merge_version"} onChange={() => onChangeStrategy("merge_version")} /> 合并为现有文件新版</label>
                  <label className="flex cursor-pointer items-center gap-1"><input type="radio" name="pstrat" checked={promoteStrategy === "keep_both"} onChange={() => onChangeStrategy("keep_both")} /> 另存独立副本（加来源后缀）</label>
                </div>
              </div>
            )}
          </div>
        )}
        <Field label="目标子分类">
          <Select value={promoteColId} disabled={promoteColsLoading || busy === "promote"} onChange={(e) => onChangeCol(e.target.value)}>
            {promoteColsLoading ? <option value="">正在加载分类…</option> : promoteCols.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </Select>
        </Field>
        <Field label="提交说明（Commit Message）"><Input value={promoteMsg} disabled={busy === "promote"} onChange={(e) => onChangeMsg(e.target.value)} /></Field>
        <Button variant="primary" size="md" className="w-full" loading={busy === "promote"} disabled={!promoteDrawerId || promoteColsLoading || (promoteCheck?.status === "identical_exists" && !identicalDiffCol)} icon={<Archive className="h-4 w-4" strokeWidth={1.75} aria-hidden="true" />} onClick={onSubmit}>
          {busy === "promote" ? "正在处理投递…" : promoteCheck?.status === "identical_exists" ? (identicalDiffCol ? "仅将目标现有文件移至此分类" : "目标已存在相同文件（防重复）") : promoteCheck?.status === "origin_upgradeable" ? "确认同源合并升版" : "确认投递"}
        </Button>
      </div>
    </Modal>
  );
}

export function DissolveDrawerModal({ drawerName, busy, onConfirm, onClose }: {
  drawerName: string; busy: string | null; onConfirm: () => void; onClose: () => void;
}) {
  return (
    <Modal label="确认解散协同空间" onClose={() => { if (busy !== "dissolve") onClose(); }} className="max-w-sm rounded-2xl bg-white p-6">
      <div className="flex items-start gap-3">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-red-50 text-red-600"><Trash2 className="h-5 w-5" strokeWidth={1.75} /></div>
        <div>
          <h4 className="font-bold text-slate-900">解散协同空间？</h4>
          <p className="mt-1 text-xs leading-relaxed text-slate-500">确定解散【{drawerName}】并将划拨空间退回您的个人主池吗？解散后成员将立即失去访问权限，此操作不可撤销。</p>
        </div>
      </div>
      <div className="mt-5 flex justify-end gap-2">
        <Button variant="outline" disabled={busy === "dissolve"} onClick={onClose}>再想想</Button>
        <Button variant="danger" loading={busy === "dissolve"} onClick={onConfirm}>确认解散并回收</Button>
      </div>
    </Modal>
  );
}
