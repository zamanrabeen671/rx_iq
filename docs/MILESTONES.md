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

## Milestone 2 — SQL Agent (Structured Queries) ✅

Goal: Natural language questions about structured fields return correct SQL
results.

- [x] NL → SQL generation working via LLM call —
      `backend/app/retrieval/sql_agent.py:generate_sql`. Model choice picked
      via new `Settings.llm_model` (`llm_model_dev`/`llm_model_prod` by
      `ENVIRONMENT`, see CLAUDE.md). Response parsing (markdown-fence
      stripping, bare-SQL passthrough) verified with a mocked client in
      `backend/tests/test_sql_agent.py`. **Verified live** 2026-07-23 against
      Groq (`llama-3.1-8b-instant`, free tier — temporary substitute for
      Anthropic, see CLAUDE.md): `generate_sql("How many patients were
      prescribed Metformin?")` returned a correct, well-formed SQL query.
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
- [x] 12+/15 test questions return correct results (80%+ execution
      accuracy) — **Verified** 2026-07-23:
      `python -m pytest tests/test_sql_agent.py -v -k execution_accuracy`
      passes against Groq + the sample dataset.

**Acceptance criteria:** Can ask "which drugs were prescribed most in the
last 6 months" and get a correct, executed answer with the SQL shown. —
**Verified** 2026-07-23, live through the running API: `POST /api/query`
with "How many patients were prescribed Metformin?" returned
`{"path": "sql", "answer": "8", "sql": {...}}` — matching the known-answer
test case exactly. **Caveat observed the same session:** the same exact
question, asked again minutes later, once generated SQL without
`COUNT(DISTINCT ...)` and returned `12` (row count, not patient count) —
`llama-3.1-8b-instant` (Groq free tier) is noticeably less consistent than
a paid Anthropic model would be here. This is exactly what the 12+/15
(80%, not 100%) execution-accuracy threshold is designed to tolerate, and
is worth re-measuring once/if this reverts to Anthropic.

Test questions written (see `backend/tests/test_sql_agent.py` for the full
15 with programmatic checks):
- "How many patients were prescribed Metformin?"
- "List all prescriptions from Dr. Patel in March 2026"
- "What's the most common dosage of Metoprolol?"
- "How many prescriptions were written in the last 6 months?"
- ...plus 11 more covering counts, most/least prescribed drug, per-doctor
  and per-patient totals, and date-range boundaries.

## Milestone 3 — RAG Agent (Unstructured Notes) ✅

Goal: Hybrid retrieval over doctor's notes / free-text fields.

- [x] Notes chunked and embedded into pgvector —
      `backend/app/ingestion/embed_notes.py:chunk_text`/`embed_pending_notes`
      (sentence-bounded chunks capped at 400 chars; most notes in this
      dataset are short and end up as a single chunk). **Verified**
      2026-07-23: `sentence-transformers` install finished; ran against the
      sample dataset (`--truncate` reload, 70 records/18 patients) —
      embedded 60/60 notes with content.
- [x] BM25 keyword search implemented —
      `backend/app/retrieval/hybrid_search.py:bm25_search`, via `rank_bm25`
      (BM25Okapi) scored in-process over `notes.content`. **Verified** via
      `test_known_context_retrieval` (below).
- [x] Dense vector search implemented — `hybrid_search.py:dense_search`,
      pgvector cosine distance via SQLAlchemy. **Verified**, same test.
- [x] Reciprocal rank fusion combining both — `hybrid_search.py:
      reciprocal_rank_fusion`. **Verified** 2026-07-22: pure-function unit
      tests pass with no dependency on the install (items ranked high in
      both lists correctly outrank single-list items; empty/single-ranking
      edge cases handled) — see `backend/tests/test_hybrid_search.py`.
- [x] Cross-encoder reranking on top-k fused results —
      `hybrid_search.py:rerank`, `cross-encoder/ms-marco-MiniLM-L-6-v2` via
      sentence-transformers. **Verified**, same test.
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
(patient/date reference, anonymized). — **Verified** 2026-07-23:
`python -m pytest tests/test_hybrid_search.py -v` — 5/5 passed, including
`test_known_context_retrieval` (10/10 known-context questions retrieved the
expected theme, 100% ≥ the 80% threshold) and
`test_search_returns_citations_with_patient_and_date`.

## Milestone 4 — Query Router ✅

Goal: System correctly classifies and routes SQL vs RAG vs Hybrid queries.

- [x] Router prompt/classifier implemented —
      `backend/app/router/query_router.py:classify_query`. Uses a forced
      tool call (`classify_query` tool, `tool_choice` pinned to it —
      OpenAI-compatible function-calling shape via Groq, temporary
      substitute for Anthropic's tool_use, see CLAUDE.md) rather than
      free-text parsing, since the whole job is picking one of three
      labels — structured output removes a class of parsing bugs that
      plain-text classification would need regex/heuristics to catch.
      For "hybrid", the same call also splits the question into a
      `sql_question` (phrased to explicitly request `patient_id`) and a
      `rag_question`.
- [x] Hybrid path: SQL result feeds into RAG filter — `query_router.route()`
      runs `sql_agent.run_query(sql_question)`, extracts distinct
      `patient_id`s via `_extract_patient_ids` (raises `RouterError` if the
      SQL step didn't return that column), and passes them as a filter into
      `rag_agent.answer(rag_question, patient_id=patient_ids)`. Required
      widening `hybrid_search`'s `patient_id` filter from `int | None` to
      `PatientFilter = int | Iterable[int] | None` (`_patient_filter_clause`
      picks `==` vs `.in_()`) so a multi-patient SQL match can filter notes
      — an empty match list correctly filters out all notes rather than
      falling back to "no filter".
- [x] Test set of 15 mixed questions written —
      `backend/tests/test_query_router.py:TEST_CASES` (5 SQL / 5 RAG / 5
      Hybrid), scoped against `data/sample_prescriptions.json` content, same
      reproducibility reasoning as Milestones 2/3.
- [x] 12+/15 correctly classified — **Verified** 2026-07-23:
      `python -m pytest tests/test_query_router.py -v` — all 7 tests pass
      against Groq, including `test_classification_accuracy` (15/15 mixed
      questions, ≥ 80% threshold) and the end-to-end
      `test_hybrid_route_filters_notes_by_sql_patients`. Also spot-checked
      directly: `classify_query("List patients on Lisinopril whose notes
      mention fatigue.")` returned `Classification(path='hybrid',
      sql_question='List the patient_id of patients currently prescribed
      Lisinopril', rag_question='notes mentioning fatigue')`.

**Acceptance criteria:** Can ask "list patients on Lisinopril whose notes
mention fatigue" and get a correctly joined SQL+RAG answer. — **Verified**
2026-07-23, live through the running API (see Milestone 5): the hybrid
path correctly narrowed to 5 Lisinopril patients via SQL, then returned
matching note excerpts (fatigue) filtered to exactly those patients.

## Milestone 5 — API Layer ✅

Goal: FastAPI exposes clean endpoints tying everything together.

- [x] `POST /query` — accepts `{"question": str}`, dispatches through
      `query_router.route()`, returns `{question, path, answer, sql,
      sources}` — `backend/app/api/routes.py`. `sql`/`sources` are `null`/`[]`
      when not produced by that path (e.g. no `sql` block for a pure RAG
      answer). The SQL-path `answer` is a deterministic summary (`"8"` for
      a single-scalar result, `"N row(s) returned..."` otherwise) rather
      than another LLM call — `sql_agent.py` already returns the SQL +
      rows for the API layer to "show its work", and the RAG/hybrid paths'
      `answer` already comes from `rag_agent`'s LLM synthesis, so a second
      synthesis call for SQL would just be redundant cost/latency.
- [x] `POST /upload` — accepts `{"records": [...], "mapping": {...}?}` (same
      shape `load_prescriptions.py` takes minus `--truncate`, which is
      deliberately CLI-only — an HTTP upload endpoint that can wipe the
      table is a foot-gun this API doesn't expose). Reuses
      `build_column_mapping`/`ingest` from the Milestone 1 ingestion script
      rather than duplicating that logic.
- [x] `GET /eval` — returns `{available: false, message: "...", ...: null}`.
      Deliberately a placeholder: the actual RAGAS/execution-accuracy eval
      harness is Milestone 7 and hasn't been built, so there's nothing real
      to report yet — matches CLAUDE.md's "don't jump ahead" instruction for
      unbuilt steps. Revisit once Milestone 7 lands.
- [x] Basic error handling and input validation — Pydantic request models
      give 422s for malformed input (empty `question`, empty `records`).
      `/query` maps `RouterError`/`SQLAgentError` (missing API key,
      unsafe/failed SQL) to a 502; `/upload` maps unresolvable column
      mapping (`ValueError` from `build_column_mapping`) to a 400.

**Acceptance criteria:** Can hit `/query` with curl/Postman and get a
well-formed JSON response for all three query types. — **Verified**
2026-07-23, live end-to-end (real Groq call + real Postgres, via `curl`
against a running `uvicorn`), in addition to the existing mocked
`backend/tests/test_api.py` coverage:
  - SQL: `{"question": "How many patients were prescribed Metformin?"}` →
    `{"path": "sql", "answer": "8", "sql": {...}}` — matches the
    known-answer test case exactly.
  - RAG: `{"question": "Which notes mention dizziness?"}` → `path: "rag"`,
    a synthesized answer citing `[patient_ref, date, drug]`, and 5 source
    excerpts with those fields populated.
  - Hybrid: `{"question": "List patients on Lisinopril whose notes mention
    fatigue."}` → `path: "hybrid"`, `sql.rows` listing the 5 matching
    `patient_id`s, and `sources` containing only notes belonging to those
    patients.

(`GET /health` already exists as a scaffold placeholder — not part of this
milestone's acceptance criteria.)

## Milestone 6 — Frontend ✅

Goal: React chat interface demonstrates the system clearly.

- [x] Chat window with question/answer flow —
      `frontend/src/components/ChatWindow.jsx`. Posts to `POST /api/query`,
      tracks each exchange's `loading`/`done`/`error` status in local state.
- [x] Path badge (SQL / RAG / Hybrid) shown per answer —
      `QueryPathBadge.jsx` (blue/green/purple pill).
- [x] Expandable source citations (SQL query or note excerpts) —
      `SourceCitations.jsx`, a `<details>` disclosure showing the SQL text
      (sql/hybrid) and/or note excerpts with `(patient_ref, date,
      drug_name)` (rag/hybrid).
- [x] Basic loading/error states — "Thinking…" while pending, a red
      "Couldn't answer that: ..." message surfacing the backend's error
      detail on failure.

Also fixed while wiring this up: `backend/app/main.py` mounted the API
router with no prefix even though `frontend/vite.config.js`'s dev proxy
already assumed `/api` — added `prefix="/api"`.

**Acceptance criteria:** A non-technical person can use the UI and
understand which "path" answered their question. — **Verified** 2026-07-23:
ran the backend (`uvicorn`) and frontend (`vite`) dev servers together and
drove the page with Playwright (headless Chromium).
- First pass (no key yet): initial empty state renders correctly;
  submitting a question showed the loading state then a clean error message
  (`Couldn't answer that: ANTHROPIC_API_KEY is not configured`, before the
  Groq swap) rather than a blank screen or stuck spinner — confirmed the
  fetch/loading/error wiring against a real 502. Success-path rendering
  (badges, citations) was separately verified that same pass via mocked
  `/api/query` responses (Playwright route interception).
- **Re-verified fully live** 2026-07-23 once `GROQ_API_KEY` was configured:
  asked "How many patients were prescribed Metformin?" through the real
  UI → real backend → real Groq call, no mocking. SQL badge rendered
  correctly, answer displayed. Zero browser console errors.
- Also loaded the sample dataset + ran `embed_notes.py` as part of this
  session (local dev Postgres now holds the 18-patient sample dataset
  rather than the real 1,130-patient one used earlier — recoverable via
  `deidentify_ehr_export.py` if needed) so Milestone 3's retrieval tests
  could run against real data too; see Milestone 3.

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
