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

### Accounts, chat and usage

The answer engine selector shows **Rust · Direct** for the Rust service that calls Ollama directly and **LangGraph · Workflow** for the Python retrieval and answer steps. Both use the same model, excerpts and instructions for the same search results. Neither engine sets answer length. Ask explicitly for a short answer or a detailed explanation with evidence. The Python process reuses its stateless graph and Rust HTTP connection pool. Restart the processes after changing model settings.

Each browser starts with a guest workspace tied to an HTTP-only session cookie for 30 days. Open **Usage & account → New account** to keep that workspace across devices. Signing in to an existing account leaves the guest workspace behind. **Sign out** revokes this browser's session. Anyone sharing a browser profile shares its current session.

Saved chat restores the last paper selection, engine, answers and citations. Follow-ups use up to three recent questions with the same paper selection. **Clear chat** removes saved turns and rejects late answers from that conversation. **Temporary chat** sends independent questions and keeps its own draft and answers in memory until refresh or clear. Switching modes preserves both drafts. **Reset synthesis** discards the current comparison.

**Remove embeddings** deletes the selected PDF's vectors in your workspace, including for citations pointing to the same file. The original PDF, extracted pages and past answers remain available. Use **Reindex PDF** to restore retrieval. **Usage & account** shows distinct library PDFs, pages, currently indexed PDF chunks, completed questions (including temporary and benchmark asks), and completed synthesis requests. Clearing chat preserves counts. Paired evaluation runs do not count as chat questions.

### Storage and service boundaries

Next.js forwards website requests to Python, which resolves the session before calling Rust. Set `PYTHON_API_URL` in `frontend/.env.local` and `RUST_API_URL` on the Python process for nondefault ports. Keep Rust and Qdrant private. Rust trusts the workspace header from Python. Headerless CLI requests only see the original CLI index.

Set `SCHOLARBENCH_DB` on Python to choose the account and session database (default `scholarbench.sqlite3`). Each workspace has a SQLite file in the adjacent `.workspaces` directory, e.g. `scholarbench.sqlite3.workspaces/`. Back up both and Qdrant together. Existing shared tables and unscoped vectors are left intact. No guest or account inherits shared data automatically. Re-upload the desired PDFs in the intended workspace. `CROSSREF_MAILTO` is optional.

Ollama may already be running as a desktop service; run `ollama serve` only if it is not. The first ingestion creates the Qdrant collection with the embedding model's actual vector size.

### Streaming and model startup

Ask and Synthesize display retrieved passages as soon as search completes, then render answer text as it arrives. The source panel distinguishes retrieved passages from numbered references in the answer. Switching conversations keeps each response in its original mode. Only completed model responses are eligible for saving and usage accounting.

Both engines request a 30-minute model keep-alive. Set `OLLAMA_KEEP_ALIVE` on Python and Rust to adjust the duration, for example `5m` on a memory-constrained machine. Set `$env:SCHOLARBENCH_WARMUP="1"` before starting Rust to load the chat model in the background. The backend Compose configuration enables this by default. Set it to `0` to load on first use. The Python service initializes its reusable graph and client at startup. The configured model must already be installed.

For an optimized local run, start Rust with `cargo run --release --manifest-path rust-api/Cargo.toml` from the repository root. Use matching model settings for both services. A model can still be evicted under memory pressure.

The default response for `POST /ask` and `POST /api/ask` remains JSON. Send `"stream": true` to receive server-sent events over POST. Each data frame contains a JSON object with one of the following fields.

| Field | Meaning |
| --- | --- |
| `hits` | Ordered passages used for inline citation numbers |
| `token` | Text to append to the current answer |
| `done` | Final response, including saved turn metadata where applicable |
| `error` | Terminal failure. Discard partial text and keep the draft for retry |

Retrying a completed saved request with the same ID can return just `done`. A connection that ends before `done` has no confirmed result. Reuse the same request ID when retrying. Configure any reverse proxy to pass through the stream without buffering it.

### Web paper search

Under **Discover → Search filters → Search in**, choose **Free PDFs** to search OpenAlex for publications with a DOI and a PDF link on a supported host. Use **Open PDF** to inspect the source or **Add PDF to library** to save the citation and index the text. **Ask this paper** restricts the next question to that one PDF. Some repository copies are preprints.

Choose **All subjects** to search Crossref across research fields or **My saved PDFs** to search inside up to 50 indexed PDFs in your library.

**Save citation** keeps metadata only. For Crossref, Europe PMC, and existing library entries, use **Find & add PDF** to look up an accessible copy by DOI. The backend checks arXiv identifiers, OpenAlex, and Semantic Scholar. If lookup fails, the citation stays in your library. Follow the publication link or search by title and attach a PDF you can access. Chat uses the indexed pages, never the citation alone.

The import endpoint is `POST /research/import?bookmark=<saved-paper-id>`. Include this route in any gateway allowlist. The backend resolves the DOI itself and checks HTTPS hosts on every redirect. Online imports use the same 20 MB, 300-page and extracted-text limits as local PDFs. Downloads happen on the Python server, so the Vercel request size limit only applies to manual uploads and files served through Vercel.

Choose **Health & biology** to search Europe PMC for life science papers and preprints with DOIs. For all three online searches, you can filter by publication year and sort by **Best match** or **Newest first**.

Install [Webcmd](https://github.com/agentrhq/webcmd) on the machine running the Python backend. Run `webcmd doctor` and `webcmd profile create scholarbench` as the same OS user that runs the backend. ScholarBench uses that profile for public, read-only searches and closes each search session when it finishes. The API accepts `provider=webcmd` on `GET /research/discover` with the existing `query`, `from_year`, and `sort` parameters.

### Vercel preview with Cloudflare Tunnel

Keep Deployment Protection enabled and use a separate demo database and Qdrant collection. This local account system has no password recovery or login rate limiting. Expired guest data is not automatically erased.

Protect the Python backend behind Cloudflare Access with a Service Auth policy. Configure the Vercel frontend's server-side `PYTHON_API_URL`, `CF_ACCESS_CLIENT_ID`, and `CF_ACCESS_CLIENT_SECRET`. Set the project root to `frontend`. A gateway must forward the ScholarBench session cookie and Set-Cookie response, and allow the Python routes `/documents`, `/ask`, `/evaluate`, and the research routes including `usage`, `account`, `logout`, `history`, `clear-chat`, `embeddings`, and `import`. Deploy matching versions of all three services together.

Vercel Functions cap each request and response body at 4.5 MB, including PDF uploads and downloads through the preview. Web search through Europe PMC needs Webcmd configured on the machine running Python.

#### Windows preview startup

The existing Windows demo can use [the preview monitor](ops/preview.py) and [its gateway](ops/gateway.py) with a temporary Cloudflare tunnel. This setup is specific to the linked ScholarBench demo. Keep Vercel sign-in enabled. The gateway checks the shared service credential and limits routes to the Python API. A temporary tunnel does not provide the availability of an always-on host.

Run [install-preview.ps1](ops/install-preview.ps1) with `-VercelEntry` pointing to the native `vercel.exe` and `-Team` set to the linked Vercel team. This requires the existing preview database, matching gateway secret, Qdrant data, Rust release build, Python virtual environment, Cloudflared, Ollama models and an authenticated Vercel CLI. Keep the preview data in `rust-api/target/scholarbench-preview` backed up before cleaning build artifacts. Qdrant stores the preview index under `%LOCALAPPDATA%\ScholarBench`.

The installer creates **ScholarBench Preview** in the current user's Startup folder and starts the monitor. It checks local services every 30 seconds between recovery attempts. Cloudflared reconnects after brief outages. If the tunnel exits, a replacement address requires a production-only `PYTHON_API_URL` update and a rebuild of the live deployment. This can take several minutes and uses Vercel build quota. Working tree changes are never uploaded by the monitor.

Check `rust-api/target/scholarbench-preview/monitor.log` for startup and recovery status. If Vercel login expires, sign back in with the CLI. To disable automatic startup, remove **ScholarBench Preview** from `shell:startup` and sign out of Windows. The site needs this user signed in and the PC awake and online.

### PDF retrieval

PDFs are indexed as 120-word windows with 20 words of overlap, bounded by page. Ingestion adds a window beginning at a numbered table or figure caption when the regular windows lack that starting point. Re-upload the same PDF to add these windows to an existing index.

For chat and library search, Rust retrieves a wider pool of vector matches and combines the vector ranking with a keyword ranking. An exact numbered caption mentioned in the current question takes priority within that pool. Both chat engines use this retrieval path. Synthesis continues to group passages by source for coverage across papers.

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

For page-level checks, add `expected_evidence` with a list of `{"source": "pdf-…", "page": 9}` objects using indexed source IDs and one-based page numbers. Optional `sources` limits both agents to the same indexed papers. The report records the first expected passage’s rank and checks whether the answer contains a numbered citation to any expected passage, with all numbered citations pointing to returned passages. Cases without `expected_evidence` are excluded from these two summary rates.

The report shows median and mean latency, which engine ran first, faster responses per engine, ties at millisecond precision, and identical answer pairs. Numeric citation markers are excluded from word counts and answer-term checks. A digits-only term must match a whole run of digits. A citation alone fails the evidence citation check. Refusals must match the requested sentence ignoring case and surrounding whitespace.

Read the paired answers before judging detail. A long answer can repeat irrelevant passages, and a citation can refer to an unrelated fact on the expected page. Cached prompts can favor whichever engine runs second. Repeat with the order reversed when comparing engines.

For the [worked engine comparison](docs/engine-comparison.md), use a disposable Python backend with its own database and Qdrant collection. Run the following from the repository root with the Python, Rust, Ollama and Qdrant services running.

```powershell
.\.venv\Scripts\python tests/compare_engines.py --base-url http://127.0.0.1:8000 --output report.json
```

The script uploads two synthetic PDFs in a fresh guest session, warms up both engines, then times eight questions twice with reversed order through `/ask`. It removes the fixture embeddings afterward. The guest PDFs and usage records remain in the test database. The output includes the text, questions, answers, ordered paper and page references, and elapsed seconds. Paper indices start at zero and pages start at one.

Add `--stream` to measure elapsed seconds to passages (`hits`), first answer text (`token`) and completion (`done`). The report groups signed Rust minus Python timings by question with each order shown separately. Negative values mean Rust reached that stage sooner. These are eight tasks repeated twice. Model caching and generation length can affect both runs. The [streaming results](docs/streaming.md) include local measurements through Python and Next.js.

The [UI brief](docs/ui-brief.md) defines the Figma handoff, including desktop and mobile frames and the metric display requirements.

## Test sequence

```powershell
cargo test --manifest-path rust-api/Cargo.toml
.\.venv\Scripts\python -m unittest discover -s tests -v
npm --prefix frontend run build
```

With the services running, run `.\.venv\Scripts\python tests/smoke_research.py --discover`. The smoke test uploads two sample PDFs, checks source scoping and page text, runs both runtimes, checks synthesis and paired evaluation, and exercises the live catalog. The smoke test also checks isolation across two clients, removal and reindexing. With Playwright and Edge installed, run `.\.venv\Scripts\python tests/browser_workspace.py --channel msedge` to test chat switching, account access, usage, and library controls. Use an isolated `SCHOLARBENCH_DB` and `QDRANT_COLLECTION` for the test stack to keep its fixture papers separate. Omit `--discover` to run without Crossref.

## References

- [Axum Router](https://docs.rs/axum/latest/axum/struct.Router.html)
- [Ollama embedding API](https://docs.ollama.com/api/embed)
- [Qdrant query API](https://api.qdrant.tech/api-reference/search/query-points)
- [LangGraph documentation](https://docs.langchain.com/oss/python/langgraph/overview)
