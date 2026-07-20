"""Load prescription records from a JSON file into Postgres.

Usage:
    python -m app.ingestion.load_prescriptions data/sample_prescriptions.json
    python -m app.ingestion.load_prescriptions data/mine.json --mapping data/mine_mapping.json
    python -m app.ingestion.load_prescriptions data/sample_prescriptions.json --truncate

Input format: a JSON array of objects, or an object with a top-level
"records" array. Each record represents one prescription for one patient.

Column mapping: source field names rarely match our canonical schema
(patient_id, drug_name, dosage, frequency, prescriber, date, notes), so this
script auto-detects common aliases (see DEFAULT_ALIASES below) and falls
back to exact/case-insensitive matches on the canonical names themselves.
To override for a dataset with unusual field names, pass --mapping pointing
at a JSON file of {canonical_field: source_field}, e.g.:
    {"patient_id": "pt_id", "drug_name": "medication", "date": "rx_date"}
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.db.models import Note, Patient, Prescription
from app.db.session import SessionLocal

CANONICAL_FIELDS = [
    "patient_id",
    "drug_name",
    "dosage",
    "frequency",
    "prescriber",
    "date",
    "notes",
]

REQUIRED_FIELDS = {"patient_id", "drug_name"}

# Common alternate spellings we'll auto-detect, keyed by canonical field.
DEFAULT_ALIASES: dict[str, list[str]] = {
    "patient_id": ["patient_id", "patientid", "patient", "pt_id", "mrn", "patient_ref"],
    "drug_name": ["drug_name", "drug", "medication", "med_name", "rx_drug"],
    "dosage": ["dosage", "dose", "strength"],
    "frequency": ["frequency", "freq", "sig"],
    "prescriber": ["prescriber", "doctor", "provider", "physician", "prescribing_dr"],
    "date": ["date", "date_prescribed", "rx_date", "prescription_date", "written_date"],
    "notes": ["notes", "note", "comments", "free_text", "clinical_notes"],
}


@dataclass
class LoadStats:
    total: int = 0
    loaded: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def build_column_mapping(
    sample_record: dict, override: dict[str, str] | None = None
) -> dict[str, str]:
    """Resolve canonical_field -> actual key present in the source JSON."""
    override = override or {}
    lower_keys = {k.lower(): k for k in sample_record.keys()}
    mapping: dict[str, str] = {}

    for canonical in CANONICAL_FIELDS:
        if canonical in override:
            mapping[canonical] = override[canonical]
            continue
        for alias in DEFAULT_ALIASES.get(canonical, [canonical]):
            if alias.lower() in lower_keys:
                mapping[canonical] = lower_keys[alias.lower()]
                break

    missing_required = REQUIRED_FIELDS - mapping.keys()
    if missing_required:
        raise ValueError(
            f"Could not resolve required field(s) {sorted(missing_required)} "
            f"from source columns {sorted(sample_record.keys())}. "
            "Pass --mapping with an explicit {canonical: source_field} JSON file."
        )
    return mapping


def parse_date(value) -> datetime.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime.date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognized date format: {value!r}")


def load_records(path: Path) -> list[dict]:
    raw = json.loads(path.read_text())
    if isinstance(raw, dict) and "records" in raw:
        raw = raw["records"]
    if not isinstance(raw, list):
        raise ValueError("Expected a JSON array of records, or {'records': [...]}")
    return raw


def get_or_create_patient(db: Session, cache: dict[str, Patient], external_ref: str) -> Patient:
    if external_ref in cache:
        return cache[external_ref]
    patient = db.query(Patient).filter_by(external_ref=external_ref).one_or_none()
    if patient is None:
        patient = Patient(external_ref=external_ref)
        db.add(patient)
        db.flush()  # assigns patient.id without committing
    cache[external_ref] = patient
    return patient


def ingest(
    db: Session, records: list[dict], mapping: dict[str, str], truncate: bool = False
) -> LoadStats:
    stats = LoadStats(total=len(records))

    if truncate:
        db.query(Note).delete()
        db.query(Prescription).delete()
        db.query(Patient).delete()

    patient_cache: dict[str, Patient] = {}

    for i, record in enumerate(records, start=1):
        try:
            patient_ref = str(record.get(mapping["patient_id"], "")).strip()
            drug_name = str(record.get(mapping["drug_name"], "")).strip()
            if not patient_ref or not drug_name:
                raise ValueError("missing required patient_id or drug_name")

            patient = get_or_create_patient(db, patient_cache, patient_ref)

            notes_text = record.get(mapping.get("notes", ""), None)
            notes_text = str(notes_text).strip() if notes_text not in (None, "") else None

            prescription = Prescription(
                patient_id=patient.id,
                drug_name=drug_name,
                dosage=_clean(record.get(mapping.get("dosage", ""))),
                frequency=_clean(record.get(mapping.get("frequency", ""))),
                prescriber=_clean(record.get(mapping.get("prescriber", ""))),
                date_prescribed=parse_date(record.get(mapping.get("date", ""))),
                raw_notes=notes_text,
            )
            db.add(prescription)
            db.flush()

            if notes_text:
                db.add(
                    Note(
                        prescription_id=prescription.id,
                        patient_id=patient.id,
                        content=notes_text,
                        embedding=None,  # populated in Step 3 (embed_notes.py)
                    )
                )

            stats.loaded += 1
        except Exception as exc:  # noqa: BLE001 - collect and continue
            stats.skipped += 1
            stats.errors.append(f"record {i}: {exc}")

    db.commit()
    return stats


def _clean(value) -> str | None:
    if value in (None, ""):
        return None
    return str(value).strip()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("json_path", type=Path, help="Path to the prescriptions JSON file")
    parser.add_argument(
        "--mapping", type=Path, default=None, help="Optional JSON file overriding column mapping"
    )
    parser.add_argument(
        "--truncate", action="store_true", help="Clear existing patients/prescriptions/notes first"
    )
    args = parser.parse_args()

    records = load_records(args.json_path)
    if not records:
        print("No records found in input file.")
        sys.exit(1)

    override = json.loads(args.mapping.read_text()) if args.mapping else None
    mapping = build_column_mapping(records[0], override)
    print(f"Resolved column mapping: {mapping}")

    db = SessionLocal()
    try:
        stats = ingest(db, records, mapping, truncate=args.truncate)
    finally:
        db.close()

    print(f"Loaded {stats.loaded}/{stats.total} records ({stats.skipped} skipped).")
    if stats.errors:
        print("Errors:")
        for err in stats.errors[:20]:
            print(f"  - {err}")
        if len(stats.errors) > 20:
            print(f"  ... and {len(stats.errors) - 20} more")


if __name__ == "__main__":
    main()
