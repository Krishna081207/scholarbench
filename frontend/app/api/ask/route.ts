import { NextResponse } from "next/server";

export const runtime = "nodejs";

export async function POST(request: Request) {
  try {
    const body: unknown = await request.json().catch(() => null);
    if (typeof body !== "object" || body === null || !("question" in body) ||
        typeof body.question !== "string" || !body.question.trim() ||
        !("agent" in body) || (body.agent !== "python" && body.agent !== "rust")) {
      return NextResponse.json({ error: "A question is required." }, { status: 400 });
    }
    const sources = "sources" in body ? body.sources : undefined;
    const history = "history" in body ? body.history : undefined;
    if ((sources !== undefined && (!Array.isArray(sources) || sources.length > 50 ||
         sources.some((source) => typeof source !== "string"))) ||
        (history !== undefined && (!Array.isArray(history) || history.length > 3 ||
         history.some((question) => typeof question !== "string")))) {
      return NextResponse.json({ error: "Invalid source selection or question history." }, { status: 400 });
    }
    const upstream = await fetch(`${process.env.PYTHON_API_URL ?? "http://127.0.0.1:8000"}/ask`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        question: body.question, agent: body.agent, sources, history,
        group_by_source: "group_by_source" in body && body.group_by_source === true,
      }),
      cache: "no-store",
      signal: AbortSignal.timeout(120_000),
    });
    const data = await upstream.json().catch(() => null);
    if (!upstream.ok) {
      const error = typeof data?.detail === "string" ? data.detail : "Could not generate an answer.";
      return NextResponse.json({ error }, { status: upstream.status });
    }
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "Could not reach the LangGraph service." }, { status: 502 });
  }
}
