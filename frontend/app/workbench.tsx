"use client";

import { useState, type FormEvent } from "react";

type Tab = "ask" | "ingest" | "evaluate";
type Hit = { source: string; text: string; chunk_index: number; score: number };
type AskResult = { answer: string; hits: Hit[] };
type IngestResult = { source: string; chunks: number };
type EvaluationRow = {
  question: string;
  answer: string;
  retrieved_sources: string[];
  retrieval_hit: boolean | null;
  answer_terms_pass: boolean | null;
  refusal_pass: boolean | null;
  latency_ms: number;
};
type EvaluationReport = {
  cases: number;
  retrieval_hit_rate: number | null;
  answer_terms_pass_rate: number | null;
  refusal_pass_rate: number | null;
  mean_latency_ms: number;
  results: EvaluationRow[];
};

const sampleCases = [
  { question: "How long are support application logs retained?", expected_sources: ["policy/logging"], expected_answer_terms: ["30 days"] },
  { question: "How often do production database backups run?", expected_sources: ["policy/backup"], expected_answer_terms: ["24 hours"] },
  { question: "How quickly must a critical incident be acknowledged?", expected_sources: ["policy/escalation"], expected_answer_terms: ["15 minutes"] },
];

async function postJson<T>(path: string, payload: unknown): Promise<T> {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data: unknown = await response.json();
  if (!response.ok) {
    const message = typeof data === "object" && data !== null && "error" in data && typeof data.error === "string"
      ? data.error : `Request failed (${response.status})`;
    throw new Error(message);
  }
  return data as T;
}

function percentage(value: number | null) {
  return value === null ? "—" : `${Math.round(value * 100)}%`;
}

export function Workbench() {
  const [tab, setTab] = useState<Tab>("ask");
  const [question, setQuestion] = useState("");
  const [source, setSource] = useState("");
  const [documentText, setDocumentText] = useState("");
  const [casesText, setCasesText] = useState(JSON.stringify(sampleCases, null, 2));
  const [askResult, setAskResult] = useState<AskResult | null>(null);
  const [ingestResult, setIngestResult] = useState<IngestResult | null>(null);
  const [report, setReport] = useState<EvaluationReport | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  function switchTab(next: Tab) {
    setTab(next);
    setError("");
  }

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await action(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Something went wrong."); }
    finally { setBusy(false); }
  }

  async function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAskResult(null);
    await run(async () => setAskResult(await postJson<AskResult>("/api/ask", { question: question.trim() })));
  }

  async function ingest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIngestResult(null);
    await run(async () => setIngestResult(await postJson<IngestResult>("/api/ingest", { source: source.trim(), text: documentText.trim() })));
  }

  async function evaluate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setReport(null);
    await run(async () => {
      const cases: unknown = JSON.parse(casesText);
      if (!Array.isArray(cases) || cases.length < 1 || cases.length > 20) {
        throw new Error("Enter a JSON array with 1 to 20 benchmark cases.");
      }
      setReport(await postJson<EvaluationReport>("/api/evaluate", { cases }));
    });
  }

  return (
    <section className="workspace" aria-label="RAG workbench">
      <div className="workspaceTop">
        <div>
          <span className="sectionKicker">THE WORKBENCH</span>
          <h2>From source to signal.</h2>
        </div>
        <div className="flow" aria-label="Workflow steps">
          <span>01 Ingest</span><b>→</b><span>02 Ask</span><b>→</b><span>03 Evaluate</span>
        </div>
      </div>

      <div className="panel">
        <div className="tabs" role="tablist" aria-label="Workbench tools">
          {(["ask", "ingest", "evaluate"] as const).map((item) => (
            <button key={item} type="button" role="tab" aria-selected={tab === item}
              className={tab === item ? "tab active" : "tab"} onClick={() => switchTab(item)}>
              <span className="tabIcon">{item === "ask" ? "⌕" : item === "ingest" ? "+" : "▤"}</span>
              {item === "ask" ? "Ask a question" : item === "ingest" ? "Ingest documents" : "Run evaluation"}
            </button>
          ))}
        </div>

        <div className="panelBody">
          {tab === "ask" && (
            <div role="tabpanel">
              <div className="panelHeading"><span className="stepNumber">02 / QUERY</span><h3>Ask your knowledge base</h3>
                <p>LangGraph retrieves the closest chunks and answers from the supplied context.</p></div>
              <form onSubmit={ask}>
                <label htmlFor="question">Your question</label>
                <div className="questionRow">
                  <input id="question" value={question} onChange={(event) => setQuestion(event.target.value)}
                    placeholder="How long are support logs kept?" minLength={1} maxLength={4096} required />
                  <button className="primaryButton" type="submit" disabled={busy}>{busy ? "Working…" : "Ask →"}</button>
                </div>
              </form>
              {askResult && <div className="resultBlock" aria-live="polite">
                <div className="resultLabel">ANSWER</div><p className="answerText">{askResult.answer}</p>
                <div className="sourcesHeading">RETRIEVED SOURCES <span>{askResult.hits.length} chunks</span></div>
                {askResult.hits.length ? <div className="sourceList">{askResult.hits.map((hit, index) =>
                  <details key={`${hit.source}-${hit.chunk_index}-${index}`} className="sourceItem">
                    <summary><span className="sourceName">{hit.source}</span><span>score {hit.score.toFixed(3)} · chunk {hit.chunk_index}</span></summary>
                    <p>{hit.text}</p>
                  </details>
                )}</div> : <p className="muted">No matching documents were found.</p>}
              </div>}
              {!askResult && <div className="emptyHint">Try a question after adding documents. The answer and retrieved sources will appear here.</div>}
            </div>
          )}

          {tab === "ingest" && (
            <div role="tabpanel">
              <div className="panelHeading"><span className="stepNumber">01 / INDEX</span><h3>Add a document</h3>
                <p>Rust splits the text, creates embeddings with Ollama, and stores vectors in Qdrant.</p></div>
              <form onSubmit={ingest} className="stackedForm">
                <label htmlFor="source">Source ID <small>A stable name such as policy/logging</small></label>
                <input id="source" value={source} onChange={(event) => setSource(event.target.value)}
                  placeholder="policy/logging" maxLength={256} required />
                <label htmlFor="document">Document text</label>
                <textarea id="document" value={documentText} onChange={(event) => setDocumentText(event.target.value)}
                  placeholder="Paste the document content here…" rows={8} required />
                <div className="formFooter"><span>Plain text · up to 1 MB</span>
                  <button className="primaryButton" type="submit" disabled={busy}>{busy ? "Indexing…" : "Ingest document →"}</button></div>
              </form>
              {ingestResult && <div className="successNotice" role="status">
                <span className="successDot">✓</span><div><strong>Document indexed</strong><p>{ingestResult.source} · {ingestResult.chunks} chunk{ingestResult.chunks === 1 ? "" : "s"} ready for search</p></div>
              </div>}
            </div>
          )}

          {tab === "evaluate" && (
            <div role="tabpanel">
              <div className="panelHeading"><span className="stepNumber">03 / MEASURE</span><h3>Test what your RAG returns</h3>
                <p>Run benchmark questions and inspect retrieval, answer terms, and response time.</p></div>
              <form onSubmit={evaluate} className="stackedForm">
                <label htmlFor="cases">Benchmark cases <small>JSON array · up to 20 cases</small></label>
                <textarea id="cases" className="codeInput" value={casesText} onChange={(event) => setCasesText(event.target.value)} rows={11} spellCheck={false} required />
                <div className="formFooter"><span>Ingest the sample documents before running these cases.</span>
                  <button className="primaryButton" type="submit" disabled={busy}>{busy ? "Evaluating…" : "Run benchmark →"}</button></div>
              </form>
              {report && <div className="report" aria-live="polite">
                <div className="resultLabel">EVALUATION REPORT · {report.cases} CASES</div>
                <div className="metrics">
                  <div><span>Retrieval hit</span><strong>{percentage(report.retrieval_hit_rate)}</strong></div>
                  <div><span>Answer terms</span><strong>{percentage(report.answer_terms_pass_rate)}</strong></div>
                  <div><span>Mean latency</span><strong>{(report.mean_latency_ms / 1000).toFixed(1)}s</strong></div>
                </div>
                {report.results.map((row, index) => <details key={`${row.question}-${index}`} className="caseItem">
                  <summary><span>{row.question}</span><span className={row.retrieval_hit === false || row.answer_terms_pass === false || row.refusal_pass === false ? "failPill" : "passPill"}>
                    {row.retrieval_hit === false || row.answer_terms_pass === false || row.refusal_pass === false ? "Review" : "Pass"}</span></summary>
                  <p>{row.answer}</p><small>Sources: {row.retrieved_sources.join(", ") || "none"} · {row.latency_ms} ms</small>
                </details>)}
              </div>}
            </div>
          )}
          {error && <div className="errorNotice" role="alert">{error}</div>}
        </div>
      </div>
      <div className="underPanel"><span><i /> Local-first workflow</span><span>Typed UI · visible sources · repeatable checks</span></div>
    </section>
  );
}
