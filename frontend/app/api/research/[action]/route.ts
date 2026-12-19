import { fetchBackend } from "../../backend";
import { pdfLimit } from "../../../pdf-limit";

export const runtime = "nodejs";

const readable = ["library", "page", "pdf", "discover", "history", "usage"];
const writable = ["upload", "bookmark", "import", "search-library", "account", "logout", "clear-chat", "embeddings"];

async function forward(request: Request, context: { params: Promise<{ action: string }> }) {
  const { action } = await context.params;
  const allowed = request.method === "GET" ? readable : writable;
  if (!allowed.includes(action)) {
    return Response.json({ error: "This research endpoint does not exist." }, { status: 404 });
  }
  if (action === "upload" && Number(request.headers.get("content-length")) > pdfLimit.bytes) {
    return Response.json({ error: `PDFs must be ${pdfLimit.label} or smaller.` }, { status: 413 });
  }
  if (request.method === "POST" && request.headers.get("sec-fetch-site") === "cross-site") {
    return Response.json({ error: "Cross-site form submission blocked." }, { status: 403 });
  }
  const search = new URL(request.url).search;
  const options: RequestInit & { duplex?: "half" } = {
    method: request.method,
    cache: "no-store",
    signal: AbortSignal.timeout(action === "upload" || action === "import" || action === "embeddings" ? 300_000 : 120_000),
  };
  if (request.method === "POST") {
    options.headers = { "Content-Type": action === "upload" ? "application/pdf" : "application/json" };
    options.body = request.body;
    options.duplex = "half";
  }
  try {
    const upstream = await fetchBackend(`/research/${action}${search}`, options);
    if (!upstream.ok) {
      const failure = await upstream.json().catch(() => ({}));
      const error = typeof failure.detail === "string" ? failure.detail : "The research request could not be completed.";
      return Response.json({ error }, { status: upstream.status });
    }
    const headers = new Headers({ "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff" });
    for (const name of ["Content-Type", "Content-Disposition"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(upstream.body, { headers, status: upstream.status });
  } catch {
    return Response.json({ error: "Could not reach the research service." }, { status: 502 });
  }
}

export const GET = forward;
export const POST = forward;
