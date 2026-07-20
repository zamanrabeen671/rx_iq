"""Step 2: natural-language -> SQL agent over patients/prescriptions.

Not yet implemented. Will call the LLM to generate a read-only SELECT
against the schema documented in CLAUDE.md, validate it with
`is_read_only_sql` (to be added here) before execution, and return both the
executed SQL and the result rows so the API layer can show its work.
"""
