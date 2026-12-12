import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ScholarBench | Research Workspace",
  description:
    "Find research papers, build a PDF library, ask questions, and verify answers against cited pages.",
  applicationName: "ScholarBench",
  keywords: ["RAG evaluation", "LangGraph", "LangChain", "Rust", "vector search"],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
