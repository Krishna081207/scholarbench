"""Research library, PDF extraction, and publication discovery."""

import hashlib
import io
import os
import re
import sqlite3
from contextlib import closing
from html import unescape
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from starlette.concurrency import run_in_threadpool

from rag_eval.__main__ import api_post


router = APIRouter()
MAX_PDF_BYTES = 20 * 1024 * 1024
MAX_PAGES = 300
MAX_TEXT_BYTES = 1_000_000
DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s]{1,230}", re.IGNORECASE)
SOURCE_PATTERN = re.compile(r"pdf-[a-f0-9]{64}")
PAPER_COLUMNS = "id, title, authors, year, doi, source, page_count"


class Bookmark(BaseModel):
    title: str = Field(min_length=1, max_length=500)
    authors: str = Field(default="", max_length=500)
    year: int | None = Field(default=None, ge=1000, le=9999)
    doi: str = Field(min_length=1, max_length=250)


class LibrarySearch(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    sources: list[str] = Field(max_length=50)


def library_db() -> sqlite3.Connection:
    path = Path(os.environ.get("SCHOLARBENCH_DB", "scholarbench.sqlite3"))
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS files (
            source TEXT PRIMARY KEY, pdf BLOB NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pages (
            source TEXT NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL,
            PRIMARY KEY (source, page)
        );
        CREATE TABLE IF NOT EXISTS papers (
            id TEXT PRIMARY KEY, title TEXT NOT NULL, authors TEXT NOT NULL DEFAULT '',
            year INTEGER, doi TEXT, source TEXT, page_count INTEGER
        );
    """)
    return db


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


def store_pdf(pdf: bytes, filename: str, bookmark: str | None) -> dict:
    source = "pdf-" + hashlib.sha256(pdf).hexdigest()
    paper_id = bookmark or source
    with closing(library_db()) as db:
        if bookmark:
            paper = paper_row(db, bookmark)
            if paper["source"] and paper["source"] != source:
                raise HTTPException(409, "This paper already has a different PDF.")
        existing = db.execute("SELECT text FROM pages WHERE source = ? ORDER BY page", (source,)).fetchall()
        pages = [row["text"] for row in existing] if existing else extract_pages(pdf)
        try:
            api_post("/documents", {"source": source, "pages": pages})
        except httpx.HTTPError as exc:
            raise HTTPException(502, "PDF text could not be indexed. Check the Rust, Ollama, and Qdrant services and retry.") from exc
        with db:
            if not existing:
                db.execute("INSERT OR IGNORE INTO files VALUES (?, ?)", (source, pdf))
                db.executemany(
                    "INSERT OR IGNORE INTO pages VALUES (?, ?, ?)",
                    [(source, index, text) for index, text in enumerate(pages, 1)],
                )
            count = len(pages)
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


@router.get("/research/discover")
def discover(
    query: str = Query(min_length=1, max_length=500),
    from_year: int | None = Query(None, ge=1600, le=9999),
    sort: str = Query("relevance", pattern="^(relevance|newest)$"),
) -> list[dict]:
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
