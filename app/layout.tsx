import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI 废文件清理助手",
  description: "本地识别 AI 生成过程中的预览、渲染、日志与早期版本，安全移入废纸篓并支持撤销。",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
