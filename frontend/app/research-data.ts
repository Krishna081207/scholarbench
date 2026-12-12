export type Agent = "python" | "rust";

export type Paper = {
  id: string;
  title: string;
  authors: string;
  year: number | null;
  doi: string | null;
  source: string | null;
  page_count: number | null;
};

export type Publication = Pick<Paper, "title" | "authors" | "year"> & {
  doi: string;
  venue: string;
  summary: string;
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
