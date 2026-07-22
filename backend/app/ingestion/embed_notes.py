"""Step 3: chunk and embed `notes.content` into `notes.embedding` (pgvector).

Reads notes rows with embedding IS NULL, splits any note whose content
exceeds MAX_CHUNK_CHARS into sentence-bounded chunks, embeds each chunk with
the model configured in Settings.embedding_model, and writes the resulting
vectors back in batches. Most notes in this dataset are a sentence or two
and end up as a single chunk (the original row, updated in place); longer
notes get extra Note rows inserted for the additional chunks, all pointing
at the same prescription_id/patient_id as the original.

Usage:
    python -m app.ingestion.embed_notes
    python -m app.ingestion.embed_notes --batch-size 128 --limit 500
"""

from __future__ import annotations

import argparse
import re

from sentence_transformers import SentenceTransformer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import Note
from app.db.session import SessionLocal

MAX_CHUNK_CHARS = 400

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def chunk_text(content: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split `content` into <= max_chars chunks without breaking sentences.

    Notes here are short clinical free text; most fit under max_chars and
    come back as a single chunk. Longer notes are grouped into runs of
    consecutive sentences, each run kept under max_chars.
    """
    content = content.strip()
    if not content:
        return []
    if len(content) <= max_chars:
        return [content]

    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(content) if s.strip()]
    if not sentences:
        return [content]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for sentence in sentences:
        added_len = len(sentence) + (1 if current else 0)
        if current and current_len + added_len > max_chars:
            chunks.append(" ".join(current))
            current = [sentence]
            current_len = len(sentence)
        else:
            current.append(sentence)
            current_len += added_len
    if current:
        chunks.append(" ".join(current))
    return chunks


_model: SentenceTransformer | None = None


def get_embedding_model() -> SentenceTransformer:
    global _model
    if _model is None:
        _model = SentenceTransformer(get_settings().embedding_model)
    return _model


def embed_pending_notes(
    db: Session, *, batch_size: int = 64, limit: int | None = None
) -> int:
    """Embed all notes with embedding IS NULL, splitting long ones into
    extra chunk rows. Returns the count of original notes processed."""
    model = get_embedding_model()

    query = select(Note).where(Note.embedding.is_(None)).order_by(Note.id)
    if limit is not None:
        query = query.limit(limit)
    pending = db.execute(query).scalars().all()

    for i in range(0, len(pending), batch_size):
        batch = pending[i : i + batch_size]
        work: list[tuple[Note, int, str]] = [
            (note, idx, chunk)
            for note in batch
            for idx, chunk in enumerate(chunk_text(note.content))
        ]
        if not work:
            continue

        vectors = model.encode([w[2] for w in work], show_progress_bar=False)

        new_notes: list[Note] = []
        for (note, idx, chunk), vector in zip(work, vectors):
            if idx == 0:
                note.content = chunk
                note.embedding = vector.tolist()
            else:
                new_notes.append(
                    Note(
                        prescription_id=note.prescription_id,
                        patient_id=note.patient_id,
                        content=chunk,
                        embedding=vector.tolist(),
                    )
                )
        db.add_all(new_notes)
        db.commit()

    return len(pending)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument(
        "--limit", type=int, default=None, help="Only embed the first N pending notes (for dev/testing)"
    )
    args = parser.parse_args()

    db = SessionLocal()
    try:
        count = embed_pending_notes(db, batch_size=args.batch_size, limit=args.limit)
    finally:
        db.close()
    print(f"Embedded {count} notes ({get_settings().embedding_model}).")


if __name__ == "__main__":
    main()
