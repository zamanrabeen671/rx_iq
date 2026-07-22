"""Milestone 3 test suite for app.retrieval.hybrid_search.

Two groups of tests:

- `test_reciprocal_rank_fusion` exercises RRF combination logic directly —
  pure function, no DB/model dependency, always runs.
- The 10-question known-context set (`test_known_context_retrieval`) drives
  the full bm25 -> dense -> RRF -> cross-encoder pipeline against a live
  Postgres with embeddings populated. It requires:
    1. sentence-transformers/rank_bm25 installed (backend/requirements.txt),
    2. the sample dataset loaded and embedded:
       cd backend
       python -m app.ingestion.load_prescriptions \
           ../data/sample_prescriptions.json --truncate
       python -m app.ingestion.embed_notes
  Both are checked at runtime; the test skips with a clear reason if either
  is missing, rather than failing against unrelated data. No Anthropic API
  key is needed — retrieval doesn't call the LLM (that's rag_agent.answer).

The sample dataset's clinical_notes are drawn from a small set of reused
template sentences (synthetic data), so many (patient, date) combinations
share identical note text. Known-context questions are graded on whether
the retrieved excerpts contain the expected theme/keyword, not on matching
one specific patient — ties across duplicate content are expected.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal
from app.retrieval.hybrid_search import reciprocal_rank_fusion

# --- reciprocal_rank_fusion --------------------------------------------


def test_rrf_favors_items_ranked_high_in_both_lists() -> None:
    bm25 = [(1, 5.0), (2, 3.0), (3, 1.0)]
    dense = [(2, 0.9), (1, 0.8), (4, 0.5)]
    fused = reciprocal_rank_fusion(bm25, dense)
    fused_ids = [item_id for item_id, _ in fused]
    # 1 and 2 each appear near the top of both lists; 3 and 4 each appear
    # in only one list, lower down.
    assert set(fused_ids[:2]) == {1, 2}
    assert fused_ids[-1] in {3, 4}


def test_rrf_empty_rankings_returns_empty() -> None:
    assert reciprocal_rank_fusion([], []) == []


def test_rrf_single_ranking_preserves_order() -> None:
    ranking = [(10, 9.0), (20, 5.0), (30, 1.0)]
    fused = reciprocal_rank_fusion(ranking)
    assert [item_id for item_id, _ in fused] == [10, 20, 30]


# --- 10-question known-context set --------------------------------------


@dataclass
class ContextTestCase:
    question: str
    expected_phrase: str


TEST_CASES = [
    ContextTestCase("Which notes mention dizziness?", "dizziness"),
    ContextTestCase("Find notes about fatigue.", "fatigue"),
    ContextTestCase(
        "Which notes mention monitoring blood pressure at home?",
        "monitor blood pressure at home",
    ),
    ContextTestCase("Find notes mentioning renal function.", "renal function"),
    ContextTestCase(
        "Which notes say the patient is tolerating medication well?",
        "tolerating medication well",
    ),
    ContextTestCase("Find notes about a routine refill.", "routine refill"),
    ContextTestCase("Which notes mention no adverse effects?", "no adverse effects"),
    ContextTestCase("Find notes mentioning improved symptoms.", "improved symptoms"),
    ContextTestCase(
        "Which notes mention a follow-up in 3 months?", "follow-up in 3 months"
    ),
    ContextTestCase(
        "Find notes mentioning dosage increase and reassessment.", "reassess"
    ),
]

assert len(TEST_CASES) == 10


@pytest.fixture
def db_session():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def _skip_reason(db) -> str | None:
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


def test_known_context_retrieval(db_session) -> None:
    reason = _skip_reason(db_session)
    if reason:
        pytest.skip(reason)

    from app.retrieval.hybrid_search import search

    failures: list[str] = []
    for case in TEST_CASES:
        results = search(case.question, db_session, top_k=5)
        hit = any(case.expected_phrase in r.content.lower() for r in results)
        if not hit:
            excerpts = [r.content for r in results]
            failures.append(
                f"[{case.question}] expected phrase {case.expected_phrase!r} "
                f"not found in top results: {excerpts!r}"
            )

    passed = len(TEST_CASES) - len(failures)
    accuracy = passed / len(TEST_CASES)
    detail = "\n".join(failures)
    assert accuracy >= 0.8, (
        f"retrieval accuracy {passed}/{len(TEST_CASES)} ({accuracy:.0%}) "
        f"below 80% threshold:\n{detail}"
    )


def test_search_returns_citations_with_patient_and_date(db_session) -> None:
    reason = _skip_reason(db_session)
    if reason:
        pytest.skip(reason)

    from app.retrieval.hybrid_search import search

    results = search("dizziness", db_session, top_k=3)
    assert results
    for r in results:
        assert r.patient_ref.startswith("PT-")
        assert r.drug_name
