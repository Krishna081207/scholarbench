"""HTTP use-case adapter for the Next.js UI."""

from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator
from ollama import ResponseError

from rag_eval.__main__ import evaluate_cases, run_agent
from rag_eval.research import router


app = FastAPI(title="LangGraph RAG use cases")
app.include_router(router)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4096)
    agent: Literal["python", "rust"] = "python"
    sources: list[str] | None = Field(default=None, max_length=50)
    history: list[str] = Field(default_factory=list, max_length=3)
    group_by_source: bool = False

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


class EvaluationCase(BaseModel):
    question: str = Field(min_length=1)
    expected_sources: list[str] = Field(default_factory=list)
    expected_answer_terms: list[str] = Field(default_factory=list)
    should_refuse: bool = False


class EvaluateRequest(BaseModel):
    cases: list[EvaluationCase] = Field(min_length=1, max_length=20)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ask")
def ask(request: AskRequest) -> dict:
    try:
        return run_agent(
            request.agent, request.question, sources=request.sources,
            history=request.history, group_by_source=request.group_by_source,
        )
    except (httpx.HTTPError, ConnectionError, ResponseError) as exc:
        raise HTTPException(502, "Could not generate an answer. Check the retrieval and model services.") from exc


@app.post("/evaluate")
def evaluate(request: EvaluateRequest) -> dict:
    return evaluate_cases([case.model_dump() for case in request.cases])
