"""Milestone 2 test suite for app.retrieval.sql_agent.

Two groups of tests:

- Validation tests (`Test*ReadOnly*`) exercise `is_read_only_sql` directly.
  No DB or API key required — always run.
- The 15-question known-answer set (`test_execution_accuracy`) drives the
  full generate -> validate -> execute pipeline against a live Postgres and
  a real Groq API call. It requires:
    1. GROQ_API_KEY set (via backend/.env or the environment), and
    2. the sample dataset loaded:
       cd backend && python -m app.ingestion.load_prescriptions \
           ../data/sample_prescriptions.json --truncate
  Both are checked at runtime; the test skips with a clear reason if either
  is missing, rather than failing against unrelated data.

Milestone 2 acceptance criteria: 12+/15 (80%+) execution accuracy.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date

import pytest
from sqlalchemy import text

from app.config import get_settings
from app.db.session import SessionLocal
from app.retrieval.sql_agent import SQLAgentError, generate_sql, is_read_only_sql, run_query

# --- is_read_only_sql -------------------------------------------------

VALID_SQL = [
    "SELECT * FROM prescriptions",
    "select id, drug_name from prescriptions where drug_name ilike '%metformin%'",
    "  SELECT count(*) FROM patients ;  ",
    """
    WITH recent AS (
        SELECT * FROM prescriptions WHERE date_prescribed > CURRENT_DATE - INTERVAL '6 months'
    )
    SELECT drug_name, count(*) FROM recent GROUP BY drug_name
    """,
    "SELECT * FROM prescriptions -- trailing comment",
]

INVALID_SQL = [
    "",
    "   ",
    "DROP TABLE patients",
    "DELETE FROM prescriptions",
    "UPDATE prescriptions SET drug_name = 'x'",
    "INSERT INTO patients (external_ref) VALUES ('PT-9999')",
    "ALTER TABLE patients ADD COLUMN x text",
    "TRUNCATE prescriptions",
    "SELECT * FROM prescriptions; DROP TABLE patients;",
    "SELECT * INTO backup_table FROM prescriptions",
    "SELECT 1; SELECT 2",
    "/* sneaky */ DROP TABLE patients",
    "SELECT * FROM prescriptions WHERE 1=1 -- ; DROP TABLE patients\n; DROP TABLE patients",
    "COPY patients TO '/tmp/x.csv'",
    "CREATE TABLE evil (id int)",
    "GRANT ALL ON patients TO public",
]


@pytest.mark.parametrize("sql", VALID_SQL)
def test_read_only_sql_accepts_valid_selects(sql: str) -> None:
    assert is_read_only_sql(sql) is True


@pytest.mark.parametrize("sql", INVALID_SQL)
def test_read_only_sql_rejects_unsafe_statements(sql: str) -> None:
    assert is_read_only_sql(sql) is False


# --- generate_sql response parsing (mocked client, no network) --------


@dataclass
class _FakeMessage:
    content: str


@dataclass
class _FakeChoice:
    message: _FakeMessage


@dataclass
class _FakeResponse:
    choices: list[_FakeChoice]


class _FakeCompletions:
    def __init__(self, response_text: str) -> None:
        self._response_text = response_text
        self.last_kwargs: dict | None = None

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        return _FakeResponse(choices=[_FakeChoice(message=_FakeMessage(content=self._response_text))])


class _FakeChat:
    def __init__(self, response_text: str) -> None:
        self.completions = _FakeCompletions(response_text)


class _FakeClient:
    def __init__(self, response_text: str) -> None:
        self.chat = _FakeChat(response_text)


def test_generate_sql_strips_markdown_fence() -> None:
    client = _FakeClient("```sql\nSELECT * FROM prescriptions;\n```")
    sql = generate_sql("all prescriptions", client=client)
    assert sql == "SELECT * FROM prescriptions"


def test_generate_sql_passes_through_bare_sql() -> None:
    client = _FakeClient("SELECT count(*) FROM patients")
    sql = generate_sql("how many patients", client=client)
    assert sql == "SELECT count(*) FROM patients"


# --- 15-question known-answer set --------------------------------------

Row = Mapping[str, object]


def _values(rows: list[Row]) -> list[object]:
    return [v for row in rows for v in row.values()]


def _contains_number(rows: list[Row], n: float) -> bool:
    if len(rows) == 1 and len(rows[0]) == 0:
        return False
    for v in _values(rows):
        try:
            if float(v) == float(n):  # type: ignore[arg-type]
                return True
        except (TypeError, ValueError):
            continue
    return False


def _contains_text(rows: list[Row], needle: str) -> bool:
    needle = needle.lower()
    for v in _values(rows):
        if v is not None and needle in str(v).lower():
            return True
    return False


def _row_count_or_number(rows: list[Row], n: int) -> bool:
    return len(rows) == n or _contains_number(rows, n)


def _six_months_ago(today: date) -> date:
    month = today.month - 6
    year = today.year
    if month <= 0:
        month += 12
        year -= 1
    day = min(today.day, 28)
    return date(year, month, day)


@dataclass
class SQLTestCase:
    question: str
    check: Callable[[list[Row]], bool]
    expectation: str  # human-readable, for failure messages


def _build_test_cases(db) -> list[SQLTestCase]:
    cutoff = _six_months_ago(date.today())
    last_6mo_count = db.execute(
        text("SELECT count(*) FROM prescriptions WHERE date_prescribed >= :cutoff"),
        {"cutoff": cutoff},
    ).scalar_one()

    return [
        SQLTestCase(
            "How many patients were prescribed Metformin?",
            lambda rows: _row_count_or_number(rows, 8),
            "8",
        ),
        SQLTestCase(
            "List all prescriptions from Dr. Patel in March 2026.",
            lambda rows: _row_count_or_number(rows, 4),
            "4 rows",
        ),
        SQLTestCase(
            "What's the most common dosage of Metoprolol?",
            lambda rows: _contains_text(rows, "25mg"),
            "25mg",
        ),
        SQLTestCase(
            "How many total prescriptions are in the database?",
            lambda rows: _row_count_or_number(rows, 70),
            "70",
        ),
        SQLTestCase(
            "How many distinct patients are in the database?",
            lambda rows: _row_count_or_number(rows, 18),
            "18",
        ),
        SQLTestCase(
            "Which drug has been prescribed the most overall?",
            lambda rows: _contains_text(rows, "Metformin"),
            "Metformin",
        ),
        SQLTestCase(
            "Which drug has been prescribed the least overall?",
            lambda rows: _contains_text(rows, "Lisinopril"),
            "Lisinopril",
        ),
        SQLTestCase(
            "How many prescriptions did Dr. Okafor write in total?",
            lambda rows: _row_count_or_number(rows, 13),
            "13",
        ),
        SQLTestCase(
            "How many distinct drugs appear in the prescriptions table?",
            lambda rows: _row_count_or_number(rows, 8),
            "8",
        ),
        SQLTestCase(
            "What is the earliest prescription date in the data?",
            lambda rows: _contains_text(rows, "2025-11-01"),
            "2025-11-01",
        ),
        SQLTestCase(
            "What is the most recent prescription date in the data?",
            lambda rows: _contains_text(rows, "2026-07-17"),
            "2026-07-17",
        ),
        SQLTestCase(
            "How many patients were prescribed Amlodipine?",
            lambda rows: _row_count_or_number(rows, 7),
            "7",
        ),
        SQLTestCase(
            "Which doctor wrote the most prescriptions?",
            lambda rows: _contains_text(rows, "Klein"),
            "Dr. Klein",
        ),
        SQLTestCase(
            "How many prescriptions were written for patient PT-1005?",
            lambda rows: _row_count_or_number(rows, 8),
            "8",
        ),
        SQLTestCase(
            "How many prescriptions were written in the last 6 months?",
            lambda rows: _row_count_or_number(rows, last_6mo_count),
            f"{last_6mo_count} (CURRENT_DATE - 6 months, computed at test time)",
        ),
    ]


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _skip_reason(db) -> str | None:
    settings = get_settings()
    if not settings.groq_api_key:
        return "GROQ_API_KEY not configured; skipping live SQL-agent eval"
    try:
        patient_count = db.execute(text("SELECT count(*) FROM patients")).scalar_one()
    except Exception as exc:  # noqa: BLE001
        return f"could not reach Postgres: {exc}"
    if patient_count != 18:
        return (
            f"expected the sample dataset (18 patients), found {patient_count}. "
            "Run: python -m app.ingestion.load_prescriptions "
            "../data/sample_prescriptions.json --truncate"
        )
    return None


def test_execution_accuracy(db_session) -> None:
    reason = _skip_reason(db_session)
    if reason:
        pytest.skip(reason)

    cases = _build_test_cases(db_session)
    failures: list[str] = []
    for case in cases:
        try:
            result = run_query(case.question, db_session)
        except SQLAgentError as exc:
            failures.append(f"[{case.question}] agent error: {exc}")
            continue
        if not case.check(result.rows):
            failures.append(
                f"[{case.question}] expected {case.expectation}, "
                f"got sql={result.sql!r} rows={result.rows!r}"
            )

    passed = len(cases) - len(failures)
    accuracy = passed / len(cases)
    detail = "\n".join(failures)
    assert accuracy >= 0.8, (
        f"execution accuracy {passed}/{len(cases)} ({accuracy:.0%}) below 80% threshold:\n{detail}"
    )
