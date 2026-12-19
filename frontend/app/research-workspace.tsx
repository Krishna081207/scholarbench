"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { describeError, doiUrl, postJson, requestData } from "./research-data";
import type { Agent, Answer, Hit, Paper, Publication, Turn } from "./research-data";
import { CitationList, HighlightedAnswer, SourceReader } from "./research-views";
import type { Passage } from "./research-views";
import "./research.css";

const modes = ["Discover", "Library", "Ask", "Sources", "Synthesize"] as const;
type Mode = typeof modes[number];
type Results = { scope: "catalog"; papers: Publication[] } | { scope: "library"; hits: Hit[] };
const hashFor = (mode: Mode) => `#${mode.toLowerCase()}`;

function Heading({ title, children }: { title: string; children: ReactNode }) {
  return <div className="research-heading"><h1>{title}</h1><p>{children}</p></div>;
}

// Each request retains the setters and version of the mode that started it.
function useConversation() {
  const [question, setQuestion] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [pendingQuestion, setPendingQuestion] = useState("");
  const [askError, setAskError] = useState("");
  const askVersion = useRef(0);
  return { question, setQuestion, turns, setTurns, pendingQuestion, setPendingQuestion,
    askError, setAskError, askVersion };
}

export function ResearchWorkspace() {
  const [mode, setMode] = useState<Mode>("Discover");
  const [papers, setPapers] = useState<Paper[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [libraryLoading, setLibraryLoading] = useState(true);
  const [libraryError, setLibraryError] = useState("");
  const [notice, setNotice] = useState("");
  const [uploading, setUploading] = useState("");
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState("");
  const [searchPending, setSearchPending] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<"catalog" | "library">("catalog");
  const [year, setYear] = useState("");
  const [sort, setSort] = useState("relevance");
  const [results, setResults] = useState<Results>();
  const [agent, setAgent] = useState<Agent>("python");
  const [temporaryChat, setTemporaryChat] = useState(false);
  const regular = useConversation();
  const temporary = useConversation();
  const { question, setQuestion, turns, setTurns, pendingQuestion, setPendingQuestion,
    askError, setAskError, askVersion } = temporaryChat ? temporary : regular;
  const pendingAnswer = Boolean(pendingQuestion);
  const [synthesisTopic, setSynthesisTopic] = useState("");
  const [synthesis, setSynthesis] = useState<Turn>();
  const [synthesisError, setSynthesisError] = useState("");
  const [synthesizing, setSynthesizing] = useState(false);
  const [passage, setPassage] = useState<Passage>();
  const fileInput = useRef<HTMLInputElement>(null);
  const synthesisVersion = useRef(0);
  const activeTurn = pendingAnswer ? undefined : turns.at(-1);

  function clearChat() {
    askVersion.current += 1;
    setTurns([]);
    setQuestion("");
    setPendingQuestion("");
    setAskError("");
    setPassage(undefined);
  }

  function toggleTemporaryChat() {
    setPassage(undefined);
    setTemporaryChat((current) => !current);
  }

  function clearSynthesis() {
    synthesisVersion.current += 1;
    setSynthesis(undefined);
    setSynthesisTopic("");
    setSynthesisError("");
    setSynthesizing(false);
    setPassage(undefined);
  }
  const titleOf = (source: string) => papers.find((paper) => paper.source === source)?.title ?? source;
  const selectedCount = selected.length;
  const pageCounts = new Map(papers.map((paper) => [paper.source, paper.page_count]));
  const selectedPages = selected.reduce((total, source) => total + (pageCounts.get(source) ?? 0), 0);

  async function loadLibrary(signal?: AbortSignal) {
    setLibraryLoading(true);
    setLibraryError("");
    try {
      const library = await requestData<Paper[]>("/api/research/library", { signal });
      setPapers(library);
      setSelected([...new Set(library.flatMap(({ source }) => source ? [source] : []))].slice(0, 50));
    } catch (error) {
      if (!signal?.aborted) setLibraryError(describeError(error));
    } finally {
      if (!signal?.aborted) setLibraryLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void loadLibrary(controller.signal);
    const sync = () => setMode(modes.find((item) => hashFor(item) === window.location.hash) ?? "Discover");
    sync();
    window.addEventListener("hashchange", sync);
    return () => {
      controller.abort();
      window.removeEventListener("hashchange", sync);
    };
  }, []);

  function go(next: Mode) {
    if (window.location.hash !== hashFor(next)) window.location.hash = hashFor(next);
    setMode(next);
    window.scrollTo(0, 0);
  }

  function openPassage(hit: Hit, from: Passage["from"], number?: number) {
    setPassage({ hit, from, number });
    go("Sources");
  }

  function addPaper(paper: Paper) {
    setPapers((current) => [...current.filter(({ id }) => id !== paper.id), paper]
      .sort((left, right) => left.title.localeCompare(right.title)));
  }

  async function search(event: FormEvent) {
    event.preventDefault();
    const value = query.trim();
    if (!value || searchPending) return;
    setSearchPending(true);
    setSearchError("");
    setResults(undefined);
    try {
      if (scope === "catalog") {
        const params = new URLSearchParams({ query: value, sort });
        if (year) params.set("from_year", year);
        const found = await requestData<Publication[]>(`/api/research/discover?${params}`);
        setResults({ scope, papers: found });
      } else {
        const sources = [...new Set(papers.flatMap(({ source }) => source ? [source] : []))].slice(0, 50);
        const result = await postJson<{ hits: Hit[] }>("/api/research/search-library", { query: value, sources });
        const bestBySource = new Map<string, Hit>();
        for (const hit of result.hits) {
          if (!bestBySource.has(hit.source)) bestBySource.set(hit.source, hit);
        }
        setResults({ scope, hits: [...bestBySource.values()] });
      }
    } catch (error) {
      setSearchError(describeError(error));
    } finally {
      setSearchPending(false);
    }
  }

  async function bookmark(publication: Publication) {
    setSaving(publication.doi);
    setSearchError("");
    try {
      addPaper(await postJson<Paper>("/api/research/bookmark", publication));
    } catch (error) {
      setSearchError(describeError(error));
    } finally {
      setSaving("");
    }
  }

  async function upload(files: File[], bookmarkId?: string) {
    if (!files.length || uploading) return;
    setUploadErrors([]);
    setNotice("");
    const failures: string[] = [];
    let successes = 0;
    for (const file of files) {
      setUploading(file.name);
      try {
        if (!/\.pdf$/i.test(file.name) || file.size > 20 * 1024 * 1024) {
          throw new Error("Choose a PDF file 20 MB or smaller.");
        }
        const params = new URLSearchParams({ filename: file.name });
        if (bookmarkId) params.set("bookmark", bookmarkId);
        const paper = await requestData<Paper>(`/api/research/upload?${params}`, { method: "POST", body: file });
        addPaper(paper);
        const source = paper.source;
        if (source) {
          setSelected((current) => current.includes(source) || current.length >= 50 ? current : [...current, source]);
        }
        successes += 1;
      } catch (error) {
        failures.push(`${file.name} — ${describeError(error)}`);
      }
    }
    if (successes) setNotice(`${successes} PDF${successes === 1 ? "" : "s"} ready to ask.`);
    setUploadErrors(failures);
    setUploading("");
  }

  async function ask(event: FormEvent) {
    event.preventDefault();
    const value = question.trim();
    if (!value || !selectedCount || pendingAnswer) return;
    const version = ++askVersion.current;
    setPendingQuestion(value);
    setAskError("");
    try {
      const result = await postJson<Answer>("/api/ask", {
        question: value, agent, sources: selected, history: temporaryChat ? [] : turns.slice(-3).map((turn) => turn.question),
      });
      if (version !== askVersion.current) return;
      setTurns((current) => [...current, { ...result, question: value, agent }]);
      setQuestion("");
    } catch (error) {
      if (version === askVersion.current) setAskError(describeError(error));
    } finally {
      if (version === askVersion.current) {
        setPendingQuestion("");
      }
    }
  }

  async function synthesize(event: FormEvent) {
    event.preventDefault();
    const topic = synthesisTopic.trim();
    if (!topic || selectedCount < 2 || selectedCount > 6 || synthesizing) return;
    const version = ++synthesisVersion.current;
    setSynthesis(undefined);
    setSynthesizing(true);
    setSynthesisError("");
    try {
      const question = `Compare what the papers say about: ${topic}\nSeparate agreements, differences, and evidence gaps. Cite evidence for each claim.`;
      const result = await postJson<Answer>("/api/ask", {
        question, agent, sources: selected, group_by_source: true,
      });
      if (version === synthesisVersion.current) setSynthesis({ ...result, question: topic, agent });
    } catch (error) {
      if (version === synthesisVersion.current) setSynthesisError(describeError(error));
    } finally {
      if (version === synthesisVersion.current) setSynthesizing(false);
    }
  }

  const agentField = (
    <label className="research-field engine-field">
      Answer engine
      <select value={agent} onChange={(event) => setAgent(event.target.value as Agent)}>
        <option value="python">Python · LangGraph</option><option value="rust">Rust</option>
      </select>
    </label>
  );
  const resultCount = results?.scope === "catalog" ? results.papers.length : results?.hits.length;
  const libraryReady = papers.some((paper) => paper.source);

  return (
    <div className="research-app">
      <header className="research-header">
        <div className="research-header-inner">
          <a className="research-brand" href={hashFor("Discover")} onClick={(event) => { event.preventDefault(); go("Discover"); }}>
            <span className="brandMark" aria-hidden="true">S</span> ScholarBench
          </a>
          <span className="research-mobile-label">Research workspace</span>
          <nav aria-label="Research modes">
            {modes.map((item) => (
              <a key={item} href={hashFor(item)} aria-current={item === mode ? "page" : undefined}
                onClick={(event) => { event.preventDefault(); go(item); }}>{item}</a>
            ))}
          </nav>
        </div>
      </header>

      <main className="research-main">
        {mode === "Discover" && <>
          <Heading title="Discover papers">Search a topic or question, then add relevant papers to your library.</Heading>
          <form id="paper-search" className="research-panel research-stack" onSubmit={search}>
            <label className="research-field" htmlFor="research-query">Search by topic, title, or research question</label>
            <div className="research-actions fill-input">
              <input id="research-query" maxLength={500} value={query} onChange={(event) => setQuery(event.target.value)}
                placeholder="What helps reduce missed evidence in long papers?" required />
              <button className="research-button" disabled={searchPending}>{searchPending ? "Searching…" : "Search papers"}</button>
            </div>
          </form>
          <div className="research-columns discover-columns">
            <aside className="research-panel research-stack">
              <h2>Refine results</h2>
              <label className="research-field">Search in
                <select form="paper-search" value={scope} onChange={(event) => { setScope(event.target.value as typeof scope); setResults(undefined); setSearchError(""); }} disabled={searchPending}>
                  <option value="catalog">Publications</option><option value="library">My library</option>
                </select>
              </label>
              {scope === "catalog" ? <>
                <label className="research-field">Published since
                  <input form="paper-search" type="number" min={1600} max={new Date().getUTCFullYear()} value={year} onChange={(event) => setYear(event.target.value)} placeholder="Any year" />
                </label>
                <label className="research-field">Sort by
                  <select form="paper-search" value={sort} onChange={(event) => setSort(event.target.value)}>
                    <option value="relevance">Relevance</option><option value="newest">Newest</option>
                  </select>
                </label>
              </> : <p className="research-meta">Searches text in up to 50 indexed PDFs.</p>}
            </aside>
            <section className="research-stack" aria-label="Paper search results" aria-busy={searchPending}>
              {searchError && <p className="research-error" role="alert">{searchError}</p>}
              {results && <h2 aria-live="polite">{resultCount} {resultCount === 1 ? "paper" : "papers"} found</h2>}
              {!results && !searchPending && !searchError && <p className="research-meta">Search publications or find matching passages in PDFs you’ve uploaded.</p>}
              {results && resultCount === 0 && <p className="research-meta">Try different search terms or add PDFs to your library.</p>}
              {results?.scope === "catalog" && <>
                <p className="research-meta">Publication records from Crossref</p>
                {results.papers.map((paper) => {
                  const saved = papers.some(({ doi }) => doi === paper.doi);
                  return <article className="research-panel research-stack" key={paper.doi}>
                    <h3>{paper.title}</h3>
                    <p className="research-meta">{[paper.authors, paper.year, paper.venue].filter(Boolean).join(" · ")}</p>
                    {paper.summary && <p>{paper.summary}</p>}
                    <div className="research-actions apart">
                      <a className="research-badge" href={doiUrl(paper.doi)} target="_blank" rel="noreferrer">Publication page</a>
                      <button className="research-button secondary small" disabled={Boolean(saving)} onClick={() => saved ? go("Library") : void bookmark(paper)}>
                        {saved ? "View in library" : saving === paper.doi ? "Saving…" : "Save paper"}
                      </button>
                    </div>
                  </article>;
                })}
              </>}
              {results?.scope === "library" && results.hits.map((hit) => (
                <article className="research-panel research-stack" key={hit.source}>
                  <h3>{titleOf(hit.source)}</h3><p>{hit.text}</p>
                  <button className="research-button secondary small" onClick={() => openPassage(hit, "Discover")}>
                    Open {hit.page ? `page ${hit.page}` : "passage"}
                  </button>
                </article>
              ))}
            </section>
          </div>
        </>}

        {mode === "Library" && <>
          <Heading title="Paper library">Upload PDFs and choose which papers ScholarBench should use in chat.</Heading>
          <div className="research-columns library-columns">
            <div className="research-stack">
              <section className="research-panel research-stack">
                <h2>Add PDFs</h2>
                <div className="research-drop research-stack" onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => { event.preventDefault(); void upload(Array.from(event.dataTransfer.files)); }}>
                  <h3>Drop research papers here</h3>
                  <p className="research-meta">Choose PDFs with selectable text, up to 20 MB each.</p>
                  <input ref={fileInput} type="file" multiple accept=".pdf,application/pdf" hidden onChange={(event) => {
                    void upload(Array.from(event.currentTarget.files ?? []));
                    event.currentTarget.value = "";
                  }} />
                  <button className="research-button" disabled={Boolean(uploading) || libraryLoading} onClick={() => fileInput.current?.click()}>Choose PDFs</button>
                </div>
              </section>
              {(uploading || notice || uploadErrors.length > 0) && <section className="research-panel research-stack">
                <h2>Recent uploads</h2>
                {uploading && <p role="status">Indexing {uploading}…</p>}
                {notice && <p role="status" className="research-badge">{notice}</p>}
                {uploadErrors.length > 0 && <ul className="research-error" role="alert">{uploadErrors.map((error) => <li key={error}>{error}</li>)}</ul>}
              </section>}
            </div>
            <section className="research-panel research-stack">
              <h2>Working collection</h2>
              <p className="research-meta">{selectedCount} selected · {selectedPages} pages</p>
              <button className="research-button" disabled={!selectedCount} onClick={() => go("Ask")}>Ask these papers</button>
              {libraryLoading && <p role="status">Loading your library…</p>}
              {libraryError && <><p className="research-error" role="alert">{libraryError}</p><button className="research-button secondary small" onClick={() => void loadLibrary()}>Retry library</button></>}
              {!papers.length && !libraryLoading && !libraryError && <p className="research-meta">Upload a PDF or save a publication from Discover.</p>}
              {papers.map((paper) => (
                <article className="research-paper-row research-stack" key={paper.id}>
                  <h3>{paper.title}</h3>
                  <p className="research-meta">{[paper.authors, paper.year, paper.page_count ? `${paper.page_count} pages · Ready` : "PDF needed"].filter(Boolean).join(" · ")}</p>
                  {paper.source ? <div className="research-actions">
                    <label className="research-check">
                      <input type="checkbox" checked={selected.includes(paper.source)} disabled={pendingAnswer || synthesizing || (selectedCount >= 50 && !selected.includes(paper.source))} onChange={(event) => {
                        const source = paper.source;
                        if (!source) return;
                        const checked = event.currentTarget.checked;
                        setSelected((current) => checked ? [...new Set([...current, source])] : current.filter((id) => id !== source));
                      }} /> Include in chat<span className="research-sr-only">: {paper.title}</span>
                    </label>
                    <button className="research-button secondary small" onClick={() => {
                      if (paper.source) openPassage({ source: paper.source, page: 1, chunk_index: 0, score: 0, text: "" }, "Library");
                    }}>View source</button>
                  </div> : <div className="research-actions">
                    {paper.doi && <a className="research-badge" href={doiUrl(paper.doi)} target="_blank" rel="noreferrer">Publication page</a>}
                    <label className="research-attach">Attach PDF
                      <input type="file" accept=".pdf,application/pdf" disabled={Boolean(uploading)} onChange={(event) => {
                        void upload(Array.from(event.currentTarget.files ?? []), paper.id);
                        event.currentTarget.value = "";
                      }} />
                    </label>
                  </div>}
                </article>
              ))}
            </section>
          </div>
        </>}

        {mode === "Ask" && <>
          <Heading title="Ask your papers">{selectedCount ? `Working collection · ${selectedCount} ${selectedCount === 1 ? "paper" : "papers"} in scope` : "Choose indexed papers in Library to start a conversation."}</Heading>
          <div className="research-columns ask-columns">
            <section className="research-panel research-stack">
              <div className="research-actions apart"><h2>Conversation</h2><button type="button" className="research-button secondary small" onClick={clearChat}>Clear chat</button>{agentField}</div>
              <label className="research-check"><input type="checkbox" checked={temporaryChat} onChange={toggleTemporaryChat} /> Temporary chat</label>
              {temporaryChat && <p className="research-meta">Each question stands alone. Switching modes keeps both drafts and conversations until you clear them or reload. The document library is still shared.</p>}
              {!turns.length && !pendingQuestion && <p className="research-meta">Ask about a finding, method, or claim in your selected papers.</p>}
              {!selectedCount && <button className="research-button secondary" onClick={() => go("Library")}>{libraryReady ? "Select papers" : "Add PDFs"}</button>}
              {turns.map((turn, index) => (
                <article className="research-stack" key={index}>
                  <div className="research-evidence"><span className="research-speaker">You</span><p><strong>{turn.question}</strong></p></div>
                  <span className="research-speaker">ScholarBench · {turn.agent === "python" ? "LangGraph" : "Rust"}</span>
                  <HighlightedAnswer result={turn} open={(hit, number) => openPassage(hit, "Ask", number)} />
                  {(pendingAnswer || index < turns.length - 1) && turn.hits.length > 0 && <details className="research-past-citations"><summary>Passages for this answer</summary>
                    <CitationList result={turn} titleOf={titleOf} open={(hit, number) => openPassage(hit, "Ask", number)} />
                  </details>}
                </article>
              ))}
              {pendingQuestion && <div className="research-evidence"><span className="research-speaker">You</span><p>{pendingQuestion}</p><p role="status">Looking for supporting passages…</p></div>}
              {askError && <p role="alert" className="research-error">{askError}</p>}
              <form className="research-actions fill-input research-composer" onSubmit={ask}>
                <label className="research-sr-only" htmlFor="research-question">Question</label>
                <input id="research-question" value={question} disabled={pendingAnswer} onChange={(event) => setQuestion(event.target.value)} maxLength={1000}
                  placeholder={temporaryChat ? "Ask an independent question…" : turns.length ? "Ask a follow-up…" : "Ask a question…"} required />
                <button className="research-button" disabled={!selectedCount || pendingAnswer}>{pendingAnswer ? "Asking…" : "Send"}</button>
              </form>
            </section>
            <div className="research-stack">
              <CitationList result={activeTurn} titleOf={titleOf} open={(hit, number) => openPassage(hit, "Ask", number)} />
              <button className="research-button secondary" onClick={() => { if (activeTurn) setSynthesisTopic(activeTurn.question); go("Synthesize"); }}>Compare evidence</button>
            </div>
          </div>
        </>}

        {mode === "Sources" && <>
          <Heading title="Source reader">{passage ? titleOf(passage.hit.source) : "Open a citation or a paper to inspect its source."}</Heading>
          {passage ? <SourceReader key={`${passage.from}:${passage.hit.source}:${passage.hit.chunk_index}:${passage.hit.page}`}
            passage={passage} paper={papers.find((paper) => paper.source === passage.hit.source)}
            title={titleOf(passage.hit.source)} back={() => go(passage.from)} /> :
            <button className="research-button secondary" onClick={() => go("Library")}>Open the library</button>}
        </>}

        {mode === "Synthesize" && <>
          <Heading title="Synthesize evidence">Compare what your papers support, where they differ, and which questions remain open.</Heading>
          <div className="research-columns synthesis-columns">
            <section className="research-panel research-stack">
              <div className="research-actions apart"><h2>Evidence comparison</h2><button type="button" className="research-button secondary small" onClick={clearSynthesis}>Reset synthesis</button>{agentField}</div>
              <p className="research-meta">{selectedCount} selected · Choose two to six indexed papers in Library.</p>
              {(selectedCount < 2 || selectedCount > 6) && <button className="research-button secondary small" onClick={() => go("Library")}>Change paper selection</button>}
              <form className="research-stack" onSubmit={synthesize}>
                <label className="research-field" htmlFor="synthesis-topic">Research question</label>
                <input id="synthesis-topic" value={synthesisTopic} onChange={(event) => setSynthesisTopic(event.target.value)} maxLength={850} required />
                <button className="research-button" disabled={selectedCount < 2 || selectedCount > 6 || synthesizing}>{synthesizing ? "Comparing…" : "Compare papers"}</button>
              </form>
              {synthesisError && <p role="alert" className="research-error">{synthesisError}</p>}
              {synthesis && <div className="research-evidence research-stack">
                <h3>{synthesis.question}</h3>
                <p className="research-meta">Retrieved passages from {new Set(synthesis.hits.map(({ source }) => source)).size} papers</p>
                <HighlightedAnswer result={synthesis} open={(hit, number) => openPassage(hit, "Synthesize", number)} />
              </div>}
            </section>
            <div className="research-stack">
              <CitationList result={synthesis} titleOf={titleOf} open={(hit, number) => openPassage(hit, "Synthesize", number)} />
              <button className="research-button secondary" onClick={() => go("Discover")}>Find more papers</button>
            </div>
          </div>
        </>}
        <footer className="research-footer"><Link href="/benchmark">Agent benchmark</Link></footer>
      </main>
    </div>
  );
}
