"""Research library, PDF extraction, and publication discovery."""

import hashlib
import io
import json
import logging
import os
import re
import sqlite3
import subprocess
from contextlib import closing
from html import unescape

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from starlette.concurrency import run_in_threadpool

from rag_eval.__main__ import api_post
from rag_eval.workspaces import workspace_path
from rag_eval.browser_search import search_papers
from rag_eval.open_papers import DOI_PATTERN, MAX_PDF_BYTES, find_pdf, search_open_papers


router = APIRouter()
logger = logging.getLogger(__name__)
MAX_PAGES = 300
MAX_TEXT_BYTES = 1_000_000
SOURCE_PATTERN = re.compile(r"pdf-[a-f0-9]{64}")
PAPER_COLUMNS = """id, title, authors, year, doi, source, page_count,
    (SELECT chunks FROM embeddings WHERE embeddings.source = papers.source) AS chunks,
    (SELECT url FROM pdf_origins WHERE pdf_origins.source = papers.source) AS pdf_url"""


class Bookmark(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    authors: str = Field(default="", max_length=500)
    year: int | None = Field(default=None, ge=1000, le=9999)
    doi: str = Field(min_length=1, max_length=250)


class LibrarySearch(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    sources: list[str] = Field(max_length=50)


def library_db() -> sqlite3.Connection:
    db = sqlite3.connect(workspace_path())
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS activity (
            id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER DEFAULT 0,
            questions INTEGER DEFAULT 0, syntheses INTEGER DEFAULT 0
        );
        INSERT OR IGNORE INTO activity (id) VALUES (1);
        CREATE TABLE IF NOT EXISTS embeddings (
            source TEXT PRIMARY KEY, chunks INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS files (
            source TEXT PRIMARY KEY, pdf BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pdf_origins (
            source TEXT PRIMARY KEY, url TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pages (
            source TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL,
            PRIMARY KEY (source, page)
        );
        CREATE TABLE IF NOT EXISTS papers (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, authors TEXT NOT NULL DEFAULT '',
            year INTEGER, doi TEXT, source TEXT, page_count INTEGER
        );
        CREATE TABLE IF NOT EXISTS chat_turns (
            sequence INTEGER PRIMARY KEY,
            request_id TEXT UNIQUE NOT NULL,
            question TEXT NOT NULL,
            agent TEXT NOT NULL,
            sources TEXT NOT NULL,
            answer TEXT NOT NULL,
            hits TEXT NOT NULL
        );
    """)
    return db


def chat_turn(row: sqlite3.Row) -> dict:
    return {
        "id": row["request_id"], "question": row["question"], "agent": row["agent"],
        "sources": json.loads(row["sources"]), "answer": row["answer"], "hits": json.loads(row["hits"]),
    }


@router.get("/research/history")
def chat_history() -> JSONResponse:
    with closing(library_db()) as db:
        turns = [chat_turn(row) for row in db.execute("SELECT * FROM chat_turns ORDER BY sequence")]
    return JSONResponse(turns, headers={"Cache-Control": "no-store"})


@router.get("/research/usage")
def usage(request: Request) -> dict:
    with closing(library_db()) as db:
        row = db.execute("""
            SELECT version, questions, syntheses,
                (SELECT count(*) FROM files) AS pdfs,
                (SELECT count(*) FROM pages) AS pages,
                (SELECT coalesce(sum(chunks), 0) FROM embeddings) AS embeddings
            FROM activity
        """).fetchone()
        return {**dict(row), "username": request.state.username}


@router.post("/research/clear-chat")
def clear_chat() -> dict:
    with closing(library_db()) as db, db:
        db.execute("DELETE FROM chat_turns")
        db.execute("UPDATE activity SET version = version + 1")
        return {"version": db.execute("SELECT version FROM activity").fetchone()[0]}


def saved_turn(db: sqlite3.Connection, request_id: str, question: str, agent: str, sources: list[str] | None) -> dict | None:
    row = db.execute("SELECT * FROM chat_turns WHERE request_id = ?", (request_id,)).fetchone()
    if row is None:
        return None
    turn = chat_turn(row)
    if (turn["question"], turn["agent"], turn["sources"]) != (question, agent, sources):
        raise HTTPException(409, "This chat request ID is already in use.")
    return turn


def paper_row(db: sqlite3.Connection, paper_id: str) -> dict:
    row = db.execute(f"SELECT {PAPER_COLUMNS} FROM papers WHERE id = ?", (paper_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Paper not found.")
    return dict(row)


def extract_pages(pdf: bytes) -> list[str]:
    if not pdf.startswith(b"%PDF-"):
        raise HTTPException(422, "Choose a valid PDF file.")
    try:
        reader = PdfReader(io.BytesIO(pdf))
        if reader.is_encrypted:
            raise HTTPException(422, "Upload an unlocked PDF.")
        if len(reader.pages) > MAX_PAGES:
            raise HTTPException(413, f"PDFs may contain up to {MAX_PAGES} pages.")
        pages = [" ".join(page.extract_text().split()) for page in reader.pages]
    except (PdfReadError, ValueError, RecursionError, IndexError, KeyError, TypeError) as exc:
        raise HTTPException(422, "This PDF could not be read.") from exc
    if not any(pages):
        raise HTTPException(422, "No selectable text was found. Run OCR on scanned pages and try again.")
    if sum(len(page.encode()) for page in pages) > MAX_TEXT_BYTES:
        raise HTTPException(413, "Split this PDF into smaller documents to index its text.")
    return pages


def index_pages(db: sqlite3.Connection, source: str, pages: list[str]) -> None:
    try:
        result = api_post("/documents", {"source": source, "pages": pages})
    except httpx.HTTPError as exc:
        raise HTTPException(502, "PDF text could not be indexed. Check the Rust, Ollama, and Qdrant services and retry.") from exc
    db.execute("INSERT OR REPLACE INTO embeddings VALUES (?, ?)", (source, result["chunks"]))


@router.post("/research/embeddings")
def change_embeddings(source: str, indexed: bool) -> dict:
    with closing(library_db()) as db, db:
        pages = db.execute("SELECT text FROM pages WHERE source = ? ORDER BY page", (source,)).fetchall()
        if not pages:
            raise HTTPException(404, "PDF not found.")
        if indexed:
            index_pages(db, source, [row["text"] for row in pages])
        else:
            try:
                api_post("/documents/remove", {"source": source})
            except httpx.HTTPError as exc:
                raise HTTPException(502, "Could not remove embeddings. Try again.") from exc
            db.execute("DELETE FROM embeddings WHERE source = ?", (source,))
        return {"indexed": indexed}


def store_pdf(pdf: bytes, filename: str, bookmark: str | None, *, pdf_url: str | None = None) -> dict:
    source = "pdf-" + hashlib.sha256(pdf).hexdigest()
    paper_id = bookmark or source
    with closing(library_db()) as db:
        if bookmark:
            paper = paper_row(db, bookmark)
            if paper["source"] and paper["source"] != source:
                raise HTTPException(409, "This paper already has a different PDF.")
        existing = db.execute("SELECT text FROM pages WHERE source = ? ORDER BY page", (source,)).fetchall()
        pages = [row["text"] for row in existing] if existing else extract_pages(pdf)
        with db:
            index_pages(db, source, pages)
            if not existing:
                db.execute("INSERT OR IGNORE INTO files VALUES (?, ?)", (source, pdf))
                db.executemany(
                    "INSERT OR IGNORE INTO pages VALUES (?, ?, ?)",
                    [(source, index, text) for index, text in enumerate(pages, 1)],
                )
            count = len(pages)
            if pdf_url:
                db.execute("INSERT OR IGNORE INTO pdf_origins VALUES (?, ?)", (source, pdf_url))
            if bookmark:
                updated = db.execute(
                    "UPDATE papers SET source = ?, page_count = ? WHERE id = ? AND (source IS NULL OR source = ?)",
                    (source, count, bookmark, source),
                )
                if not updated.rowcount:
                    raise HTTPException(409, "This paper already has a different PDF.")
            else:
                title = re.sub(r"\.pdf$", "", re.split(r"[/\\]", filename)[-1], flags=re.IGNORECASE).strip() or "Untitled PDF"
                db.execute(
                    "INSERT OR IGNORE INTO papers (id, title, source, page_count) VALUES (?, ?, ?, ?)",
                    (paper_id, title, source, count),
                )
        return paper_row(db, paper_id)


@router.get("/research/library")
def library() -> list[dict]:
    with closing(library_db()) as db:
        return [dict(row) for row in db.execute(f"SELECT {PAPER_COLUMNS} FROM papers ORDER BY title COLLATE NOCASE, id")]


@router.post("/research/bookmark")
def save_bookmark(paper: Bookmark) -> dict:
    doi = paper.doi.strip().lower()
    if not DOI_PATTERN.fullmatch(doi):
        raise HTTPException(422, "A valid DOI is required.")
    paper_id = "doi-" + hashlib.sha256(doi.encode()).hexdigest()
    with closing(library_db()) as db:
        with db:
            db.execute(
                "INSERT OR IGNORE INTO papers (id, title, authors, year, doi) VALUES (?, ?, ?, ?, ?)",
                (paper_id, paper.title, paper.authors, paper.year, doi),
            )
        return paper_row(db, paper_id)


@router.post("/research/import")
def import_paper(bookmark: str = Query(min_length=1, max_length=68)) -> dict:
    with closing(library_db()) as db:
        paper = paper_row(db, bookmark)
    if paper["source"]:
        return paper
    if not paper["doi"] or not DOI_PATTERN.fullmatch(paper["doi"]):
        raise HTTPException(422, "A saved publication with a DOI is required.")
    data, url = find_pdf(paper["doi"])
    return store_pdf(data, paper["title"], bookmark, pdf_url=url)


@router.post("/research/upload")
async def upload(request: Request, filename: str = Query(max_length=240), bookmark: str | None = Query(None, max_length=68)) -> dict:
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > MAX_PDF_BYTES:
            raise HTTPException(413, "PDFs must be 20 MB or smaller.")
        data.extend(block)
    return await run_in_threadpool(store_pdf, bytes(data), filename, bookmark)


@router.get("/research/page")
def read_page(source: str, page: int = Query(ge=1)) -> dict:
    with closing(library_db()) as db:
        row = db.execute("SELECT text FROM pages WHERE source = ? AND page = ?", (source, page)).fetchone()
    if row is None:
        raise HTTPException(404, "Source page not found.")
    return {"page": page, "text": row["text"]}


@router.get("/research/pdf")
def download_pdf(source: str) -> Response:
    if not SOURCE_PATTERN.fullmatch(source):
        raise HTTPException(404, "PDF not found.")
    with closing(library_db()) as db:
        row = db.execute("SELECT pdf FROM files WHERE source = ?", (source,)).fetchone()
    if row is None:
        raise HTTPException(404, "PDF not found.")
    return Response(row["pdf"], media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="scholarbench-source.pdf"',
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })


@router.post("/research/search-library")
def search_library(request: LibrarySearch) -> dict:
    try:
        return api_post("/search", {"query": request.query, "limit": 12, "sources": request.sources})
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Library search is unavailable. Check the Rust retrieval service.") from exc


def plain(value: str) -> str:
    return unescape(re.sub(r"<[^>]+>", " ", value)).strip()


def discover_on_web(query: str, from_year: int | None, sort: str) -> list[dict]:
    try:
        papers = search_papers(query, from_year, sort)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        logger.warning("Webcmd paper search failed")
        raise HTTPException(502, "Webcmd could not search Europe PMC. Check Webcmd or choose Crossref.") from None

    results = []
    seen = set()
    for paper in papers:
        doi = (paper.get("doi") or "").strip().lower()
        title = plain(paper.get("title") or "")
        if not DOI_PATTERN.fullmatch(doi) or not title or doi in seen:
            continue
        seen.add(doi)
        year = paper.get("year")
        results.append({
            "doi": doi, "title": title[:500], "authors": plain(paper.get("authors") or "")[:500],
            "year": year if isinstance(year, int) and 1000 <= year <= 9999 else None,
            "venue": plain(paper.get("venue") or ""), "summary": plain(paper.get("summary") or "")[:600],
        })
    return results


@router.get("/research/discover")
def discover(
    query: str = Query(min_length=1, max_length=500),
    from_year: int | None = Query(None, ge=1600, le=9999),
    sort: str = Query("relevance", pattern="^(relevance|newest)$"),
    provider: str = Query("crossref", pattern="^(crossref|webcmd|openalex)$"),
) -> list[dict]:
    if not query.strip():
        raise HTTPException(422, "Enter a paper search query.")
    if provider == "openalex":
        return search_open_papers(query.strip(), from_year, sort)
    if provider == "webcmd":
        return discover_on_web(query.strip(), from_year, sort)
    fields = "DOI,title,author,published,container-title,abstract"
    params: dict = {"query.bibliographic": query, "rows": 12, "select": fields}
    if from_year is not None:
        params["filter"] = f"from-pub-date:{from_year}-01-01"
    if sort == "newest":
        params.update({"sort": "published", "order": "desc"})
    if email := os.environ.get("CROSSREF_MAILTO"):
        params["mailto"] = email
    try:
        response = httpx.get("https://api.crossref.org/works", params=params, timeout=12)
        response.raise_for_status()
        items = response.json()["message"]["items"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise HTTPException(502, "Publication search could not reach Crossref. Try again or search your library.") from exc
    results = []
    for item in items:
        doi = item.get("DOI", "").lower()
        title = plain(next(iter(item.get("title") or []), ""))
        if not DOI_PATTERN.fullmatch(doi) or not title:
            continue
        authors = ", ".join(" ".join(filter(None, (a.get("given"), a.get("family"))))
                            for a in (item.get("author") or [])[:4])
        dates = (item.get("published") or {}).get("date-parts") or [[]]
        results.append({
            "doi": doi, "title": title[:500], "authors": authors[:500],
            "year": dates[0][0] if dates[0] else None,
            "venue": plain(next(iter(item.get("container-title") or []), "")),
            "summary": plain(item.get("abstract") or "")[:600],
        })
    return results
