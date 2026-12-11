"use client";

import { useState, type FormEvent } from "react";

type Tab = "ask" | "ingest" | "evaluate";
type AgentName = "python" | "rust";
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
type AgentSummary = {
  retrieval_hit_rate: number | null;
  mean_reciprocal_rank: number | null;
  answer_terms_pass_rate: number | null;
  refusal_pass_rate: number | null;
  mean_latency_ms: number;
  results: EvaluationRow[];
};
type EvaluationReport = { cases: number; agents: Record<AgentName, AgentSummary> };

const sampleCases = [
  { question: "How long are support application logs retained?", expected_sources: ["policy/logging"], expected_answer_terms: ["30 days"] },
  { question: "How often do production database backups run?", expected_sources: ["policy/backup"], expected_answer_terms: ["24 hours"] },
  { question: "How quickly must a critical incident be acknowledged?", expected_sources: ["policy/escalation"], expected_answer_terms: ["15 minutes"] },
  { question: "How long are security audit logs retained?", expected_sources: ["policy/logging"], expected_answer_terms: ["365 days"] },
  { question: "How often does the recovery team test a restore?", expected_sources: ["policy/backup"], expected_answer_terms: ["quarter"] },
  { question: "What is the company cafeteria menu on Friday?", should_refuse: true },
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
  const [agent, setAgent] = useState<AgentName>("python");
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
    await run(async () => setAskResult(await postJson<AskResult>("/api/ask", { question: question.trim(), agent })));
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
                <p>Choose an agent runtime. Both use Rust embeddings, Qdrant search, and the same Ollama chat model.</p></div>
              <form onSubmit={ask}>
                <fieldset className="agentPicker"><legend>Agent runtime</legend>
                  <label><input type="radio" name="agent" value="python" checked={agent === "python"} onChange={() => setAgent("python")} /><span><strong>Python</strong><small>LangGraph + LangChain</small></span></label>
                  <label><input type="radio" name="agent" value="rust" checked={agent === "rust"} onChange={() => setAgent("rust")} /><span><strong>Rust</strong><small>Axum orchestration</small></span></label>
                </fieldset>
                <label htmlFor="question">Your question</label>
                <div className="questionRow">
                  <input id="question" value={question} onChange={(event) => setQuestion(event.target.value)}
                    placeholder="How long are support logs kept?" minLength={1} maxLength={4096} required />
                  <button className="primaryButton" type="submit" disabled={busy}>{busy ? "Working…" : "Ask →"}</button>
                </div>
              </form>
              {askResult && <div className="resultBlock" aria-live="polite">
                <div className="resultLabel">AGENT ANSWER</div><p className="answerText">{askResult.answer}</p>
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
              <div className="panelHeading"><span className="stepNumber">03 / MEASURE</span><h3>Compare agent runtimes</h3>
                <p>Run every case through Python and Rust with the same index, embedding model, chat model, and prompt.</p></div>
              <form onSubmit={evaluate} className="stackedForm">
                <label htmlFor="cases">Benchmark cases <small>JSON array · up to 20 cases</small></label>
                <textarea id="cases" className="codeInput" value={casesText} onChange={(event) => setCasesText(event.target.value)} rows={11} spellCheck={false} required />
                <div className="formFooter"><span>Ingest the sample documents before running these cases.</span>
                  <button className="primaryButton" type="submit" disabled={busy}>{busy ? "Evaluating…" : "Run benchmark →"}</button></div>
              </form>
              {report && <div className="report" aria-live="polite">
                <div className="resultLabel">PAIRED EVALUATION · {report.cases} CASES PER AGENT</div>
                <div className="comparisonGrid">
                  {(["python", "rust"] as const).map((name) => <div className="agentCard" key={name}>
                    <div className="agentCardTitle"><span>{name === "python" ? "PY" : "RS"}</span><div><strong>{name === "python" ? "Python agent" : "Rust agent"}</strong><small>{name === "python" ? "LangGraph + LangChain" : "Axum + Ollama API"}</small></div></div>
                    <div className="metricLine"><span>Answer terms</span><strong>{percentage(report.agents[name].answer_terms_pass_rate)}</strong></div>
                    <div className="metricLine"><span>Retrieval hit</span><strong>{percentage(report.agents[name].retrieval_hit_rate)}</strong></div>
                    <div className="metricLine"><span>Mean reciprocal rank</span><strong>{report.agents[name].mean_reciprocal_rank?.toFixed(2) ?? "—"}</strong></div>
                    <div className="metricLine"><span>Refusal check</span><strong>{percentage(report.agents[name].refusal_pass_rate)}</strong></div>
                    <div className="metricLine"><span>Mean latency</span><strong>{(report.agents[name].mean_latency_ms / 1000).toFixed(1)}s</strong></div>
                  </div>)}
                </div>
                <p className="metricNote">These benchmark checks are a starting point. Review each answer before deciding which runtime performs better.</p>
                {report.agents.python.results.map((pythonRow, index) => {
                  const rustRow = report.agents.rust.results[index];
                  return <details key={`${pythonRow.question}-${index}`} className="caseItem">
                    <summary><span>{pythonRow.question}</span><span>Compare answers ↓</span></summary>
                    <div className="pairedAnswers"><div><b>PYTHON</b><p>{pythonRow.answer}</p><small>{pythonRow.latency_ms} ms · {pythonRow.retrieved_sources.join(", ") || "no sources"}</small></div>
                      <div><b>RUST</b><p>{rustRow.answer}</p><small>{rustRow.latency_ms} ms · {rustRow.retrieved_sources.join(", ") || "no sources"}</small></div></div>
                  </details>;
                })}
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
