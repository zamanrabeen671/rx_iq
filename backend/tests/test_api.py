"""Milestone 5 test suite for app.api.routes.

All tests use FastAPI's TestClient with `get_db` overridden to a stub (no
live Postgres needed) and the retrieval/router/ingestion entry points
monkeypatched at the app.api.routes import site, so these run without a DB,
an LLM API key, or the heavier retrieval dependencies — same spirit as the
mocked-client tests in test_sql_agent.py.
"""

from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api import routes
from app.db.session import get_db
from app.ingestion.load_prescriptions import LoadStats
from app.main import app
from app.retrieval.hybrid_search import SearchResult
from app.retrieval.rag_agent import RAGAnswer
from app.retrieval.sql_agent import SQLAgentError, SQLQueryResult
from app.router.query_router import RouterError, RouterResult


@pytest.fixture(autouse=True)
def _stub_db():
    app.dependency_overrides[get_db] = lambda: iter([None])
    yield
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def client():
    return TestClient(app)


# --- POST /query -----------------------------------------------------


def test_query_sql_path(client, monkeypatch) -> None:
    sql_result = SQLQueryResult(
        question="How many patients were prescribed Metformin?",
        sql="SELECT count(*) FROM prescriptions WHERE drug_name ILIKE 'metformin'",
        columns=["count"],
        rows=[{"count": 8}],
    )
    monkeypatch.setattr(
        routes, "route",
        lambda question, db: RouterResult(question=question, path="sql", sql_result=sql_result),
    )

    resp = client.post("/api/query", json={"question": "How many patients were prescribed Metformin?"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["path"] == "sql"
    assert body["answer"] == "8"
    assert body["sql"]["sql"] == sql_result.sql
    assert body["sql"]["row_count"] == 1
    assert body["sources"] == []


def test_query_rag_path(client, monkeypatch) -> None:
    source = SearchResult(
        note_id=1, content="Patient reports dizziness after new dose.",
        patient_ref="PT-1001", date_prescribed=date(2026, 3, 1),
        drug_name="Lisinopril", score=0.9,
    )
    rag_answer = RAGAnswer(
        question="Which notes mention dizziness?",
        answer="One note reports dizziness [PT-1001, 2026-03-01].",
        sources=[source],
    )
    monkeypatch.setattr(
        routes, "route",
        lambda question, db: RouterResult(question=question, path="rag", rag_answer=rag_answer),
    )

    resp = client.post("/api/query", json={"question": "Which notes mention dizziness?"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["path"] == "rag"
    assert body["answer"] == rag_answer.answer
    assert body["sql"] is None
    assert len(body["sources"]) == 1
    assert body["sources"][0]["patient_ref"] == "PT-1001"


def test_query_hybrid_path(client, monkeypatch) -> None:
    sql_result = SQLQueryResult(
        question="patient_id of patients on Lisinopril",
        sql="SELECT DISTINCT patient_id FROM prescriptions WHERE drug_name ILIKE 'lisinopril'",
        columns=["patient_id"], rows=[{"patient_id": 1}],
    )
    rag_answer = RAGAnswer(
        question="notes mentioning fatigue", answer="Patient PT-1001 reports fatigue.", sources=[],
    )
    monkeypatch.setattr(
        routes, "route",
        lambda question, db: RouterResult(
            question=question, path="hybrid", sql_result=sql_result, rag_answer=rag_answer
        ),
    )

    resp = client.post("/api/query", json={"question": "Patients on Lisinopril whose notes mention fatigue"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["path"] == "hybrid"
    assert body["answer"] == rag_answer.answer
    assert body["sql"]["rows"] == [{"patient_id": 1}]


def test_query_router_error_returns_502(client, monkeypatch) -> None:
    def _raise(question, db):
        raise RouterError("GROQ_API_KEY is not configured")

    monkeypatch.setattr(routes, "route", _raise)

    resp = client.post("/api/query", json={"question": "anything"})

    assert resp.status_code == 502
    assert "GROQ_API_KEY" in resp.json()["detail"]


def test_query_sql_agent_error_returns_502(client, monkeypatch) -> None:
    def _raise(question, db):
        raise SQLAgentError("Generated SQL failed read-only validation")

    monkeypatch.setattr(routes, "route", _raise)

    resp = client.post("/api/query", json={"question": "anything"})

    assert resp.status_code == 502


def test_query_empty_question_returns_422(client) -> None:
    resp = client.post("/api/query", json={"question": ""})
    assert resp.status_code == 422


def test_query_missing_question_returns_422(client) -> None:
    resp = client.post("/api/query", json={})
    assert resp.status_code == 422


# --- POST /upload -----------------------------------------------------


def test_upload_success(client, monkeypatch) -> None:
    monkeypatch.setattr(
        routes, "build_column_mapping",
        lambda sample, override: {"patient_id": "patient", "drug_name": "medication"},
    )
    monkeypatch.setattr(
        routes, "ingest",
        lambda db, records, mapping, truncate=False: LoadStats(total=2, loaded=2, skipped=0),
    )

    resp = client.post(
        "/api/upload",
        json={"records": [{"patient": "PT-9001", "medication": "Metformin"}]},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body == {"total": 2, "loaded": 2, "skipped": 0, "errors": []}


def test_upload_unresolvable_columns_returns_400(client, monkeypatch) -> None:
    def _raise(sample, override):
        raise ValueError("Could not resolve required field(s)")

    monkeypatch.setattr(routes, "build_column_mapping", _raise)

    resp = client.post("/api/upload", json={"records": [{"unrelated_field": "x"}]})

    assert resp.status_code == 400
    assert "Could not resolve" in resp.json()["detail"]


def test_upload_empty_records_returns_422(client) -> None:
    resp = client.post("/api/upload", json={"records": []})
    assert resp.status_code == 422


# --- GET /eval ------------------------------------------------------------


def test_eval_not_yet_available(client) -> None:
    resp = client.get("/api/eval")

    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is False
    assert body["sql_execution_accuracy"] is None
