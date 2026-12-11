"""HTTP use-case adapter for the Next.js UI."""

from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from rag_eval.__main__ import evaluate_cases, run_agent


app = FastAPI(title="LangGraph RAG use cases")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4096)
    agent: Literal["python", "rust"] = "python"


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
    return run_agent(request.agent, request.question)


@app.post("/evaluate")
def evaluate(request: EvaluateRequest) -> dict:
    return evaluate_cases([case.model_dump() for case in request.cases])
