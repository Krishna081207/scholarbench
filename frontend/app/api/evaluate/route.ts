import { NextResponse } from "next/server";

export const runtime = "nodejs";

export async function POST(request: Request) {
  try {
    const body: unknown = await request.json();
    if (typeof body !== "object" || body === null || !("cases" in body) ||
        !Array.isArray(body.cases) || body.cases.length < 1 || body.cases.length > 20) {
      return NextResponse.json({ error: "Provide 1 to 20 benchmark cases." }, { status: 400 });
    }
    const upstream = await fetch(`${process.env.PYTHON_API_URL ?? "http://127.0.0.1:8000"}/evaluate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cases: body.cases }),
      cache: "no-store",
      signal: AbortSignal.timeout(300_000),
    });
    const data: unknown = await upstream.json();
    return NextResponse.json(data, { status: upstream.status });
  } catch {
    return NextResponse.json({ error: "Could not reach the evaluation service." }, { status: 502 });
  }
}
