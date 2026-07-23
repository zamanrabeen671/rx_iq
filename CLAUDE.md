# RxIQ

Hybrid Text-to-SQL + RAG assistant over prescription data. Portfolio project
for AI/Data Engineering job applications — code quality, clear architecture,
and testability matter as much as functionality.

## Stack

- **Database:** Postgres + pgvector (single DB for both structured data and
  embeddings — no separate vector store).
- **Backend:** FastAPI, SQLAlchemy 2.0 (typed `Mapped[...]` models), Alembic
  migrations, LLM calls via Groq's SDK (temporary — no funded Anthropic key
  yet; see "LLM provider" under Conventions).
- **Frontend:** React (Vite).
- **Local dev:** `docker-compose.yml` runs `pgvector/pgvector:pg16` on
  `localhost:5432` (db `rxiq`, user/pass `rxiq`/`rxiq`).

## Build order

The system is built in 7 steps, each confirmed working before the next
starts. Track progress in [docs/MILESTONES.md](docs/MILESTONES.md) — that
file has the acceptance criteria per step; keep it up to date as steps land.

1. Postgres schema + data ingestion — **done**
2. NL-to-SQL agent (structured queries only)
3. Note embedding + hybrid retrieval (BM25 + dense + rerank)
4. Query router (SQL vs RAG vs Hybrid)
5. FastAPI endpoints tying it together
6. React chat UI with path badges and source citations
7. Eval harness (RAGAS for RAG, execution-accuracy for SQL)

## Schema

Three tables, defined in [backend/app/db/models.py](backend/app/db/models.py):

- **`patients`** — `id`, `external_ref` (unique, the source dataset's
  already-anonymized patient identifier — never a real name/MRN),
  `created_at`.
- **`prescriptions`** — `id`, `patient_id` (FK), `drug_name`, `dosage`,
  `frequency`, `prescriber`, `date_prescribed`, `raw_notes` (the source
  free-text field, kept verbatim), `created_at`.
- **`notes`** — `id`, `prescription_id` (FK), `patient_id` (FK, denormalized
  for cheap filtering in hybrid search), `content`, `embedding`
  (`vector(384)`, nullable — populated by Step 3's `embed_notes.py`, not by
  ingestion), `created_at`. One row per prescription's notes today; Step 3
  may split long notes into multiple chunks per prescription.

`EMBEDDING_DIM = 384` in models.py matches `all-MiniLM-L6-v2`
(`Settings.embedding_model`). If the embedding model changes, update both
the dimension and the `ix_notes_embedding` ivfflat index together —
migrations are additive, this one isn't easily reversible without a
rebuild.

Migrations: `cd backend && alembic upgrade head`. The initial migration
also runs `CREATE EXTENSION IF NOT EXISTS vector`, so a fresh Postgres
instance doesn't need manual setup beyond having the `pgvector` image.

## Ingestion

[backend/app/ingestion/load_prescriptions.py](backend/app/ingestion/load_prescriptions.py)
loads a JSON file (array of records, or `{"records": [...]}`) into
`patients`/`prescriptions`/`notes`.

Source field names are not assumed to match the canonical schema
(`patient_id`, `drug_name`, `dosage`, `frequency`, `prescriber`, `date`,
`notes`). The script auto-detects common aliases (see `DEFAULT_ALIASES`);
for a dataset with unusual field names, pass `--mapping some_mapping.json`
with an explicit `{canonical_field: source_field}` override. Only
`patient_id` and `drug_name` are required — everything else is optional and
stored as NULL if missing or unparseable.

```
cd backend
python -m app.ingestion.load_prescriptions ../data/sample_prescriptions.json --truncate
```

`--truncate` clears `notes`/`prescriptions`/`patients` before loading — the
script does not otherwise deduplicate across runs, so rerunning without it
appends. Patients are get-or-created by `external_ref` within a single run.

`data/sample_prescriptions.json` is synthetic anonymized data generated for
development (see Milestone 1 in MILESTONES.md) — not real patient data.
Deliberately uses non-canonical field names (`patient`, `medication`,
`dose`, `freq`, `doctor`, `rx_date`, `clinical_notes`) to exercise the alias
mapping.

## Conventions

- **Read-only SQL enforcement** (Step 2): the SQL agent must validate any
  LLM-generated SQL is a read-only `SELECT` before execution — block
  `DROP`/`DELETE`/`UPDATE`/`INSERT`/`ALTER` outright. This check belongs in
  `retrieval/sql_agent.py`, not as an afterthought.
- **Anonymization**: never introduce real patient names/MRNs anywhere in
  `data/`, fixtures, or eval test sets — `external_ref` values are
  synthetic identifiers only (e.g. `PT-1000`).
- Backend package root is `app/`; run backend commands (`alembic`,
  `uvicorn`, `python -m app....`) from `backend/` so imports resolve.
- Config is centralized in `backend/app/config.py` (`Settings`, loaded from
  `.env` — copy `.env.example`). Don't read env vars directly elsewhere.
- LLM model selection: `Settings.llm_model_dev` vs `llm_model_prod` — agents
  built in Steps 2–4 should pick between these based on environment rather
  than hardcoding a model string.
- **LLM provider (temporary):** the project was originally built against
  the Anthropic SDK (`client.messages.create`, forced tool-use for
  `query_router.py`'s classifier), but with no funded Anthropic API key
  available, `sql_agent.py`/`rag_agent.py`/`query_router.py` currently call
  Groq's free-tier API instead — its `chat.completions.create` is
  OpenAI-compatible (`tools`/`tool_choice` with `{"type": "function", ...}`,
  responses via `response.choices[0].message`, tool-call arguments as a
  JSON *string* to `json.loads()`, not Anthropic's pre-parsed `.input`
  dict). `Settings.groq_api_key`/`GROQ_API_KEY` replaces
  `anthropic_api_key`; `llm_model_dev`/`llm_model_prod` hold Groq model IDs
  (`llama-3.1-8b-instant` / `llama-3.3-70b-versatile`). Revert to Anthropic
  by swapping `import groq` → `import anthropic`, `client.chat.completions
  .create` → `client.messages.create` (system prompt via `system=`, not a
  `messages[0]` entry), and the tool-call parsing in `query_router.py` back
  to reading `response.content`'s `tool_use` block's `.input`.
- Placeholder modules for Steps 2–7 exist with a docstring stating what
  they'll do and citing "Not yet implemented" — fill them in when that
  step is actually being built, per MILESTONES.md order. Don't jump ahead.

## Local dev

```
docker compose up -d db                 # start Postgres+pgvector
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env                 # adjust if needed
alembic upgrade head
python -m app.ingestion.load_prescriptions ../data/sample_prescriptions.json --truncate
uvicorn app.main:app --reload           # serves /health for now
```
