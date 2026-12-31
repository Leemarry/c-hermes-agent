"use client";
import { useEffect } from "react";
export default function Error({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => { console.error("页面渲染出错：", error); }, [error]);
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-[#fafafa] px-6 text-center">
      <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-black/[0.055] text-lg font-bold text-[#1d1d1f]" aria-hidden="true"> ! </span>
      <h1 className="text-xl font-bold tracking-tight text-[#1d1d1f]">页面出了点问题</h1>
      <p className="max-w-md text-sm leading-6 text-[#6e6e73]"> 当前页面渲染遇到异常，你的数据没有丢失。可以点击下方按钮重新加载；如果仍然失败，请切换到其他入口或稍后再试。 </p>
      {error.digest && <p className="text-[11px] text-[#86868b]">错误编号：{error.digest}</p>}
      <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
        <button type="button" onClick={reset} className="ui-btn h-9 bg-[#0071e3] px-4 text-sm font-semibold text-white transition hover:bg-[#0077ed]" > 重新加载页面 </button>
        <a href="/" className="ui-btn inline-flex h-9 items-center border border-black/[0.09] bg-white px-4 text-sm font-medium text-[#1d1d1f] transition hover:bg-black/[0.03]" >
          返回工作台首页
        </a>
      </div>
    </div>
  );
}
