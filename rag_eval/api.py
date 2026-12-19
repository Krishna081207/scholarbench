"""HTTP use-case adapter for the Next.js UI."""

import json
import logging
import sqlite3
from contextlib import asynccontextmanager, closing
from typing import Literal
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from ollama import ResponseError

from rag_eval import workspaces
from rag_eval.__main__ import api_post, build_graph, evaluate_cases, run_agent, rust_client, stream_agent
from rag_eval.research import library_db, router, saved_turn


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Construct the stateless clients before accepting the first question.
    # Neither operation contacts Ollama or loads a user's workspace.
    rust_client()
    build_graph()
    yield


app = FastAPI(title="LangGraph RAG use cases", lifespan=lifespan)
app.middleware("http")(workspaces.session)
app.include_router(workspaces.router)
app.include_router(router)


class Document(BaseModel):
    source: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=1, max_length=1_000_000)


@app.post("/documents")
def ingest(document: Document) -> dict:
    if document.source.strip().startswith("pdf-"):
        raise HTTPException(400, "The pdf- prefix is reserved for library uploads.")
    try:
        return api_post("/documents", document.model_dump())
    except httpx.HTTPError as exc:
        raise HTTPException(502, "Could not index this document.") from exc


class AskRequest(BaseModel):
    stream: bool = False
    question: str = Field(min_length=1, max_length=4096)
    agent: Literal["python", "rust"] = "python"
    sources: list[str] | None = Field(default=None, max_length=50)
    history: list[str] = Field(default_factory=list, max_length=3)
    group_by_source: bool = False
    chat_request_id: UUID | None = None
    chat_version: int | None = Field(default=None, ge=0)
    temporary: bool = False

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not value.strip() or len(value.encode()) > 4096:
            raise ValueError("Enter a question within 4,096 bytes.")
        return value.strip()

    @field_validator("history")
    @classmethod
    def validate_history(cls, value: list[str]) -> list[str]:
        if any(len(question.encode()) > 4096 for question in value):
            raise ValueError("Question history is too long.")
        return value


class ExpectedEvidence(BaseModel):
    source: str = Field(min_length=1)
    page: int = Field(gt=0)


class EvaluationCase(BaseModel):
    question: str = Field(min_length=1)
    sources: list[str] | None = Field(default=None, max_length=50)
    expected_evidence: list[ExpectedEvidence] = Field(default_factory=list)
    expected_sources: list[str] = Field(default_factory=list)
    expected_answer_terms: list[str] = Field(default_factory=list)
    should_refuse: bool = False


class EvaluateRequest(BaseModel):
    cases: list[EvaluationCase] = Field(min_length=1, max_length=20)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


def answer_question(request: AskRequest, history: list[str]):
    options = dict(sources=request.sources, history=history, group_by_source=request.group_by_source)
    try:
        if not request.stream:
            return run_agent(request.agent, request.question, **options)
        hits = None
        parts = []
        for event in stream_agent(request.agent, request.question, **options):
            if "hits" in event:
                hits = event["hits"]
            else:
                parts.append(event["token"])
            yield event
        if hits is None or not "".join(parts).strip():
            raise HTTPException(502, "Incomplete answer. Please retry.")
        return {"hits": hits, "answer": "".join(parts)}
    except (httpx.HTTPError, ConnectionError, ResponseError) as exc:
        raise HTTPException(502, "Could not generate an answer. Check the retrieval and model services.") from exc


def ask_events(request: AskRequest):
    if request.temporary or request.chat_request_id is None:
        result = yield from answer_question(request, [] if request.temporary else request.history)
        with closing(library_db()) as db, db:
            if request.group_by_source:
                db.execute("UPDATE activity SET syntheses = syntheses + 1")
            else:
                db.execute("UPDATE activity SET questions = questions + 1")
        yield {"done": result}
        return
    if request.group_by_source:
        raise HTTPException(422, "Synthesis cannot be saved as a chat turn.")

    request_id = str(request.chat_request_id)
    identity = (request_id, request.question, request.agent, request.sources)
    try:
        with closing(library_db()) as db:
            version = db.execute("SELECT version FROM activity").fetchone()[0]
            if request.chat_version is not None and version != request.chat_version:
                raise HTTPException(409, "Chat has changed. Reload to continue.")
            existing = saved_turn(db, *identity)
            # Consume the cursor even when the first row changes scope. An
            # unfinished read can hold a lock while the new connection saves.
            previous = db.execute("SELECT question, sources FROM chat_turns ORDER BY sequence DESC LIMIT 3").fetchall()
            scope = None if request.sources is None else set(request.sources)
            history = []
            for row in previous:
                sources = json.loads(row["sources"])
                previous_scope = None if sources is None else set(sources)
                if previous_scope != scope:
                    break
                history.append(row["question"])
        if existing is not None:
            yield {"done": existing}
            return
        # StreamingResponse may resume on a different thread. Never hold a
        # SQLite connection across a yield or while waiting for the model.
        result = yield from answer_question(request, list(reversed(history)))
        with closing(library_db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT version FROM activity").fetchone()[0] != version:
                raise HTTPException(409, "Chat was cleared while answering.")
            inserted = db.execute(
                """INSERT INTO chat_turns (request_id, question, agent, sources, answer, hits)
                   VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(request_id) DO NOTHING""",
                (request_id, request.question, request.agent, json.dumps(request.sources),
                 result["answer"], json.dumps(result["hits"])),
            )
            if inserted.rowcount:
                db.execute("UPDATE activity SET questions = questions + 1")
            turn = saved_turn(db, *identity)
        if turn is not None:
            yield {"done": turn}
            return
    except sqlite3.Error as exc:
        raise HTTPException(503, "The local database could not save your chat. Try again.") from exc
    raise HTTPException(503, "The saved chat could not be loaded. Try again.")


def stream_answer(request: AskRequest):
    try:
        for event in ask_events(request):
            yield f"data: {json.dumps(event)}\n\n"
    except HTTPException as exc:
        yield f"data: {json.dumps({'error': exc.detail})}\n\n"
    except Exception:
        logging.getLogger(__name__).exception("Answer stream interrupted")
        yield 'data: {"error":"Answer interrupted. Please retry."}\n\n'


@app.post("/ask")
def ask(request: AskRequest):
    if request.stream:
        return StreamingResponse(stream_answer(request), media_type="text/event-stream",
                                 headers={"X-Accel-Buffering": "no"})
    return next(ask_events(request))["done"]


@app.post("/evaluate")
def evaluate(request: EvaluateRequest) -> dict:
    return evaluate_cases([case.model_dump() for case in request.cases])
