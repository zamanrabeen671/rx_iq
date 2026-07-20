import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import Date, ForeignKey, Index, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.sql import func

# MiniLM-L6-v2 (see config.embedding_model) produces 384-dim embeddings.
# If the embedding model changes, this dimension and the ivfflat index must
# be updated together (Step 3).
EMBEDDING_DIM = 384


class Base(DeclarativeBase):
    pass


class Patient(Base):
    """A de-identified patient. `external_ref` is whatever anonymized
    identifier the source dataset uses — never a real name or MRN."""

    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(primary_key=True)
    external_ref: Mapped[str] = mapped_column(Text, unique=True, index=True)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    prescriptions: Mapped[list["Prescription"]] = relationship(
        back_populates="patient", cascade="all, delete-orphan"
    )


class Prescription(Base):
    __tablename__ = "prescriptions"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    drug_name: Mapped[str] = mapped_column(Text, index=True)
    dosage: Mapped[str | None] = mapped_column(Text)
    frequency: Mapped[str | None] = mapped_column(Text)
    prescriber: Mapped[str | None] = mapped_column(Text, index=True)
    date_prescribed: Mapped[datetime.date | None] = mapped_column(Date, index=True)
    raw_notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    patient: Mapped["Patient"] = relationship(back_populates="prescriptions")
    notes: Mapped[list["Note"]] = relationship(
        back_populates="prescription", cascade="all, delete-orphan"
    )


class Note(Base):
    """One chunk of free text derived from a prescription's notes field.
    Populated by ingestion with embedding=NULL; Step 3 fills in `embedding`
    and may split long notes into multiple chunks per prescription."""

    __tablename__ = "notes"

    id: Mapped[int] = mapped_column(primary_key=True)
    prescription_id: Mapped[int] = mapped_column(
        ForeignKey("prescriptions.id"), index=True
    )
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients.id"), index=True)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM))
    created_at: Mapped[datetime.datetime] = mapped_column(server_default=func.now())

    prescription: Mapped["Prescription"] = relationship(back_populates="notes")

    __table_args__ = (
        Index(
            "ix_notes_embedding",
            "embedding",
            postgresql_using="ivfflat",
            postgresql_with={"lists": 100},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
