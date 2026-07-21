# RxIQ — Project Milestones

Hybrid Text-to-SQL + RAG assistant over prescription data. Track progress
here. Check off each item only when the acceptance criteria is met — not
just "code written."

## Milestone 1 — Data & Schema ✅

Goal: Prescription data is cleaned, anonymized, and loaded into Postgres.

- [x] Sample prescription dataset anonymized (synthetic, no real patient
      names/IDs) — `data/sample_prescriptions.json`, 70 records / 18
      patients, generated for development. Uses deliberately non-canonical
      field names to exercise the ingestion column-mapping logic.
- [x] Real dataset de-identified and loaded — `data/prescription.json`
      (real EHR export, ~4,097 patients / 1,785 `PRESCRIPTION` documents,
      nested `{"Patient": [...], "Document": [...]}` shape rather than a
      flat record list) is transformed by
      `backend/app/ingestion/deidentify_ehr_export.py` before ever reaching
      `load_prescriptions.py`. The script:
      - maps each opaque `Patient.value.id` to a synthetic `external_ref`
        (`PT-0001`, ...), sorted deterministically — never derived from
        `name`/`fatherName`/`motherName`/`spouseName`/`phone`/`email`/
        `address`/`nationalId`/`dob`, which are never read at all;
      - maps the export's single real practitioner identifier (`doctorId:
        "raziul_islam"`) to a synthetic `prescriber` code (`DR-0001`) —
        this dataset covers one real doctor's full practice, so the
        prescriber needed the same treatment as patient PII;
      - flattens each document's `medicineEntries` into one prescription
        record per drug, with `notes` assembled from `chiefComplaints` /
        `onExaminations` / `investigations` / `advices`;
      - redacts any 6+ digit run (Bengali or Latin numerals) from the
        assembled notes — spot-checking the first transform output caught
        a clinic contact phone number embedded in boilerplate advice text
        (`জরুরী প্রয়জনে যোগাযোগ করুনঃ ০১৮৮৬৬৩৯৮৬৭`, in 5,077/13,418 records)
        that the structured-field allowlist alone wouldn't have stripped.
      Output (`data/prescriptions_deidentified.json`, 13,418 records) is
      gitignored — de-identified real clinical data still isn't something
      to ship in a public portfolio repo, so it stays local-only; only the
      synthetic sample dataset ships in the repo.
- [x] Postgres schema designed: `patients`, `prescriptions`, `notes`
      (see [CLAUDE.md](../CLAUDE.md#schema))
- [x] Ingestion script loads data without errors —
      `backend/app/ingestion/load_prescriptions.py`
- [x] Spot-check: random rows match source data correctly

**Acceptance criteria:** Can run `SELECT count(*) FROM prescriptions;` and
get the expected row count with no null-corruption in key fields. **Verified**
2026-07-20 (sample data): 70/70 records loaded, 0 rows with null
`drug_name`/`patient_id`, 5-row random spot-check matched source JSON
exactly, re-running with `--truncate` is idempotent (no duplication).
**Verified** 2026-07-21 (real, de-identified data): 13,418/13,418 records
loaded across 1,130 patients, 0 rows with null `drug_name`/`patient_id`,
`external_ref` values 100% match the `PT-####` synthetic pattern, DB-side
scan confirms no 6+ digit runs remain in `notes.content` and no trace of
the real practitioner name anywhere in `prescriptions`/`notes`.
Known residual risk: free-text clinical fields (chief complaints, advices,
investigations) are stripped of structured PII and scanned for embedded
phone numbers, but not exhaustively scrubbed of every possible incidental
identifier a doctor might type into free text — acceptable for local dev
use, which is why the transformed file stays out of the public repo.

## Milestone 2 — SQL Agent (Structured Queries)

Goal: Natural language questions about structured fields return correct SQL
results.

- [ ] NL → SQL generation working via LLM call
- [ ] Read-only validation blocks DROP/DELETE/UPDATE/INSERT/ALTER
- [ ] Test set of 15 known-answer questions written
- [ ] 12+/15 test questions return correct results (80%+ execution accuracy)

**Acceptance criteria:** Can ask "which drugs were prescribed most in the
last 6 months" and get a correct, executed answer with the SQL shown.

Example test questions to write:
- "How many patients were prescribed Metformin?"
- "List all prescriptions from Dr. X in March 2026"
- "What's the most common dosage of Lisinopril?"

## Milestone 3 — RAG Agent (Unstructured Notes)

Goal: Hybrid retrieval over doctor's notes / free-text fields.

- [ ] Notes chunked and embedded into pgvector
- [ ] BM25 keyword search implemented
- [ ] Dense vector search implemented
- [ ] Reciprocal rank fusion combining both
- [ ] Cross-encoder reranking on top-k fused results
- [ ] Test set of 10 known-context questions written

**Acceptance criteria:** Can ask "find notes mentioning dizziness after a
new prescription" and get relevant note excerpts with source citations
(patient/date reference, anonymized).

## Milestone 4 — Query Router

Goal: System correctly classifies and routes SQL vs RAG vs Hybrid queries.

- [ ] Router prompt/classifier implemented
- [ ] Hybrid path: SQL result feeds into RAG filter (e.g. patient IDs →
      note search)
- [ ] Test set of 15 mixed questions (5 SQL, 5 RAG, 5 Hybrid)
- [ ] 12+/15 correctly classified

**Acceptance criteria:** Can ask "list patients on Lisinopril whose notes
mention fatigue" and get a correctly joined SQL+RAG answer.

## Milestone 5 — API Layer

Goal: FastAPI exposes clean endpoints tying everything together.

- [ ] `POST /query` — accepts question, returns answer + path used + sources
- [ ] `POST /upload` — accepts new prescription data
- [ ] `GET /eval` — returns latest eval metrics
- [ ] Basic error handling and input validation

**Acceptance criteria:** Can hit `/query` with curl/Postman and get a
well-formed JSON response for all three query types.

(`GET /health` already exists as a scaffold placeholder — not part of this
milestone's acceptance criteria.)

## Milestone 6 — Frontend

Goal: React chat interface demonstrates the system clearly.

- [ ] Chat window with question/answer flow
- [ ] Path badge (SQL / RAG / Hybrid) shown per answer
- [ ] Expandable source citations (SQL query or note excerpts)
- [ ] Basic loading/error states

**Acceptance criteria:** A non-technical person can use the UI and
understand which "path" answered their question.

## Milestone 7 — Evaluation & Polish

Goal: Quantified metrics + resume-ready presentation.

- [ ] RAGAS metrics (faithfulness, context precision, answer relevancy)
      computed for RAG path
- [ ] Execution-accuracy metric computed for SQL path
- [ ] Before/after comparison: hybrid retrieval vs dense-only (shows the
      value of hybrid)
- [ ] README with architecture diagram, setup steps, and benchmark numbers
- [ ] Short demo GIF/video recorded

**Acceptance criteria:** Someone unfamiliar with the project can read the
README and understand what it does, how it works, and see quantified proof
it works well.

---

### Resume bullet (draft — refine once metrics are in)

Built a multi-modal RAG system routing natural-language queries between SQL
and hybrid semantic search (BM25 + dense + cross-encoder reranking) over a
real prescription dataset, achieving X% SQL execution accuracy and Y RAGAS
faithfulness score; deployed on AWS.
