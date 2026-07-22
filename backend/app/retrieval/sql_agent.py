"""Step 2: natural-language -> SQL agent over patients/prescriptions.

Calls the LLM to generate a read-only SELECT against the schema documented
in CLAUDE.md, validates it with `is_read_only_sql` before execution, and
returns both the executed SQL and the result rows so the API layer can show
its work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import anthropic
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.config import get_settings

SCHEMA_DESCRIPTION = """\
patients
  id              integer, primary key
  external_ref    text, unique synthetic patient identifier (e.g. 'PT-1000')
  created_at      timestamp

prescriptions
  id                integer, primary key
  patient_id        integer, references patients.id
  drug_name         text (e.g. 'Metformin', 'Lisinopril')
  dosage            text, nullable (e.g. '10mg')
  frequency         text, nullable (e.g. 'Once daily', 'Twice daily')
  prescriber        text, nullable (e.g. 'Dr. Patel')
  date_prescribed   date, nullable
  raw_notes         text, nullable, verbatim source free text
  created_at        timestamp

notes
  id                integer, primary key
  prescription_id   integer, references prescriptions.id
  patient_id        integer, references patients.id (denormalized)
  content           text, free-text note content
  embedding         vector(384), nullable (not relevant to structured queries)
  created_at        timestamp
"""

SYSTEM_PROMPT = f"""You are a SQL generator for a Postgres database of prescription records.

Schema:
{SCHEMA_DESCRIPTION}

Rules:
- Output ONLY a single read-only SQL query (SELECT or WITH ... SELECT). No
  other statement type, no explanation, no markdown fences, no comments.
- Never write DROP/DELETE/UPDATE/INSERT/ALTER/TRUNCATE/CREATE or any other
  mutating or DDL statement. Only reads.
- Exactly one statement. Do not chain multiple statements with ';'.
- Match free-text fields (drug_name, prescriber, frequency) case-insensitively
  with ILIKE, since user questions may not match the stored casing exactly.
- For relative date questions ("last N months", "this year"), use
  CURRENT_DATE arithmetic rather than hardcoding a date.
- Only reference the patients, prescriptions, and notes tables described
  above. Never invent columns or tables.
"""

FORBIDDEN_KEYWORDS = {
    "insert", "update", "delete", "drop", "alter", "truncate", "create",
    "replace", "grant", "revoke", "attach", "detach", "vacuum", "call",
    "copy", "exec", "execute", "merge", "lock", "reindex", "cluster",
    "listen", "notify", "unlisten", "prepare", "deallocate", "do",
    "comment", "into", "security",
}

_SQL_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


class SQLAgentError(Exception):
    """Raised when SQL generation or validation fails."""


def is_read_only_sql(sql: str) -> bool:
    """Return True iff `sql` is a single read-only SELECT/WITH statement.

    Heuristic, not a full parser: strips comments, rejects anything but one
    statement, requires the statement to start with SELECT/WITH, and blocks
    any mutating/DDL keyword (including 'into', which covers `SELECT ...
    INTO new_table`) appearing anywhere as a whole word.
    """
    if not sql or not sql.strip():
        return False

    # Strip -- line comments and /* */ block comments.
    stripped = re.sub(r"--.*?(?=\n|$)", " ", sql)
    stripped = re.sub(r"/\*.*?\*/", " ", stripped, flags=re.DOTALL)

    segments = [s.strip() for s in stripped.split(";") if s.strip()]
    if len(segments) != 1:
        return False
    statement = segments[0]

    first_word_match = re.match(r"\s*([A-Za-z_]+)", statement)
    if not first_word_match or first_word_match.group(1).lower() not in {"select", "with"}:
        return False

    tokens = {tok.lower() for tok in re.findall(r"[A-Za-z_]+", statement)}
    if tokens & FORBIDDEN_KEYWORDS:
        return False

    return True


def _extract_sql(response_text: str) -> str:
    fenced = _SQL_FENCE_RE.search(response_text)
    candidate = fenced.group(1) if fenced else response_text
    return candidate.strip().rstrip(";").strip()


def generate_sql(question: str, *, client: anthropic.Anthropic | None = None) -> str:
    """Call the LLM to turn `question` into a single SQL SELECT statement."""
    settings = get_settings()
    if client is None:
        if not settings.anthropic_api_key:
            raise SQLAgentError("ANTHROPIC_API_KEY is not configured")
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    response = client.messages.create(
        model=settings.llm_model,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": question}],
    )
    response_text = "".join(
        block.text for block in response.content if block.type == "text"
    )
    return _extract_sql(response_text)


@dataclass
class SQLQueryResult:
    question: str
    sql: str
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.rows)


def run_query(
    question: str, db: Session, *, client: anthropic.Anthropic | None = None
) -> SQLQueryResult:
    """Generate SQL for `question`, validate it's read-only, and execute it.

    Raises SQLAgentError if generation fails or the generated SQL doesn't
    pass `is_read_only_sql` — the query is never executed in that case.
    """
    sql = generate_sql(question, client=client)
    if not is_read_only_sql(sql):
        raise SQLAgentError(f"Generated SQL failed read-only validation: {sql!r}")

    try:
        db.execute(text("SET TRANSACTION READ ONLY"))
        result = db.execute(text(sql))
        columns = list(result.keys())
        rows = [dict(row) for row in result.mappings().all()]
    except DBAPIError as exc:
        raise SQLAgentError(f"SQL execution failed: {exc}") from exc
    finally:
        db.rollback()

    return SQLQueryResult(question=question, sql=sql, columns=columns, rows=rows)
