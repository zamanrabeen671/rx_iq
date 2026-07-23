"""Step 4: classify an incoming question as SQL, RAG, or Hybrid.

`classify_query` asks the LLM to pick one of the three paths via a forced
tool call (structured output, not text parsing — a classifier's whole job
is picking one of a fixed set of labels, so there's no reason to round-trip
through free text and re-parse it).

For "hybrid", the classifier also splits the question into a SQL
sub-question and a RAG sub-question. `route` then runs the SQL
sub-question first, pulls the matching `patient_id`s out of the result,
and uses them to filter `rag_agent.answer`'s note search — the "SQL result
feeds into RAG filter" glue described in CLAUDE.md and MILESTONES.md.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

import groq
from sqlalchemy.orm import Session

from app.config import get_settings
from app.retrieval import rag_agent, sql_agent
from app.retrieval.sql_agent import SCHEMA_DESCRIPTION

Path = Literal["sql", "rag", "hybrid"]

SYSTEM_PROMPT = f"""You route natural-language questions about a prescriptions database to the
right retrieval path.

Schema:
{SCHEMA_DESCRIPTION}

Paths:
- "sql": the question only needs structured fields (counts, dates, drug
  names, dosages, frequencies, prescribers, patient identifiers). Fully
  answerable with a SQL query against patients/prescriptions.
- "rag": the question is about the free-text content of clinical notes —
  symptoms, side effects, how a patient is doing, anything not represented
  as a column. No structured filter is needed first.
- "hybrid": the question combines a structured filter with a free-text
  condition, e.g. "patients on drug X whose notes mention Y". Requires
  finding the matching patients via SQL first, then searching their notes.

For "hybrid" only, also fill in:
- sql_question: a structured sub-question that isolates the SQL filter.
  Phrase it to explicitly ask for patient_id (e.g. "List the patient_id of
  patients currently prescribed Lisinopril"), since that's the column used
  to narrow the note search, not just a human-readable summary.
- rag_question: the free-text sub-question to search notes for, stripped
  of the structured filter (e.g. "notes mentioning fatigue").
Leave sql_question/rag_question out for "sql" and "rag".

Always answer by calling the classify_query tool. Never answer in plain
text.
"""

CLASSIFY_TOOL = {
    "type": "function",
    "function": {
        "name": "classify_query",
        "description": "Classify a question about the prescriptions database into a retrieval path.",
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "enum": ["sql", "rag", "hybrid"],
                },
                "sql_question": {
                    "type": "string",
                    "description": "Hybrid only: structured sub-question, phrased to return patient_id.",
                },
                "rag_question": {
                    "type": "string",
                    "description": "Hybrid only: free-text sub-question to search notes for.",
                },
            },
            "required": ["path"],
        },
    },
}


class RouterError(Exception):
    """Raised when classification or hybrid SQL->RAG glue logic fails."""


@dataclass
class Classification:
    path: Path
    sql_question: str | None = None
    rag_question: str | None = None


@dataclass
class RouterResult:
    question: str
    path: Path
    sql_result: sql_agent.SQLQueryResult | None = None
    rag_answer: rag_agent.RAGAnswer | None = None


def _client_or_raise(client: groq.Groq | None) -> groq.Groq:
    if client is not None:
        return client
    settings = get_settings()
    if not settings.groq_api_key:
        raise RouterError("GROQ_API_KEY is not configured")
    return groq.Groq(api_key=settings.groq_api_key)


def classify_query(question: str, *, client: groq.Groq | None = None) -> Classification:
    """Ask the LLM which path (sql/rag/hybrid) should answer `question`."""
    client = _client_or_raise(client)
    settings = get_settings()

    response = client.chat.completions.create(
        model=settings.llm_model,
        max_tokens=512,
        tools=[CLASSIFY_TOOL],
        tool_choice={"type": "function", "function": {"name": "classify_query"}},
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ],
    )
    tool_calls = response.choices[0].message.tool_calls
    if not tool_calls:
        raise RouterError("classifier response did not include a tool call")

    try:
        data = json.loads(tool_calls[0].function.arguments)
    except json.JSONDecodeError as exc:
        raise RouterError(f"classifier tool call arguments weren't valid JSON: {exc}") from exc
    path = data.get("path")
    if path not in ("sql", "rag", "hybrid"):
        raise RouterError(f"classifier returned an invalid path: {path!r}")

    classification = Classification(
        path=path,
        sql_question=data.get("sql_question") or None,
        rag_question=data.get("rag_question") or None,
    )
    if path == "hybrid" and not (classification.sql_question and classification.rag_question):
        raise RouterError(f"hybrid classification missing sql_question/rag_question: {data!r}")
    return classification


def _extract_patient_ids(result: sql_agent.SQLQueryResult) -> list[int]:
    if "patient_id" not in result.columns:
        raise RouterError(
            "hybrid SQL step didn't return a patient_id column needed to filter notes "
            f"(columns={result.columns!r}, sql={result.sql!r})"
        )
    ids = {row["patient_id"] for row in result.rows if row.get("patient_id") is not None}
    return sorted(ids)


def route(
    question: str, db: Session, *, client: groq.Groq | None = None
) -> RouterResult:
    """Classify `question` and dispatch it to sql_agent, rag_agent, or both.

    For "hybrid", runs the SQL sub-question first and uses its patient_id
    results to filter the RAG sub-question's note search.
    """
    classification = classify_query(question, client=client)

    if classification.path == "sql":
        result = sql_agent.run_query(question, db, client=client)
        return RouterResult(question=question, path="sql", sql_result=result)

    if classification.path == "rag":
        result = rag_agent.answer(question, db, client=client)
        return RouterResult(question=question, path="rag", rag_answer=result)

    assert classification.path == "hybrid"
    assert classification.sql_question and classification.rag_question
    sql_result = sql_agent.run_query(classification.sql_question, db, client=client)
    patient_ids = _extract_patient_ids(sql_result)
    rag_result = rag_agent.answer(
        classification.rag_question, db, patient_id=patient_ids, client=client
    )
    return RouterResult(question=question, path="hybrid", sql_result=sql_result, rag_answer=rag_result)
