"""Step 3: RAG agent over embedded prescription notes.

Takes a natural-language question, runs hybrid_search.search(), and asks the
LLM to synthesize a short answer from the retrieved note chunks with inline
citations back to (patient_ref, date_prescribed). If retrieval finds
nothing, no LLM call is made — there's nothing to synthesize from.
"""

from __future__ import annotations

from dataclasses import dataclass

import anthropic
from sqlalchemy.orm import Session

from app.config import get_settings
from app.retrieval.hybrid_search import PatientFilter, SearchResult, search

SYSTEM_PROMPT = """You answer questions about patients' prescription notes using only the
excerpts provided below. Each excerpt is tagged with its source
[patient_ref, date]. Cite the source tag inline after any claim you draw
from it. If the excerpts don't support an answer, say so plainly instead of
guessing.
"""


def _format_context(results: list[SearchResult]) -> str:
    return "\n\n".join(
        f"[{r.patient_ref}, {r.date_prescribed or 'unknown date'}, {r.drug_name}]\n{r.content}"
        for r in results
    )


@dataclass
class RAGAnswer:
    question: str
    answer: str
    sources: list[SearchResult]


def answer(
    question: str,
    db: Session,
    *,
    patient_id: PatientFilter = None,
    top_k: int = 5,
    client: anthropic.Anthropic | None = None,
) -> RAGAnswer:
    results = search(question, db, patient_id=patient_id, top_k=top_k)
    if not results:
        return RAGAnswer(question=question, answer="No relevant notes found.", sources=[])

    settings = get_settings()
    if client is None:
        if not settings.anthropic_api_key:
            raise RuntimeError("ANTHROPIC_API_KEY is not configured")
        client = anthropic.Anthropic(api_key=settings.anthropic_api_key)

    response = client.messages.create(
        model=settings.llm_model,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[
            {
                "role": "user",
                "content": f"Question: {question}\n\nExcerpts:\n{_format_context(results)}",
            }
        ],
    )
    answer_text = "".join(block.text for block in response.content if block.type == "text")
    return RAGAnswer(question=question, answer=answer_text, sources=results)
