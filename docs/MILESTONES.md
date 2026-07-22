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

- [x] NL → SQL generation working via LLM call —
      `backend/app/retrieval/sql_agent.py:generate_sql`. Model choice picked
      via new `Settings.llm_model` (`llm_model_dev`/`llm_model_prod` by
      `ENVIRONMENT`, see CLAUDE.md). Response parsing (markdown-fence
      stripping, bare-SQL passthrough) verified with a mocked client in
      `backend/tests/test_sql_agent.py`; **not yet exercised against the
      real Anthropic API** — no `ANTHROPIC_API_KEY` configured in this dev
      environment. Needs a live run before this is fully "confirmed
      working."
- [x] Read-only validation blocks DROP/DELETE/UPDATE/INSERT/ALTER —
      `is_read_only_sql` in the same file: single-statement only, strips
      comments, requires SELECT/WITH, blocks a keyword denylist (including
      `INTO`, to catch `SELECT ... INTO new_table`). **Verified** 2026-07-22:
      23 unit tests pass (5 valid SELECT/WITH variants accepted, 16 unsafe
      variants rejected — DROP, DELETE, UPDATE, INSERT, ALTER, TRUNCATE,
      stacked statements, `SELECT INTO`, `COPY`, `CREATE`, `GRANT`, a
      comment-hidden DROP). Also manually confirmed end-to-end against the
      live DB: a generated `DROP TABLE patients` is rejected by
      `run_query` before execution, and `patients` is provably intact
      immediately after (row count unchanged).
- [x] Test set of 15 known-answer questions written —
      `backend/tests/test_sql_agent.py:_build_test_cases`, scoped against
      `data/sample_prescriptions.json` (the repo's reproducible dataset;
      the real de-identified dataset is gitignored/local-only per
      Milestone 1).
- [ ] 12+/15 test questions return correct results (80%+ execution
      accuracy) — **not yet run.** `test_execution_accuracy` self-skips
      with a clear reason if `ANTHROPIC_API_KEY` is unset or if the DB
      doesn't currently hold the sample dataset (this local DB currently
      has the real 1,130-patient dataset loaded, not the 70-record
      sample). To actually verify this item:
      ```
      cd backend
      # set ANTHROPIC_API_KEY in .env
      python -m app.ingestion.load_prescriptions ../data/sample_prescriptions.json --truncate
      python -m pytest tests/test_sql_agent.py -v -k execution_accuracy
      ```

**Acceptance criteria:** Can ask "which drugs were prescribed most in the
last 6 months" and get a correct, executed answer with the SQL shown. —
**Not yet verified end-to-end** (same API-key blocker as above).

Test questions written (see `backend/tests/test_sql_agent.py` for the full
15 with programmatic checks):
- "How many patients were prescribed Metformin?"
- "List all prescriptions from Dr. Patel in March 2026"
- "What's the most common dosage of Metoprolol?"
- "How many prescriptions were written in the last 6 months?"
- ...plus 11 more covering counts, most/least prescribed drug, per-doctor
  and per-patient totals, and date-range boundaries.

## Milestone 3 — RAG Agent (Unstructured Notes)

Goal: Hybrid retrieval over doctor's notes / free-text fields.

- [ ] Notes chunked and embedded into pgvector —
      `backend/app/ingestion/embed_notes.py:chunk_text`/`embed_pending_notes`
      written (sentence-bounded chunks capped at 400 chars; most notes in
      this dataset are short and end up as a single chunk). **Not yet run**
      — blocked on `sentence-transformers` finishing install in this dev
      environment (pulls in torch; large download, still in progress). No
      notes have embeddings populated yet.
- [ ] BM25 keyword search implemented —
      `backend/app/retrieval/hybrid_search.py:bm25_search`, via `rank_bm25`
      (BM25Okapi) scored in-process over `notes.content`. Written, not yet
      run against real data (same install blocker).
- [ ] Dense vector search implemented — `hybrid_search.py:dense_search`,
      pgvector cosine distance via SQLAlchemy. Written, not yet run.
- [ ] Reciprocal rank fusion combining both — `hybrid_search.py:
      reciprocal_rank_fusion`. **Verified** 2026-07-22: pure-function unit
      tests pass with no dependency on the install (items ranked high in
      both lists correctly outrank single-list items; empty/single-ranking
      edge cases handled) — see `backend/tests/test_hybrid_search.py`.
- [ ] Cross-encoder reranking on top-k fused results —
      `hybrid_search.py:rerank`, `cross-encoder/ms-marco-MiniLM-L-6-v2` via
      sentence-transformers. Written, not yet run.
- [x] Test set of 10 known-context questions written —
      `backend/tests/test_hybrid_search.py:TEST_CASES`, scoped against
      `data/sample_prescriptions.json` notes content (same reproducibility
      reasoning as Milestone 2's SQL test set). Grades on whether the
      retrieved excerpts contain the expected theme/keyword rather than
      matching one specific patient, since the sample data's notes reuse a
      small set of template sentences across many (patient, date) pairs —
      exact-identity matching would produce spurious ties.

**Acceptance criteria:** Can ask "find notes mentioning dizziness after a
new prescription" and get relevant note excerpts with source citations
(patient/date reference, anonymized). — **Not yet verified end-to-end.**

Remaining to actually verify this milestone once the install finishes:
```
cd backend
python -m app.ingestion.load_prescriptions ../data/sample_prescriptions.json --truncate
python -m app.ingestion.embed_notes
python -m pytest tests/test_hybrid_search.py -v
```
(Also also fine to run against the currently-loaded real 1,130-patient
dataset for a mechanical smoke test — `embed_notes.py` only fills
`embedding IS NULL` rows, it's additive/non-destructive — but the 10
known-context questions themselves are written against the sample
dataset's specific note content, so they'll self-skip on other data, same
as Milestone 2's SQL test set.)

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
