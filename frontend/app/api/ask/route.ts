import { NextResponse } from "next/server";

export const runtime = "nodejs";

export async function POST(request: Request) {
  try {
    const body: unknown = await request.json();
    if (typeof body !== "object" || body === null || !("question" in body) ||
        typeof body.question !== "string" || !body.question.trim() ||
        !("agent" in body) || (body.agent !== "python" && body.agent !== "rust")) {
      return NextResponse.json({ error: "A question is required." }, { status: 400 });
    }
    const upstream = await fetch(`${process.env.PYTHON_API_URL ?? "http://127.0.0.1:8000"}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: body.question, agent: body.agent }),
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
    const data: unknown = await upstream.json();
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "Could not reach the LangGraph service." }, { status: 502 });
  }
}
