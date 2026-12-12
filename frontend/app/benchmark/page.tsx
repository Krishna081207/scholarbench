import Link from "next/link";
import { Workbench } from "../workbench";

export default function Benchmark() {
  return (
    <main className="shell">
      <header className="topbar">
        <Link className="brand" href="/">
          <span className="brandMark" aria-hidden="true">S</span> ScholarBench
        </Link>
        <span className="topTag">RUST + LANGGRAPH</span>
      </header>
      <section className="hero">
        <h1>Compare RAG agents</h1>
        <p>Index plain text, ask either runtime, and compare both in a paired evaluation.</p>
      </section>
      <Workbench />
    </main>
  );
}
