"""De-identify the real EHR export into a flat file `load_prescriptions.py` can ingest.

Source shape (`data/prescription.json`): {"Patient": [...], "Document": [...]},
each entry a {"key": ..., "value": {...}} pair from what looks like a clinic
practice-management export. `Patient.value` carries per-patient PII (name,
fatherName, motherName, spouseName, phone, email, address, nationalId, dob,
...) alongside an opaque id. `Document.value` is one clinical encounter
(type PRESCRIPTION) linked to a patient by id, holding `medicineEntries`
(one per prescribed drug) plus free-text clinical fields (chiefComplaints,
onExaminations, investigations, advices). All documents in this export also
carry a single real practitioner identifier (`doctorId`).

This script:
  - maps each patient id to a synthetic `external_ref` (PT-0001, ...),
    derived only from sorting the opaque ids -- never from name/PII fields
  - maps `doctorId` to a synthetic prescriber code (DR-001, ...) the same way
  - drops every Patient PII field entirely; only `id` is read, and only to
    build the external_ref mapping
  - flattens each medicineEntry into one canonical record (patient_id,
    drug_name, dosage, frequency, prescriber, date, notes) matching
    load_prescriptions.py's canonical field names exactly, so the output
    needs no --mapping override

Usage:
    python -m app.ingestion.deidentify_ehr_export ../data/prescription.json \
        --out ../data/prescriptions_deidentified.json

Residual risk: chief complaints / advices / investigations are free text
written by the source doctor and could theoretically contain incidental
identifying detail (e.g. a name typed into a note). This script strips
*structured* PII fields only; it does not scan free text for names.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Free-text advice/complaint fields can embed the clinic's contact number
# (Bengali or Latin digits) inside otherwise-generic boilerplate, e.g.
# "For emergency contact: 01886639867" -- observed in the real export even
# though phone numbers are never a *structured* field on Document. Redact
# any run of digits long enough to be a phone number rather than a clinical
# value (SPO2/BP/pulse readings top out well under 6 consecutive digits).
_PHONE_RUN = re.compile(r"[০-৯0-9]{6,}")


def redact_phone_numbers(text: str) -> str:
    return _PHONE_RUN.sub("[redacted]", text)


@dataclass
class DeidentifyStats:
    patients_mapped: int = 0
    doctors_mapped: int = 0
    documents_total: int = 0
    documents_skipped_no_medicine: int = 0
    documents_skipped_no_patient_ref: int = 0
    medicine_entries_skipped_no_name: int = 0
    records_emitted: int = 0
    external_refs_used: set[str] = field(default_factory=set)


def build_ref_mapping(ids: set[str], prefix: str) -> dict[str, str]:
    """Deterministic id -> synthetic ref mapping, sorted by the opaque id itself."""
    return {raw_id: f"{prefix}-{i:04d}" for i, raw_id in enumerate(sorted(ids), start=1)}


def collect_entity_names(entries: list[dict] | None) -> list[str]:
    names = []
    for entry in entries or []:
        name = (entry.get("entity") or {}).get("name")
        if name:
            names.append(name)
    return names


def build_document_notes(doc_data: dict) -> str | None:
    sections = []
    if cc := collect_entity_names(doc_data.get("chiefComplaints")):
        sections.append("Chief complaints: " + "; ".join(cc))
    if oe := collect_entity_names(doc_data.get("onExaminations")):
        sections.append("On examination: " + "; ".join(oe))
    if inv := collect_entity_names(doc_data.get("investigations")):
        sections.append("Investigations: " + "; ".join(inv))
    if adv := collect_entity_names(doc_data.get("advices")):
        sections.append("Advice: " + "; ".join(adv))
    return "\n".join(sections) if sections else None


def build_frequency(entry: dict) -> str | None:
    parts = []
    times, times_unit = entry.get("times"), entry.get("timesUnit")
    if times:
        parts.append(f"{times} {times_unit}".strip())
    duration_interval, duration_unit = entry.get("durationInterval"), entry.get("durationUnit")
    if duration_interval:
        parts.append(f"for {duration_interval} {duration_unit}".strip())
    return ", ".join(parts) if parts else None


def build_dosage(medicine: dict) -> str | None:
    strengths = medicine.get("strengths") or []
    return ", ".join(strengths) if strengths else None


def transform(export: dict, stats: DeidentifyStats) -> list[dict]:
    patient_ids = {p["value"]["id"] for p in export.get("Patient", [])}
    patient_ref_map = build_ref_mapping(patient_ids, "PT")
    stats.patients_mapped = len(patient_ref_map)

    doctor_ids = {
        d["value"]["doctorId"]
        for d in export.get("Document", [])
        if d["value"].get("doctorId")
    }
    doctor_ref_map = build_ref_mapping(doctor_ids, "DR")
    stats.doctors_mapped = len(doctor_ref_map)

    records: list[dict] = []
    for doc in export.get("Document", []):
        value = doc["value"]
        if value.get("type") != "PRESCRIPTION":
            continue
        stats.documents_total += 1

        doc_data = value.get("data") or {}
        medicine_entries = doc_data.get("medicineEntries") or []
        if not medicine_entries:
            stats.documents_skipped_no_medicine += 1
            continue

        patient_ref = patient_ref_map.get(value.get("patientId"))
        if patient_ref is None:
            stats.documents_skipped_no_patient_ref += 1
            continue

        prescriber_ref = doctor_ref_map.get(value.get("doctorId"))
        date_str = (doc_data.get("createdAt") or value.get("createdAt") or "")[:10] or None
        document_notes = build_document_notes(doc_data)

        for entry in medicine_entries:
            medicine = entry.get("medicine") or {}
            drug_name = medicine.get("_name_with_strength") or medicine.get("name")
            if not drug_name:
                stats.medicine_entries_skipped_no_name += 1
                continue

            entry_notes = document_notes
            remark_names = [r.get("name") for r in (entry.get("remarks") or []) if r.get("name")]
            if remark_names:
                remark_text = "Instructions: " + "; ".join(remark_names)
                entry_notes = f"{document_notes}\n{remark_text}" if document_notes else remark_text
            if entry_notes:
                entry_notes = redact_phone_numbers(entry_notes)

            records.append(
                {
                    "patient_id": patient_ref,
                    "drug_name": drug_name,
                    "dosage": build_dosage(medicine),
                    "frequency": build_frequency(entry),
                    "prescriber": prescriber_ref,
                    "date": date_str,
                    "notes": entry_notes,
                }
            )
            stats.external_refs_used.add(patient_ref)

    stats.records_emitted = len(records)
    return records


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("json_path", type=Path, help="Path to the raw EHR export (data/prescription.json)")
    parser.add_argument(
        "--out", type=Path, default=None, help="Output path (default: <input>_deidentified.json next to input)"
    )
    args = parser.parse_args()

    out_path = args.out or args.json_path.with_name(args.json_path.stem + "_deidentified.json")

    export = json.loads(args.json_path.read_text())
    stats = DeidentifyStats()
    records = transform(export, stats)

    out_path.write_text(json.dumps(records, ensure_ascii=False, indent=2))

    print(f"Patients mapped: {stats.patients_mapped} (used in output: {len(stats.external_refs_used)})")
    print(f"Doctors mapped: {stats.doctors_mapped}")
    print(f"Prescription documents: {stats.documents_total}")
    print(f"  skipped (no medicineEntries): {stats.documents_skipped_no_medicine}")
    print(f"  skipped (no patient ref match): {stats.documents_skipped_no_patient_ref}")
    print(f"Medicine entries skipped (no drug name): {stats.medicine_entries_skipped_no_name}")
    print(f"Records emitted: {stats.records_emitted} -> {out_path}")


if __name__ == "__main__":
    main()
