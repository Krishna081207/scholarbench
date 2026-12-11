import { NextResponse } from "next/server";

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
    const upstream = await fetch(`${process.env.RUST_API_URL ?? "http://127.0.0.1:8080"}/documents`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ source: body.source, text: body.text }),
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
    const data: unknown = await upstream.json();
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "Could not reach the Rust ingestion service." }, { status: 502 });
  }
}
