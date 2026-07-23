"""Step 5: POST /query, POST /upload, GET /eval.

Thin HTTP layer over the pieces built in Steps 1-4: /query dispatches
through query_router.route(), /upload reuses the Step 1 ingestion helpers
(additive only — no --truncate over the API, that's a deliberate CLI-only
foot-gun), and /eval is a placeholder until Step 7 (RAGAS + execution-
accuracy) actually computes something to report.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.ingestion.load_prescriptions import build_column_mapping, ingest
from app.retrieval.sql_agent import SQLAgentError
from app.router.query_router import RouterError, RouterResult, route

router = APIRouter()


# --- POST /query -----------------------------------------------------


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)


class SQLResultResponse(BaseModel):
    sql: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int


class SourceResponse(BaseModel):
    note_id: int
    patient_ref: str
    date_prescribed: date | None
    drug_name: str
    content: str
    score: float


class QueryResponse(BaseModel):
    question: str
    path: Literal["sql", "rag", "hybrid"]
    answer: str
    sql: SQLResultResponse | None = None
    sources: list[SourceResponse] = []


def _format_sql_answer(result) -> str:
    """Deterministic summary of SQL rows — no extra LLM call, since the raw
    SQL + rows are already returned for the API layer to 'show its work'
    (sql_agent.py's framing)."""
    if result.row_count == 0:
        return "No matching rows found."
    if result.row_count == 1 and len(result.columns) == 1:
        return str(next(iter(result.rows[0].values())))
    return f"{result.row_count} row(s) returned — see the SQL results below."


def _to_query_response(result: RouterResult) -> QueryResponse:
    sql_response = None
    if result.sql_result is not None:
        sql_response = SQLResultResponse(
            sql=result.sql_result.sql,
            columns=result.sql_result.columns,
            rows=result.sql_result.rows,
            row_count=result.sql_result.row_count,
        )

    sources: list[SourceResponse] = []
    if result.rag_answer is not None:
        sources = [
            SourceResponse(
                note_id=s.note_id,
                patient_ref=s.patient_ref,
                date_prescribed=s.date_prescribed,
                drug_name=s.drug_name,
                content=s.content,
                score=s.score,
            )
            for s in result.rag_answer.sources
        ]

    if result.path == "sql":
        answer = _format_sql_answer(result.sql_result)
    else:
        answer = result.rag_answer.answer

    return QueryResponse(
        question=result.question,
        path=result.path,
        answer=answer,
        sql=sql_response,
        sources=sources,
    )


@router.post("/query", response_model=QueryResponse)
def query(payload: QueryRequest, db: Session = Depends(get_db)) -> QueryResponse:
    try:
        result = route(payload.question, db)
    except (RouterError, SQLAgentError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return _to_query_response(result)


# --- POST /upload -----------------------------------------------------


class UploadRequest(BaseModel):
    records: list[dict[str, Any]] = Field(..., min_length=1)
    mapping: dict[str, str] | None = None


class UploadResponse(BaseModel):
    total: int
    loaded: int
    skipped: int
    errors: list[str]


@router.post("/upload", response_model=UploadResponse)
def upload(payload: UploadRequest, db: Session = Depends(get_db)) -> UploadResponse:
    try:
        column_mapping = build_column_mapping(payload.records[0], payload.mapping)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    stats = ingest(db, payload.records, column_mapping, truncate=False)
    return UploadResponse(
        total=stats.total, loaded=stats.loaded, skipped=stats.skipped, errors=stats.errors
    )


# --- GET /eval ----------------------------------------------------------


class EvalResponse(BaseModel):
    available: bool
    message: str
    sql_execution_accuracy: float | None = None
    rag_faithfulness: float | None = None
    rag_context_precision: float | None = None
    rag_answer_relevancy: float | None = None


@router.get("/eval", response_model=EvalResponse)
def get_eval() -> EvalResponse:
    # Step 7 (RAGAS + execution-accuracy eval harness) hasn't been built
    # yet, so there's nothing computed to report — see MILESTONES.md.
    return EvalResponse(
        available=False,
        message=(
            "Eval harness not yet implemented (Milestone 7). Interim signal: "
            "pytest -k execution_accuracy (SQL) / classification_accuracy (router)."
        ),
    )
