import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "RAG Workbench | Ingest, Ask & Evaluate",
  description:
    "A Rust and LangGraph RAG workbench for document ingestion, grounded answers, and benchmark evaluation.",
  applicationName: "RAG Workbench",
  keywords: ["RAG evaluation", "LangGraph", "LangChain", "Rust", "vector search"],
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
