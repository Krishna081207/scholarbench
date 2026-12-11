# ScholarBench UI brief for Figma

## Purpose

Design a clear desktop and mobile interface for comparing two RAG agent runtimes. A user should be able to ingest a document, ask a question through Python or Rust, and inspect a paired evaluation without mistaking a simple benchmark score for a final quality verdict.

## Information architecture

1. **Overview:** what the system does and a compact architecture strip: Rust ingestion and embeddings → Qdrant → Python LangGraph or Rust agent → Python evaluation.
2. **Ingest:** source ID and plain-text document form, progress, chunk count, and recoverable error state.
3. **Ask:** Python/Rust runtime selector, question input, answer, retrieved sources with score and chunk text.
4. **Compare:** editable JSON cases, run action, two aligned metric cards, and paired answers per question. Show retrieval hit, mean reciprocal rank, answer-term check, refusal check, and mean latency.

## Design requirements

- Keep each metric's denominator and meaning accessible from the interface.
- Use color and text labels for pass/fail states; do not rely on color alone.
- Make per-case answers easy to compare side by side on desktop and stacked on mobile.
- Preserve keyboard navigation, visible focus, readable contrast, and semantic form labels.
- Keep the landing title and explanatory copy as server-rendered HTML for search engines.
- Use the existing green/cream visual identity as a starting point; improve hierarchy and spacing where needed.

## Deliverables

- Figma desktop and mobile frames for Overview, Ingest, Ask, and Compare.
- A small token set for color, type, spacing, radius, and component states.
- Components for runtime selection, metric card, source disclosure, paired answer, and error/success notice.
- Notes on how the Figma components map to the existing Next.js TypeScript files.
