"""HTTP use-case adapter for the Next.js UI."""

from fastapi import FastAPI
from pydantic import BaseModel, Field

from rag_eval.__main__ import build_graph, evaluate_cases


app = FastAPI(title="LangGraph RAG use cases")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=4096)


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
    result = build_graph().invoke({"question": request.question})
    return {"answer": result["answer"], "hits": result["hits"]}


@app.post("/evaluate")
def evaluate(request: EvaluateRequest) -> dict:
    return evaluate_cases([case.model_dump() for case in request.cases])
