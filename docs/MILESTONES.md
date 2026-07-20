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
- [ ] Real dataset de-identified and loaded — `data/prescription.json`
      landed in the repo on 2026-07-20 (~4,097 patients / ~1,785 documents,
      real EHR export). **Not anonymized**: per-patient `name`,
      `fatherName`, `motherName`, `spouseName`, `phone`, `email`, `address`,
      `nationalId`, `dob` are present alongside clinical fields (`disease`,
      `medicineEntries`, `chiefComplaints`, `advices`, `investigations`,
      etc). Gitignored so it can't be committed by accident
      (see `.gitignore`), but nothing has been ingested from it yet.
      **Next step:** write a de-identification script that maps each real
      patient key to a synthetic `external_ref` (e.g. `PT-0001`), drops the
      PII fields above, and extracts only the clinical fields into a clean
      JSON shape the existing `--mapping` override can consume. Do this
      *before* running `load_prescriptions.py` against it.
- [x] Postgres schema designed: `patients`, `prescriptions`, `notes`
      (see [CLAUDE.md](../CLAUDE.md#schema))
- [x] Ingestion script loads data without errors —
      `backend/app/ingestion/load_prescriptions.py`
- [x] Spot-check: random rows match source data correctly

**Acceptance criteria:** Can run `SELECT count(*) FROM prescriptions;` and
get the expected row count with no null-corruption in key fields. **Verified**
2026-07-20: 70/70 records loaded, 0 rows with null `drug_name`/`patient_id`,
5-row random spot-check matched source JSON exactly, re-running with
`--truncate` is idempotent (no duplication).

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
