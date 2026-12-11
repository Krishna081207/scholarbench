import { Workbench } from "./workbench";

export default function Home() {
  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="RAG Workbench home">
          <span className="brandMark">R</span>
          <span>RAG <strong>Workbench</strong></span>
        </a>
        <span className="topTag">RUST + LANGGRAPH</span>
      </header>

      <section className="hero" aria-labelledby="page-title">
        <div className="eyebrow"><span className="pulse" /> Retrieval and evaluation workspace</div>
        <h1 id="page-title">Build answers you can <em>trace.</em></h1>
        <p>
          Ingest documents through Rust, ask questions with LangGraph, and measure
          results against a repeatable benchmark. One place to see the whole RAG loop.
        </p>
      </section>

      <Workbench />

      <footer className="footer">
        <span>RAG Workbench</span>
        <span>Rust ingestion · Ollama embeddings · Qdrant search · LangGraph answers</span>
      </footer>
    </main>
  );
}
