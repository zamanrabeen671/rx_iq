"""Milestone 4 test suite for app.router.query_router.

Four groups of tests:

- `Test*ExtractPatientIds*` exercise `_extract_patient_ids` directly against
  fake `SQLQueryResult`s. No DB or API key required — always run.
- `test_classify_query_parses_tool_call` exercises the Groq tool-call
  response parsing (JSON-string `function.arguments`) with a mocked client
  — no network required — since the response shape is provider-specific
  and worth pinning down independent of a live call.
- The 15-question mixed set (`test_classification_accuracy`) drives
  `classify_query` against a live Groq API call (no DB needed —
  classification alone doesn't execute anything). Skips with a clear reason
  if `GROQ_API_KEY` is unset.
- `test_hybrid_route_filters_notes_by_sql_patients` drives the full
  `route()` pipeline for a hybrid question end-to-end: SQL sub-question ->
  patient_id extraction -> RAG sub-question filtered to those patients.
  Requires the same live API key + sample dataset + embeddings as Milestone
  2/3's execution tests; skips with a clear reason otherwise.

Milestone 4 acceptance criteria: 12+/15 (80%+) classification accuracy.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db.session import SessionLocal
from app.retrieval.sql_agent import SQLQueryResult
from app.router.query_router import (
    Path,
    RouterError,
    _extract_patient_ids,
    classify_query,
    route,
)

# --- _extract_patient_ids -----------------------------------------------


def test_extract_patient_ids_dedupes_and_sorts() -> None:
    result = SQLQueryResult(
        question="q",
        sql="SELECT patient_id FROM prescriptions",
        columns=["patient_id"],
        rows=[{"patient_id": 3}, {"patient_id": 1}, {"patient_id": 3}, {"patient_id": None}],
    )
    assert _extract_patient_ids(result) == [1, 3]


def test_extract_patient_ids_empty_rows_returns_empty_list() -> None:
    result = SQLQueryResult(
        question="q", sql="SELECT patient_id FROM prescriptions WHERE 1=0",
        columns=["patient_id"], rows=[],
    )
    assert _extract_patient_ids(result) == []


def test_extract_patient_ids_missing_column_raises() -> None:
    result = SQLQueryResult(
        question="q", sql="SELECT drug_name FROM prescriptions",
        columns=["drug_name"], rows=[{"drug_name": "Metformin"}],
    )
    with pytest.raises(RouterError, match="patient_id"):
        _extract_patient_ids(result)


# --- classify_query tool-call parsing (mocked client, no network) --------


@dataclass
class _FakeFunctionCall:
    name: str
    arguments: str


@dataclass
class _FakeToolCall:
    function: _FakeFunctionCall


@dataclass
class _FakeMessage:
    tool_calls: list[_FakeToolCall]


@dataclass
class _FakeChoice:
    message: _FakeMessage


@dataclass
class _FakeResponse:
    choices: list[_FakeChoice]


class _FakeCompletions:
    def __init__(self, arguments: dict | None) -> None:
        self._arguments = arguments

    def create(self, **kwargs):
        if self._arguments is None:
            return _FakeResponse(choices=[_FakeChoice(message=_FakeMessage(tool_calls=None))])
        tool_call = _FakeToolCall(
            function=_FakeFunctionCall(name="classify_query", arguments=json.dumps(self._arguments))
        )
        return _FakeResponse(choices=[_FakeChoice(message=_FakeMessage(tool_calls=[tool_call]))])


class _FakeChat:
    def __init__(self, arguments: dict | None) -> None:
        self.completions = _FakeCompletions(arguments)


class _FakeClient:
    def __init__(self, arguments: dict | None) -> None:
        self.chat = _FakeChat(arguments)


def test_classify_query_parses_tool_call() -> None:
    client = _FakeClient(
        {
            "path": "hybrid",
            "sql_question": "List the patient_id of patients on Lisinopril",
            "rag_question": "notes mentioning fatigue",
        }
    )
    classification = classify_query("Patients on Lisinopril whose notes mention fatigue", client=client)
    assert classification.path == "hybrid"
    assert classification.sql_question == "List the patient_id of patients on Lisinopril"
    assert classification.rag_question == "notes mentioning fatigue"


def test_classify_query_no_tool_call_raises() -> None:
    with pytest.raises(RouterError, match="tool call"):
        classify_query("anything", client=_FakeClient(None))


# --- 15-question mixed classification set --------------------------------


@dataclass
class ClassificationTestCase:
    question: str
    expected: Path


TEST_CASES = [
    # SQL — answerable purely from structured columns.
    ClassificationTestCase("How many patients were prescribed Metformin?", "sql"),
    ClassificationTestCase("List all prescriptions from Dr. Patel in March 2026.", "sql"),
    ClassificationTestCase("Which drug has been prescribed the most overall?", "sql"),
    ClassificationTestCase("How many distinct patients are in the database?", "sql"),
    ClassificationTestCase("How many prescriptions did Dr. Okafor write in total?", "sql"),
    # RAG — about free-text note content, no structured filter.
    ClassificationTestCase("Which notes mention dizziness?", "rag"),
    ClassificationTestCase("Find notes about fatigue.", "rag"),
    ClassificationTestCase("Which notes mention monitoring blood pressure at home?", "rag"),
    ClassificationTestCase("Find notes mentioning renal function.", "rag"),
    ClassificationTestCase("Which notes mention no adverse effects?", "rag"),
    # Hybrid — structured filter + free-text condition, joined.
    ClassificationTestCase("List patients on Lisinopril whose notes mention fatigue.", "hybrid"),
    ClassificationTestCase(
        "Which patients prescribed Metformin have notes mentioning dizziness?", "hybrid"
    ),
    ClassificationTestCase(
        "Find notes about routine refills for patients on Amlodipine.", "hybrid"
    ),
    ClassificationTestCase(
        "Which patients on Metoprolol have notes mentioning improved symptoms?", "hybrid"
    ),
    ClassificationTestCase(
        "Show notes mentioning renal function for patients prescribed Lisinopril.", "hybrid"
    ),
]

assert len(TEST_CASES) == 15


def _api_key_skip_reason() -> str | None:
    if not get_settings().groq_api_key:
        return "GROQ_API_KEY not configured; skipping live router classification eval"
    return None


def test_classification_accuracy() -> None:
    reason = _api_key_skip_reason()
    if reason:
        pytest.skip(reason)

    failures: list[str] = []
    for case in TEST_CASES:
        try:
            classification = classify_query(case.question)
        except RouterError as exc:
            failures.append(f"[{case.question}] router error: {exc}")
            continue
        if classification.path != case.expected:
            failures.append(
                f"[{case.question}] expected {case.expected}, got {classification.path}"
            )

    passed = len(TEST_CASES) - len(failures)
    accuracy = passed / len(TEST_CASES)
    detail = "\n".join(failures)
    assert accuracy >= 0.8, (
        f"classification accuracy {passed}/{len(TEST_CASES)} ({accuracy:.0%}) "
        f"below 80% threshold:\n{detail}"
    )


# --- hybrid end-to-end wiring --------------------------------------------


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _hybrid_skip_reason(db) -> str | None:
    reason = _api_key_skip_reason()
    if reason:
        return reason
    try:
        import rank_bm25  # noqa: F401
        import sentence_transformers  # noqa: F401
    except ImportError as exc:
        return f"retrieval dependencies not installed: {exc}"

    try:
        patient_count = db.execute(text("SELECT count(*) FROM patients")).scalar_one()
        embedded_count = db.execute(
            text("SELECT count(*) FROM notes WHERE embedding IS NOT NULL")
        ).scalar_one()
    except Exception as exc:  # noqa: BLE001
        return f"could not reach Postgres: {exc}"

    if patient_count != 18:
        return (
            f"expected the sample dataset (18 patients), found {patient_count}. Run:\n"
            "  python -m app.ingestion.load_prescriptions "
            "../data/sample_prescriptions.json --truncate\n"
            "  python -m app.ingestion.embed_notes"
        )
    if embedded_count == 0:
        return "no embedded notes found. Run: python -m app.ingestion.embed_notes"
    return None


def test_hybrid_route_filters_notes_by_sql_patients(db_session) -> None:
    reason = _hybrid_skip_reason(db_session)
    if reason:
        pytest.skip(reason)

    result = route("List patients on Lisinopril whose notes mention fatigue.", db_session)

    assert result.path == "hybrid"
    assert result.sql_result is not None
    assert "patient_id" in result.sql_result.columns
    assert result.rag_answer is not None

    matched_patient_ids = {
        row["patient_id"] for row in result.sql_result.rows if row.get("patient_id") is not None
    }
    for source in result.rag_answer.sources:
        note_patient = db_session.execute(
            text("SELECT patient_id FROM notes WHERE id = :id"), {"id": source.note_id}
        ).scalar_one()
        assert note_patient in matched_patient_ids
