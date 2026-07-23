// Step 6: expandable citations — SQL query text for the SQL/Hybrid paths,
// note excerpts with (patient_ref, date_prescribed) for RAG/Hybrid.
export default function SourceCitations({ sql, sources = [] }) {
  const hasSql = Boolean(sql);
  const hasSources = sources.length > 0;
  if (!hasSql && !hasSources) return null;

  const summaryParts = [];
  if (hasSql) summaryParts.push("SQL query");
  if (hasSources) {
    summaryParts.push(`${sources.length} note excerpt${sources.length === 1 ? "" : "s"}`);
  }

  return (
    <details className="source-citations">
      <summary>Show sources ({summaryParts.join(" + ")})</summary>

      {hasSql && (
        <div className="source-sql">
          <pre>{sql.sql}</pre>
          <p className="source-sql-meta">{sql.row_count} row(s)</p>
        </div>
      )}

      {hasSources && (
        <ul className="source-notes">
          {sources.map((source) => (
            <li key={source.note_id}>
              <div className="source-notes-meta">
                {source.patient_ref} · {source.date_prescribed ?? "unknown date"} ·{" "}
                {source.drug_name}
              </div>
              <div className="source-notes-content">{source.content}</div>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}
