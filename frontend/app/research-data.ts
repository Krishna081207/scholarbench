export type Agent = "python" | "rust";

export type Paper = {
  id: string;
  title: string;
  authors: string;
  year: number | null;
  doi: string | null;
  source: string | null;
  chunks: number | null;
  page_count: number | null;
  pdf_url: string | null;
};

export type Publication = Pick<Paper, "title" | "authors" | "year"> & {
  doi: string;
  venue: string;
  summary: string;
  pdf_url?: string;
};

export type Hit = {
  source: string;
  text: string;
  chunk_index: number;
  page?: number;
  score: number;
};

export type Answer = { answer: string; hits: Hit[] };
export type Turn = Answer & { question: string; agent: Agent };
export type SavedTurn = Turn & { id: string; sources: string[] | null };

export async function streamAnswer(payload: object, progress: (value: Answer) => void): Promise<Answer> {
  const response = await fetch("/api/ask", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, stream: true }),
  });
  if (!response.ok || !response.headers.get("content-type")?.startsWith("text/event-stream")) {
    const data = await response.json().catch(() => null);
    if (response.ok && typeof data?.answer === "string") return data;
    throw new Error(data?.error || "Could not generate an answer.");
  }
  if (!response.body) throw new Error("No response stream.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let answer = "";
  let hits: Hit[] = [];
  try {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) throw new Error("Answer interrupted. Please retry.");
      buffer += chunk.value;
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop()!;
      for (const frame of frames) {
        if (!frame.startsWith("data:")) continue;
        const event = JSON.parse(frame.slice(5));
        if (event.error) throw new Error(event.error);
        if (event.done) return event.done;
        if (event.hits) hits = event.hits;
        if (event.token) answer += event.token;
        progress({ hits, answer });
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}

export async function requestData<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(path, options);
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(typeof data?.error === "string" ? data.error : "The request could not be completed.");
  }
  return response.json() as Promise<T>;
}

export function postJson<T>(path: string, value: unknown): Promise<T> {
  return requestData<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(value),
  });
}

export function describeError(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong. Try again.";
}

export function sourceUrl(action: "page" | "pdf", source: string, page?: number) {
  const params = new URLSearchParams({ source });
  if (page !== undefined) params.set("page", String(page));
  return `/api/research/${action}?${params}`;
}

export const doiUrl = (doi: string) => `https://doi.org/${encodeURIComponent(doi).replace("%2F", "/")}`;
