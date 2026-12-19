import { NextResponse } from "next/server";
import { fetchBackend } from "../backend";

export const runtime = "nodejs";

export async function POST(request: Request) {
  try {
    const body: unknown = await request.json();
    if (
      typeof body !== "object" || body === null ||
      !("source" in body) || typeof body.source !== "string" ||
      !("text" in body) || typeof body.text !== "string" ||
      !body.source.trim() || !body.text.trim()
    ) {
      return NextResponse.json({ error: "Source and document text are required." }, { status: 400 });
    }
    const upstream = await fetchBackend("/documents", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: body.source, text: body.text }),
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
    const data = await upstream.json().catch(() => null);
    if (!upstream.ok) {
      const error = typeof data?.detail === "string" ? data.detail : "Could not index this document.";
      return NextResponse.json({ error }, { status: upstream.status });
    }
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "Could not reach the Rust ingestion service." }, { status: 502 });
  }
}
