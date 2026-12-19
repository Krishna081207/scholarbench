# ScholarBench

[Open ScholarBench](https://scholarbench-iota.vercel.app/) · Requires Vercel sign-in and project access.

This project keeps the data plane in Rust and the RAG use cases in Python.

| Component | Responsibility |
| --- | --- |
| Rust / Axum | HTTP ingestion and search interface, text chunking, Ollama embeddings, Qdrant writes and queries |
| Rust agent | Retrieve from the same Qdrant collection and call Ollama's chat API |
| Python / LangGraph agent | Retrieve through Rust, then answer with LangChain's Ollama chat integration |
| Python evaluator | Run both agents on each JSONL case and report paired retrieval, answer, refusal, and latency checks |
| Next.js / TypeScript | Research workspace with publications search, PDF library, chat, source reader, and synthesis |
| Python / FastAPI and SQLite | PDF extraction and storage, library records, Crossref discovery, and the agent HTTP adapter |

The same Rust embedding endpoint is used for indexing and queries, so Python never creates vectors. The sample use case is an internal policy knowledge base.

## Requirements

- Rust toolchain
- Python 3.11+
- Node.js 20.9+
- Docker (for Qdrant)
- [Ollama](https://docs.ollama.com/) running locally

## Run

```powershell
docker compose up -d
ollama serve # run in its own terminal if Ollama is not already running
```

Once Ollama is listening, pull the models from another terminal:

```powershell
ollama pull nomic-embed-text
ollama pull llama3.2
```

Start the Rust API:

```powershell
cd rust-api
cargo run
```

Start the Python API from the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
python -m rag_eval ingest examples/documents.json
python -m rag_eval ask "How long are support logs kept?"
python -m rag_eval ask "How long are support logs kept?" --agent rust
python -m rag_eval evaluate examples/cases.jsonl --output report.json
python -m uvicorn rag_eval.api:app --host 127.0.0.1 --port 8000
```

Start Next.js:

```powershell
cd frontend
npm install
npm run dev -- --hostname 127.0.0.1
```

Open `http://127.0.0.1:3000` to search Crossref publication records or retrieve passages from your uploaded PDFs. Save publications to the library and attach a PDF to include them in chat. The library supports PDFs with selectable text, up to 20 MB and 300 pages per file. Run OCR separately for scanned files. Citations open extracted page text with the retrieved excerpt highlighted and offer the original PDF for download. Synthesis compares evidence from two to six selected papers. The existing plain-text workbench and paired evaluator are available at `/benchmark`.

Next.js route handlers forward requests to the local Rust and Python services. Set `RUST_API_URL` and `PYTHON_API_URL` in `frontend/.env.local` for nondefault ports. Set `SCHOLARBENCH_DB` on the Python process to choose the library database path (default `scholarbench.sqlite3` in the working directory). Original PDFs and extracted pages live in that database, and vectors live in Qdrant. Keep both when moving the workspace. This setup uses a single local library. `CROSSREF_MAILTO` is optional for catalog searches.

Ollama may already be running as a desktop service; run `ollama serve` only if it is not. The first ingestion creates the Qdrant collection with the embedding model's actual vector size.

## API

- `GET /health` — process health
- `POST /documents` — `{"source":"policy/logging","text":"..."}`; returns chunk count
- `POST /documents` also accepts `{"source":"pdf-…","pages":["first page","second page"]}` for page-aware indexing
- `POST /search` — accepts a query, limit, and optional source IDs; returns excerpts with source, chunk index, score, and a page number for PDFs
- `POST /agent` — `{"question":"..."}`; Rust retrieval and Ollama answer, returning answer and retrieved chunks
- Python `POST /ask` — `{"question":"...","agent":"python"}` or `"rust"`; accepts an optional source scope and question history, and returns the answer and retrieved chunks
- Python `POST /evaluate` — `{"cases":[...]}`; returns paired aggregate and per-case metrics

`POST /documents` uses stable point IDs for the same source and chunk position, so reingesting those chunks replaces them. For a real document replacement that shrinks or is deleted, add a source cleanup operation before relying on this API as a production index.

Environment variables: `BIND_ADDR` (default `127.0.0.1:8080`), `OLLAMA_URL` (default `http://127.0.0.1:11434`), `EMBED_MODEL` (default `nomic-embed-text`), `CHAT_MODEL` (default `llama3.2`), `QDRANT_URL` (default `http://127.0.0.1:6333`), `QDRANT_COLLECTION` (default `rag_harness`), and `RUST_API_URL` (default `http://127.0.0.1:8080`). Set them before launching the relevant process. A collection must use one embedding model; change the collection name when changing models.

## Evaluation contract

Each JSONL case has `question`, `expected_sources`, and `expected_answer_terms`. Optional `should_refuse` checks questions absent from the index. Each case runs through both agents, alternating their execution order across cases. Both agents use the same Rust embedding and Qdrant search path, `CHAT_MODEL`, retrieval limit of four, and system prompt. `retrieval_hit` means at least one expected source appeared among the retrieved chunks; mean reciprocal rank rewards an expected source appearing earlier; `answer_terms_pass` means every specified term appeared in the answer. Latency includes retrieval and generation for each agent.

These are transparent smoke metrics, not a semantic correctness or faithfulness guarantee. The report includes both answers so you can make a manual judgment. Use more representative cases and repeated runs before choosing an implementation; model warmup and system load can affect latency. The two paths compare orchestration overhead and behavior, not embedding or database performance.

The [UI brief](docs/ui-brief.md) defines the Figma handoff, including desktop and mobile frames and the metric display requirements.

## Test sequence

```powershell
cargo test --manifest-path rust-api/Cargo.toml
.\.venv\Scripts\python -m unittest discover -s tests -v
npm --prefix frontend run build
```

With the services running, run `.\.venv\Scripts\python tests/smoke_research.py --discover`. The smoke test uploads two sample PDFs, checks source scoping and page text, runs both runtimes, checks synthesis and paired evaluation, and exercises the live catalog. Use an isolated `SCHOLARBENCH_DB` and `QDRANT_COLLECTION` for the test stack to keep its fixture papers separate. Omit `--discover` to run without Crossref.

## References

- [Axum Router](https://docs.rs/axum/latest/axum/struct.Router.html)
- [Ollama embedding API](https://docs.ollama.com/api/embed)
- [Qdrant query API](https://api.qdrant.tech/api-reference/search/query-points)
- [LangGraph documentation](https://docs.langchain.com/oss/python/langgraph/overview)
