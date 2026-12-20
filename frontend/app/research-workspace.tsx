"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { describeError, doiUrl, postJson, requestData, streamAnswer } from "./research-data";
import type { Agent, Answer, Hit, Paper, Publication, SavedTurn, Turn } from "./research-data";
import { CitationList, HighlightedAnswer, SourceReader } from "./research-views";
import type { Passage } from "./research-views";
import { WorkspaceAccount, type Usage } from "./workspace-account";
import "./research.css";

const modes = ["Discover", "Library", "Ask", "Sources", "Synthesize"] as const;
const engineNames: Record<Agent, string> = { python: "LangGraph · Workflow", rust: "Rust · Direct" };
type Mode = typeof modes[number];
const searchOptions = {
  openalex: { label: "Free PDFs", hint: "Find papers on OpenAlex that you can read for free." },
  catalog: { label: "All subjects", hint: "Search Crossref across all fields. Some papers require a subscription." },
  webcmd: { label: "Health & biology", hint: "Search Europe PMC for medical and life science papers, including preprints." },
  library: { label: "My saved PDFs", hint: "Search inside up to 50 PDFs that are ready to use in your library." },
};
type SearchScope = keyof typeof searchOptions;
type Results = { scope: Exclude<SearchScope, "library">; papers: Publication[] } | { scope: "library"; hits: Hit[] };
type ChatState = {
  question: string;
  turns: SavedTurn[];
  pendingQuestion: string;
  partial?: Turn;
  error: string;
};
const emptyChat: ChatState = { question: "", turns: [], pendingQuestion: "", error: "" };

const hashFor = (mode: Mode) => `#${mode.toLowerCase()}`;

function Heading({ title, children }: { title: string; children: ReactNode }) {
  return <div className="research-heading"><h1>{title}</h1><p>{children}</p></div>;
}

export function ResearchWorkspace({ pdfLimit }: { pdfLimit: { bytes: number; label: string } }) {
  const [mode, setMode] = useState<Mode>("Discover");
  const [papers, setPapers] = useState<Paper[]>([]);
  const [selection, setSelection] = useState<string[] | null>(null);
  const [libraryLoading, setLibraryLoading] = useState(true);
  const [libraryError, setLibraryError] = useState("");
  const [notice, setNotice] = useState("");
  const [uploading, setUploading] = useState("");
  const [uploadErrors, setUploadErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState("");
  const [importing, setImporting] = useState("");
  const [importErrors, setImportErrors] = useState<Record<string, string>>({});
  const [searchPending, setSearchPending] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [query, setQuery] = useState("");
  const [scope, setScope] = useState<SearchScope>("openalex");
  const [year, setYear] = useState("");
  const [sort, setSort] = useState("relevance");
  const [results, setResults] = useState<Results>();
  const [agent, setAgent] = useState<Agent>("python");
  const [usage, setUsage] = useState<Usage>();
  const usageVersion = useRef(0);
  const [usageError, setUsageError] = useState("");
  const [indexing, setIndexing] = useState("");
  const [temporary, setTemporary] = useState(false);
  const [savedChat, setSavedChat] = useState(emptyChat);
  const [tempChat, setTempChat] = useState(emptyChat);
  const [clearing, setClearing] = useState(false);
  const { question, turns, pendingQuestion, partial, error: askError } = temporary ? tempChat : savedChat;
  const setChat = temporary ? setTempChat : setSavedChat;
  const pendingAnswer = !!pendingQuestion;
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const [synthesisTopic, setSynthesisTopic] = useState("");
  const [synthesis, setSynthesis] = useState<Turn>();
  const [synthesisError, setSynthesisError] = useState("");
  const [synthesizing, setSynthesizing] = useState(false);
  const [passage, setPassage] = useState<Passage>();
  const fileInput = useRef<HTMLInputElement>(null);
  const chatRequest = useRef<{ id: string; fingerprint: string } | null>(null);
  const savedVersion = useRef(0);
  const tempVersion = useRef(0);
  const synthesisVersion = useRef(0);
  const activeTurn = pendingAnswer ? partial : turns.at(-1);

  async function clearChat() {
    if (temporary) {
      tempVersion.current++;
      setTempChat(emptyChat);
      setPassage(undefined);
      return;
    }
    if (!window.confirm("Clear saved chat and citations? Your PDFs and usage totals will stay.")) return;
    savedVersion.current++;
    chatRequest.current = null;
    setClearing(true);
    try {
      const { version } = await postJson<{ version: number }>("/api/research/clear-chat", {});
      setUsage(current => current && { ...current, version });
      setSavedChat(emptyChat);
      setPassage(undefined);
    } catch (error) {
      setSavedChat(current => ({ ...current, pendingQuestion: "", error: describeError(error) }));
    } finally {
      setClearing(false);
    }
  }

  function clearSynthesis() {
    synthesisVersion.current++;
    setSynthesis(undefined);
    setSynthesisTopic("");
    setSynthesisError("");
    setSynthesizing(false);
    setPassage(undefined);
  }

  async function refreshUsage() {
    const version = ++usageVersion.current;
    try {
      const latest = await requestData<Usage>("/api/research/usage");
      if (version !== usageVersion.current) return;
      setUsage(current => current ? { ...latest, version: current.version } : latest);
      setUsageError("");
    } catch (error) {
      if (version === usageVersion.current) setUsageError(describeError(error));
    }
  }

  async function changeIndex(source: string, indexed: boolean) {
    if (!indexed && !window.confirm("Remove embeddings for this PDF from search and chat? The file and past answers will stay.")) return;
    setIndexing(source);
    setLibraryError("");
    try {
      const params = new URLSearchParams({ source, indexed: String(indexed) });
      await postJson("/api/research/embeddings?" + params, {});
      setSelection(current => !current ? null : indexed
        ? [...new Set([...current, source])].slice(0, 50) : current.filter(id => id !== source));
      setResults(undefined);
      setNotice(indexed ? "PDF indexed." : "Embeddings removed. You can still read the PDF.");
      await Promise.all([loadLibrary(), refreshUsage()]);
    } catch (error) {
      setLibraryError(describeError(error));
    } finally {
      setIndexing("");
    }
  }
  const titleOf = (source: string) => papers.find((paper) => paper.source === source)?.title ?? source;
  const pageCounts = new Map(papers.filter(paper => paper.chunks).map((paper) => [paper.source, paper.page_count]));
  const available = [...pageCounts.keys()].filter((source) => source !== null);
  const selected = (selection ?? available.slice(0, 50)).filter((source) => pageCounts.has(source));
  const selectedCount = selected.length;
  const selectedPages = selected.reduce((total, source) => total + (pageCounts.get(source) ?? 0), 0);

  async function loadLibrary(signal?: AbortSignal) {
    setLibraryLoading(true);
    setLibraryError("");
    try {
      const library = await requestData<Paper[]>("/api/research/library", { signal });
      setPapers(library);
    } catch (error) {
      if (!signal?.aborted) setLibraryError(describeError(error));
    } finally {
      if (!signal?.aborted) setLibraryLoading(false);
    }
  }

  async function loadHistory(signal?: AbortSignal) {
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const saved = await requestData<SavedTurn[]>("/api/research/history", { signal });
      if (signal?.aborted) return;
      setSavedChat(current => ({ ...current, turns: saved }));
      const latest = saved.at(-1);
      if (latest) {
        setSelection((current) => current ?? latest.sources);
        setAgent(latest.agent);
      }
    } catch (error) {
      if (!signal?.aborted) setHistoryError(describeError(error));
    } finally {
      if (!signal?.aborted) setHistoryLoading(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    // Establish one session before the parallel library and history requests.
    const signal = controller.signal;
    void requestData<Usage>("/api/research/usage", { signal }).then(data => {
      if (signal.aborted) return;
      setUsage(data);
      void loadLibrary(signal);
      void loadHistory(signal);
    }).catch(error => { if (!signal.aborted) setUsageError(describeError(error)); });
    const onAccountChange = (event: StorageEvent) => {
      if (event.key === "scholar-account-change") window.location.reload();
    };
    window.addEventListener("storage", onAccountChange);
    const sync = () => setMode(modes.find((item) => hashFor(item) === window.location.hash) ?? "Discover");
    sync();
    window.addEventListener("hashchange", sync);
    return () => {
      controller.abort();
      window.removeEventListener("storage", onAccountChange);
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
    if (paper.source) void refreshUsage();
    setPapers((current) => [...current.filter(({ id }) => id !== paper.id)
      .map(item => paper.source && item.source === paper.source ? { ...item, chunks: paper.chunks } : item), paper]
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
      if (scope !== "library") {
        const params = new URLSearchParams({ query: value, sort });
        if (scope !== "catalog") params.set("provider", scope);
        if (year) params.set("from_year", year);
        const found = await requestData<Publication[]>(`/api/research/discover?${params}`);
        setResults({ scope, papers: found });
      } else {
        const sources = available.slice(0, 50);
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

  async function importPdf(record: Publication | Paper) {
    const doi = record.doi;
    if (!doi || importing) return;
    setImporting(doi);
    setImportErrors((current) => ({ ...current, [doi]: "" }));
    try {
      const saved = "id" in record ? record : await postJson<Paper>("/api/research/bookmark", record);
      addPaper(saved);
      const params = new URLSearchParams({ bookmark: saved.id });
      const indexed = await postJson<Paper>(`/api/research/import?${params}`, {});
      addPaper(indexed);
      const source = indexed.source;
      if (source) {
        setSelection((current) => !current || current.includes(source) || current.length >= 50 ? current : [...current, source]);
      }
    } catch (error) {
      setImportErrors((current) => ({ ...current, [doi]: describeError(error) }));
    } finally {
      setImporting("");
    }
  }

  function paperActions(record: Publication | Paper) {
    const saved = "id" in record ? record : papers.find(({ doi }) => doi === record.doi);
    const source = saved?.source;
    const pdf = saved?.pdf_url || record.pdf_url;
    const doi = record.doi;
    const busy = !!(indexing || saving || importing || uploading || libraryLoading);
    return <>
      <div className="research-actions">
        {source && !saved?.chunks ? <button className="research-button secondary small" disabled={busy}
          onClick={() => void changeIndex(source, true)}>{indexing === source ? "Indexing…" : "Reindex PDF"}</button>
          : source ? <button className="research-button small" disabled={pendingAnswer || synthesizing || historyLoading}
          onClick={() => { setSelection([source]); go("Ask"); }}>Ask this paper</button>
          : doi && <button className="research-button small" disabled={busy} onClick={() => void importPdf(saved ?? record)}>
            {importing === doi ? "Finding and indexing PDF…" : pdf ? "Add PDF to library" : "Find & add PDF"}
          </button>}
        {pdf && <a className="research-button secondary small" href={pdf} target="_blank" rel="noreferrer">Open PDF ↗</a>}
        {doi && <a className="research-button secondary small" href={doiUrl(doi)} target="_blank" rel="noreferrer">Publication ↗</a>}
        {!("id" in record) && <button className="research-button secondary small" disabled={busy && !saved}
          onClick={() => saved ? go("Library") : void bookmark(record)}>
          {saved ? "View in library" : saving === doi ? "Saving…" : "Save citation"}
        </button>}
      </div>
      {doi && !source && importing === doi && <p className="research-meta" role="status">Looking for an open copy and indexing its pages for chat. This can take a few minutes.</p>}
      {doi && !source && importErrors[doi] && <p className="research-error" role="alert">
        {importErrors[doi]} <a className="research-badge" target="_blank" rel="noreferrer"
          href={`https://scholar.google.com/scholar?q=${encodeURIComponent('"' + record.title + '"')}`}>Search by title ↗</a>
      </p>}
    </>;
  }

  async function upload(files: File[], bookmarkId?: string) {
    if (!files.length || uploading || indexing) return;
    setUploadErrors([]);
    setNotice("");
    const failures: string[] = [];
    let successes = 0;
    for (const file of files) {
      setUploading(file.name);
      try {
        if (!/\.pdf$/i.test(file.name) || file.size > pdfLimit.bytes) {
          throw new Error(`Choose a PDF file ${pdfLimit.label} or smaller.`);
        }
        const params = new URLSearchParams({ filename: file.name });
        if (bookmarkId) params.set("bookmark", bookmarkId);
        const paper = await requestData<Paper>(`/api/research/upload?${params}`, { method: "POST", body: file });
        addPaper(paper);
        const source = paper.source;
        if (source) {
          setSelection((current) => !current || current.includes(source) || current.length >= 50 ? current : [...current, source]);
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
    if (!value || !selectedCount || pendingAnswer || historyLoading || historyError || clearing || !usage) return;
    const counter = temporary ? tempVersion : savedVersion;
    const version = ++counter.current;
    setChat(current => ({ ...current, pendingQuestion: value, partial: undefined, error: "" }));
    try {
      const fingerprint = JSON.stringify([value, agent, selected]);
      if (!temporary && chatRequest.current?.fingerprint !== fingerprint) {
        chatRequest.current = { id: crypto.randomUUID(), fingerprint };
      }
      const result = await streamAnswer({
        question: value, agent, sources: selected, temporary,
        chat_request_id: temporary ? undefined : chatRequest.current?.id,
        chat_version: usage.version,
      }, update => {
        if (counter.current === version) {
          setChat(current => ({ ...current, partial: { ...update, question: value, agent } }));
        }
      });
      void refreshUsage();
      if (counter.current !== version) return;
      if (!temporary) chatRequest.current = null;
      const turn: SavedTurn = temporary
        ? { ...result, question: value, agent, id: crypto.randomUUID(), sources: selected }
        : result as SavedTurn;
      setChat(current => ({
        ...current, question: "", pendingQuestion: "", partial: undefined,
        turns: current.turns.some(item => item.id === turn.id) ? current.turns : [...current.turns, turn],
      }));
    } catch (error) {
      if (counter.current === version) {
        setChat(current => ({ ...current, error: describeError(error), pendingQuestion: "", partial: undefined }));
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
      const result = await streamAnswer({
        question, agent, sources: selected, group_by_source: true,
      }, update => {
        if (version === synthesisVersion.current) setSynthesis({ ...update, question: topic, agent });
      });
      void refreshUsage();
      if (version === synthesisVersion.current) setSynthesis({ ...result, question: topic, agent });
    } catch (error) {
      if (version === synthesisVersion.current) {
        setSynthesis(undefined);
        setSynthesisError(describeError(error));
      }
    } finally {
      if (version === synthesisVersion.current) setSynthesizing(false);
    }
  }

  const agentField = (
    <label className="research-field engine-field">
      Answer engine
      <select value={agent} disabled={historyLoading} onChange={(event) => setAgent(event.target.value as Agent)}>
        <option value="python">{engineNames.python}</option><option value="rust">{engineNames.rust}</option>
      </select>
    </label>
  );
  const resultCount = results?.scope === "library" ? results.hits.length : results?.papers.length;
  const libraryReady = available.length > 0;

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
          {usage && <WorkspaceAccount usage={usage} />}
        </div>
      </header>

      {usageError && <div role="alert" className="research-panel research-error">{usageError} <button className="research-button secondary small" onClick={() => window.location.reload()}>Reload workspace</button></div>}
      <main className="research-main" inert={!usage}>
        {mode === "Discover" && <>
          <Heading title="Discover papers">Find a paper, add its PDF to your library, then ask questions with page citations.</Heading>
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
              <h2>Search filters</h2>
              <label className="research-field">Search in
                <select form="paper-search" value={scope} aria-describedby="search-scope-hint" onChange={(event) => { setScope(event.target.value as typeof scope); setResults(undefined); setSearchError(""); }} disabled={searchPending}>
                  {Object.entries(searchOptions).map(([value, option]) => (
                    <option key={value} value={value}>{option.label}</option>
                  ))}
                </select>
              </label>
              <p className="research-meta" id="search-scope-hint">{searchOptions[scope].hint}</p>
              {scope !== "library" && <>
                <label className="research-field">Published since
                  <input form="paper-search" type="number" min={1600} max={new Date().getUTCFullYear()} value={year} onChange={(event) => setYear(event.target.value)} placeholder="Any year" />
                </label>
                <label className="research-field">Sort by
                  <select form="paper-search" value={sort} onChange={(event) => setSort(event.target.value)}>
                    <option value="relevance">Best match</option><option value="newest">Newest first</option>
                  </select>
                </label>
              </>}
            </aside>
            <section className="research-stack" aria-label="Paper search results" aria-busy={searchPending}>
              {searchError && <p className="research-error" role="alert">{searchError}</p>}
              {results && <h2 aria-live="polite">{resultCount} {resultCount === 1 ? "paper" : "papers"} found</h2>}
              {!results && !searchPending && !searchError && <p className="research-meta">Search publications or find matching passages in PDFs you’ve uploaded.</p>}
              {results && resultCount === 0 && <p className="research-meta">{results.scope === "openalex"
                ? `No free PDFs found. Try “${searchOptions.catalog.label}” or “${searchOptions.webcmd.label}” under “Search in”.`
                : "Try different search terms or add PDFs to your library."}</p>}
              {results && results.scope !== "library" && <>
                <p className="research-meta">{results.scope === "openalex" ? "Open PDF links from OpenAlex · Some copies are preprints."
                  : results.scope === "webcmd" ? "Papers from Europe PMC" : "Publication records from Crossref"}</p>
                {results.papers.map((paper) => {
                  return <article className="research-panel research-stack" key={paper.doi}>
                    <h3>{paper.title}</h3>
                    <p className="research-meta">{[paper.authors, paper.year, paper.venue].filter(Boolean).join(" · ")}</p>
                    {paper.summary && <p>{paper.summary}</p>}
                    {paperActions(paper)}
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
          <Heading title="Paper library">Find open PDFs for saved citations, upload your own copies, or choose papers for chat.</Heading>
          <div className="research-columns library-columns">
            <div className="research-stack">
              <section className="research-panel research-stack">
                <h2>Add PDFs</h2>
                <div className="research-drop research-stack" onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => { event.preventDefault(); void upload(Array.from(event.dataTransfer.files)); }}>
                  <h3>Drop research papers here</h3>
                  <p className="research-meta">Choose PDFs with selectable text, up to {pdfLimit.label} each.</p>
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
                  <p className="research-meta">{[paper.authors, paper.year, paper.page_count ? `${paper.page_count} ${paper.page_count === 1 ? "page" : "pages"} · ${paper.chunks ? paper.chunks === 1 ? "1 embedding" : paper.chunks + " embeddings" : "Not indexed"}` : "PDF needed"].filter(Boolean).join(" · ")}</p>
                  {paperActions(paper)}
                  {paper.source ? <div className="research-actions">
                    {paper.chunks && <label className="research-check">
                      <input type="checkbox" checked={selected.includes(paper.source)} disabled={pendingAnswer || synthesizing || (selectedCount >= 50 && !selected.includes(paper.source))} onChange={(event) => {
                        const source = paper.source;
                        if (!source) return;
                        const checked = event.currentTarget.checked;
                        setSelection(checked ? [...selected, source] : selected.filter((id) => id !== source));
                      }} /> Include in chat<span className="research-sr-only">: {paper.title}</span>
                    </label>}
                    {paper.chunks && <button className="research-button secondary small"
                      disabled={!!(indexing || uploading || importing || savedChat.pendingQuestion || tempChat.pendingQuestion || synthesizing || searchPending)}
                      onClick={() => void changeIndex(paper.source!, false)}>
                      {indexing === paper.source ? "Removing…" : "Remove embeddings"}
                    </button>}
                    <button className="research-button secondary small" onClick={() => {
                      if (paper.source) openPassage({ source: paper.source, page: 1, chunk_index: 0, score: 0, text: "" }, "Library");
                    }}>View source</button>
                  </div> : <div className="research-actions">
                    <label className="research-attach">Attach PDF
                      <input type="file" accept=".pdf,application/pdf" disabled={Boolean(uploading || importing)} onChange={(event) => {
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
          <Heading title="Ask your papers">{selectedCount === 1 ? titleOf(selected[0]) : selectedCount ? `Working collection · ${selectedCount} papers in scope` : "Choose indexed papers in Library to start a conversation."}</Heading>
          <div className="research-columns ask-columns">
            <section className="research-panel research-stack">
              <div className="research-actions apart"><h2>Conversation</h2>
                <button type="button" className="research-button secondary small" disabled={historyLoading || clearing} onClick={() => void clearChat()}>Clear chat</button>{agentField}
              </div>
              <label className="research-check">
                <input type="checkbox" checked={temporary} disabled={clearing} onChange={() => { setTemporary(!temporary); setPassage(undefined); }} /> Temporary chat
              </label>
              <p className="research-meta">{temporary
                ? "Each question stands alone. These messages disappear on refresh. Your usage count still updates."
                : "Chat is saved in this workspace. Switching modes keeps each conversation and draft separate."}</p>
              {historyLoading && <p role="status">Loading chat history…</p>}
              {historyError && <>
                <p className="research-error" role="alert">{historyError}</p>
                <button className="research-button secondary small" onClick={() => void loadHistory()}>Retry history</button>
              </>}
              {!turns.length && !pendingQuestion && !historyLoading && !historyError && <p className="research-meta">Ask about a finding, method, or claim in your selected papers.</p>}
              {!selectedCount && <button className="research-button secondary" onClick={() => go("Library")}>{libraryReady ? "Select papers" : "Add PDFs"}</button>}
              {turns.map((turn, index) => (
                <article className="research-stack" key={turn.id}>
                  <div className="research-evidence"><span className="research-speaker">You</span><p><strong>{turn.question}</strong></p></div>
                  <span className="research-speaker">ScholarBench · {engineNames[turn.agent]}</span>
                  <HighlightedAnswer result={turn} open={(hit, number) => openPassage(hit, "Ask", number)} />
                  {(pendingAnswer || index < turns.length - 1) && turn.hits.length > 0 && <details className="research-past-citations"><summary>Passages for this answer</summary>
                    <CitationList result={turn} titleOf={titleOf} open={(hit, number) => openPassage(hit, "Ask", number)} />
                  </details>}
                </article>
              ))}
              {pendingQuestion && <>
                <div className="research-evidence"><span className="research-speaker">You</span><p>{pendingQuestion}</p></div>
                <p className="research-meta" role="status">{partial ? "Writing answer…" : "Looking for supporting passages…"}</p>
                {partial && <HighlightedAnswer result={partial} open={(hit, number) => openPassage(hit, "Ask", number)} />}
              </>}
              {askError && <p role="alert" className="research-error">{askError}</p>}
              <form className="research-actions fill-input research-composer" onSubmit={ask}>
                <label className="research-sr-only" htmlFor="research-question">Question</label>
                <input id="research-question" value={question} disabled={pendingAnswer || clearing} onChange={(event) => {
                    const text = event.target.value;
                    setChat(current => ({ ...current, question: text }));
                  }} maxLength={1000}
                  placeholder={temporary ? "Ask an independent question…" : turns.length ? "Ask a follow-up…" : "Ask a question…"} required />
                <button className="research-button" disabled={!selectedCount || pendingAnswer || clearing || historyLoading || Boolean(historyError)}>{pendingAnswer ? "Asking…" : "Send"}</button>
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
                <p className="research-meta">{engineNames[synthesis.agent]} · Retrieved passages from {new Set(synthesis.hits.map(({ source }) => source)).size} papers</p>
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
