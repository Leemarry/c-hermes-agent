import type { MetadataRoute } from "next";
export default function manifest(): MetadataRoute.Manifest {
  return {
    name: "知识抽屉 · 团队工作台",
    short_name: "知识抽屉",
    description: "整理团队资料，查找文件和历史版本，与同事协作。",
    start_url: "/",
    display: "standalone",
    background_color: "#fcfcfc",
    theme_color: "#ffffff",
    lang: "zh-CN",
    icons: [{ src: "/icon-192.png", sizes: "192x192", type: "image/png" }, { src: "/icon-512.png", sizes: "512x512", type: "image/png" }],
  };
}
