"""Step 3: hybrid retrieval over notes — BM25 + dense (pgvector) + rerank.

Runs BM25 keyword search (rank_bm25, scored in-process over notes.content)
and pgvector cosine search over the same candidate set, combines the two
rankings with reciprocal rank fusion, then reranks the fused top-k with a
cross-encoder before returning results to rag_agent.py.

The BM25 index is rebuilt from the DB on every call rather than persisted —
simplest correct thing at this dataset's scale (tokenizing/indexing ~13k
short notes is well under a second); revisit if the notes table grows into
the millions.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Iterable
from dataclasses import dataclass

from rank_bm25 import BM25Okapi
from sentence_transformers import CrossEncoder, SentenceTransformer
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Note, Patient, Prescription

RERANKER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# A single patient id, a collection of ids (the Milestone 4 hybrid path:
# SQL narrows a question down to a set of matching patients), or None for
# no filter.
PatientFilter = int | Iterable[int] | None


def _patient_filter_clause(column, patient_id: PatientFilter) -> ColumnElement[bool] | None:
    if patient_id is None:
        return None
    if isinstance(patient_id, int):
        return column == patient_id
    # `.in_([])` is deliberate, not equivalent to no filter: an empty id
    # collection means the SQL step matched zero patients, so the note
    # search should match zero notes too.
    return column.in_(list(patient_id))


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


_embedding_model: SentenceTransformer | None = None
_reranker: CrossEncoder | None = None


def get_embedding_model() -> SentenceTransformer:
    global _embedding_model
    if _embedding_model is None:
        _embedding_model = SentenceTransformer(get_settings().embedding_model)
    return _embedding_model


def get_reranker() -> CrossEncoder:
    global _reranker
    if _reranker is None:
        _reranker = CrossEncoder(RERANKER_MODEL)
    return _reranker


def _embedded_notes(db: Session, *, patient_id: PatientFilter = None) -> list[tuple[int, str]]:
    stmt = select(Note.id, Note.content).where(Note.embedding.isnot(None))
    clause = _patient_filter_clause(Note.patient_id, patient_id)
    if clause is not None:
        stmt = stmt.where(clause)
    return list(db.execute(stmt).all())


def bm25_search(
    query: str, db: Session, *, patient_id: PatientFilter = None, top_k: int = 20
) -> list[tuple[int, float]]:
    """Return up to top_k (note_id, bm25_score) pairs, highest score first."""
    corpus = _embedded_notes(db, patient_id=patient_id)
    if not corpus:
        return []

    ids = [note_id for note_id, _ in corpus]
    tokenized_corpus = [_tokenize(content) for _, content in corpus]
    bm25 = BM25Okapi(tokenized_corpus)
    scores = bm25.get_scores(_tokenize(query))

    ranked = sorted(zip(ids, scores), key=lambda pair: pair[1], reverse=True)
    return [(note_id, float(score)) for note_id, score in ranked[:top_k] if score > 0]


def dense_search(
    query: str, db: Session, *, patient_id: PatientFilter = None, top_k: int = 20
) -> list[tuple[int, float]]:
    """Return up to top_k (note_id, cosine_similarity) pairs, highest first."""
    query_vector = get_embedding_model().encode(query).tolist()
    distance = Note.embedding.cosine_distance(query_vector)

    stmt = select(Note.id, distance.label("distance")).where(Note.embedding.isnot(None))
    clause = _patient_filter_clause(Note.patient_id, patient_id)
    if clause is not None:
        stmt = stmt.where(clause)
    stmt = stmt.order_by(distance).limit(top_k)

    rows = db.execute(stmt).all()
    return [(note_id, 1.0 - dist) for note_id, dist in rows]


def reciprocal_rank_fusion(
    *rankings: list[tuple[int, float]], k: int = 60
) -> list[tuple[int, float]]:
    """Combine ranked (id, score) lists via RRF: sum(1 / (k + rank)) per id.

    Only rank order matters here, not the raw scores — this is what makes
    RRF a sane way to combine BM25 and cosine-similarity scores, which
    aren't on comparable scales.
    """
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, (item_id, _score) in enumerate(ranking, start=1):
            fused[item_id] = fused.get(item_id, 0.0) + 1.0 / (k + rank)
    return sorted(fused.items(), key=lambda pair: pair[1], reverse=True)


def rerank(query: str, candidates: list[Note], top_k: int) -> list[tuple[Note, float]]:
    """Cross-encoder rerank of `candidates` against `query`, best first."""
    if not candidates:
        return []
    pairs = [(query, note.content) for note in candidates]
    scores = get_reranker().predict(pairs)
    ranked = sorted(zip(candidates, scores), key=lambda pair: pair[1], reverse=True)
    return [(note, float(score)) for note, score in ranked[:top_k]]


@dataclass
class SearchResult:
    note_id: int
    content: str
    patient_ref: str
    date_prescribed: datetime.date | None
    drug_name: str
    score: float


def search(
    query: str,
    db: Session,
    *,
    patient_id: PatientFilter = None,
    fusion_k: int = 20,
    top_k: int = 5,
) -> list[SearchResult]:
    """Full hybrid pipeline: BM25 + dense -> RRF fuse -> cross-encoder rerank.

    Returns up to top_k results with source citations (anonymized patient
    ref + prescription date), best first.
    """
    bm25_ranked = bm25_search(query, db, patient_id=patient_id, top_k=fusion_k)
    dense_ranked = dense_search(query, db, patient_id=patient_id, top_k=fusion_k)
    fused = reciprocal_rank_fusion(bm25_ranked, dense_ranked)[:fusion_k]
    if not fused:
        return []

    candidate_ids = [note_id for note_id, _ in fused]
    rows = db.execute(
        select(Note, Patient.external_ref, Prescription.date_prescribed, Prescription.drug_name)
        .join(Patient, Note.patient_id == Patient.id)
        .join(Prescription, Note.prescription_id == Prescription.id)
        .where(Note.id.in_(candidate_ids))
    ).all()
    by_id = {note.id: (note, external_ref, date_prescribed, drug_name)
             for note, external_ref, date_prescribed, drug_name in rows}
    ordered_candidates = [by_id[nid][0] for nid in candidate_ids if nid in by_id]

    reranked = rerank(query, ordered_candidates, top_k)

    results = []
    for note, score in reranked:
        _, external_ref, date_prescribed, drug_name = by_id[note.id]
        results.append(
            SearchResult(
                note_id=note.id,
                content=note.content,
                patient_ref=external_ref,
                date_prescribed=date_prescribed,
                drug_name=drug_name,
                score=score,
            )
        )
    return results
