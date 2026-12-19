"use client";

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { describeError, requestData, sourceUrl } from "./research-data";
import type { Answer, Hit, Paper } from "./research-data";

export type Passage = { hit: Hit; number?: number; from: "Ask" | "Synthesize" | "Discover" | "Library" };

export function HighlightedAnswer({
  result,
  open,
}: {
  result: Answer;
  open: (hit: Hit, number: number) => void;
}) {
  return <p className="research-answer">{result.answer.split(/(\[\d+\])/g).map((part, index) => {
    const number = /^\[(\d+)\]$/.exec(part)?.[1];
    const hit = number ? result.hits[Number(number) - 1] : undefined;
    if (number && hit) {
      return (
        <button className="inline-citation" key={index} type="button"
          aria-label={`Open citation ${number}`} onClick={() => open(hit, Number(number))}>
          {part}
        </button>
      );
    }
    return part;
  })}</p>;
}

export function CitationList({
  result,
  titleOf,
  open,
}: {
  result: Answer | undefined;
  titleOf: (source: string) => string;
  open: (hit: Hit, number: number) => void;
}) {
  const hits = result?.hits ?? [];
  const numbers = new Set(Array.from(result?.answer.matchAll(/\[(\d+)\]/g) ?? [], (match) => Number(match[1])));
  return (
    <section className="research-panel research-stack">
      <h2>Citations</h2>
      <p className="research-meta">{hits.length
        ? "Open a passage to check the answer against its source."
        : "Supporting passages will appear here after you ask a question."}</p>
      {hits.map((hit, index) => (
        <article className={numbers.has(index + 1) ? "research-evidence evidence-cited" : "research-evidence"} key={`${hit.source}:${hit.chunk_index}`}>
          <h3>[{index + 1}] {titleOf(hit.source)}</h3>
          <p className="research-meta">
            {hit.page ? `Page ${hit.page}` : `Passage ${hit.chunk_index + 1}`}
            {" · "}{numbers.has(index + 1) ? "Cited in answer" : "Retrieved"}
          </p>
          <button className="research-button secondary small" onClick={() => open(hit, index + 1)}>
            Open passage [{index + 1}]
          </button>
        </article>
      ))}
    </section>
  );
}

export function SourceReader({
  passage,
  paper,
  title,
  back,
}: {
  passage: Passage;
  paper?: Paper;
  title: string;
  back: () => void;
}) {
  const { hit } = passage;
  const [page, setPage] = useState(hit.page);
  const url = page ? sourceUrl("page", hit.source, page) : "";
  const [loaded, setLoaded] = useState<{ url: string; text?: string; error?: string }>();

  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    requestData<{ text: string }>(url, { signal: controller.signal }).then(
      ({ text }) => setLoaded({ url, text }),
      (error) => {
        if (!controller.signal.aborted) setLoaded({ url, error: describeError(error) });
      },
    );
    return () => controller.abort();
  }, [url]);

  const text = loaded?.url === url ? loaded?.text : undefined;
  const error = loaded?.url === url ? loaded?.error : undefined;
  const highlight = page === hit.page && hit.text ? text?.indexOf(hit.text) : undefined;
  let content: ReactNode = text || "This page has no selectable text.";
  if (text && highlight !== undefined && highlight >= 0) {
    content = <>{text.slice(0, highlight)}<mark>{hit.text}</mark>{text.slice(highlight + hit.text.length)}</>;
  }
  return (
    <div className="research-columns source-columns">
      <section className="research-reader">
        <div className="research-toolbar">
          <button className="research-button secondary small" onClick={back}>Back to {passage.from.toLowerCase()}</button>
          {page && <strong>Page {page}{paper?.page_count ? ` of ${paper.page_count}` : ""}</strong>}
          {paper?.pdf_url ? <a className="research-button secondary small" href={paper.pdf_url} target="_blank" rel="noreferrer">Open original PDF ↗</a>
            : paper?.source && <a className="research-button secondary small" href={sourceUrl("pdf", paper.source)}>Download PDF</a>}
        </div>
        <div className="research-sheet">
          <h2>{title}</h2>
          <p className="research-meta">{page ? "Extracted PDF page text" : "Indexed passage"}</p>
          <hr />
          {page ? (
            error ? <p role="alert" className="research-error">{error}</p> :
            text === undefined ? <p role="status">Loading page…</p> : <p>{content}</p>
          ) : <p><mark>{hit.text}</mark></p>}
          {page && paper?.page_count && (
            <div className="research-actions">
              <button className="research-button secondary small" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous page</button>
              <button className="research-button secondary small" disabled={page >= paper.page_count} onClick={() => setPage(page + 1)}>Next page</button>
            </div>
          )}
        </div>
      </section>
      <aside className="research-panel research-stack">
        <span className="research-badge">{passage.number ? `Citation [${passage.number}]` : "Source location"}</span>
        <h2>{hit.text ? "Supporting passage" : "Paper details"}</h2>
        {hit.text && <p className="research-quote">{hit.text}</p>}
        <p className="research-meta">{hit.page ? `Page ${hit.page}` : `Passage ${hit.chunk_index + 1}`}</p>
        {hit.page && hit.page !== page && (
          <button className="research-button secondary small" onClick={() => setPage(hit.page)}>Return to cited page</button>
        )}
      </aside>
    </div>
  );
}
