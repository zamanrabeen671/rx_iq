// Step 6: badge showing which path (SQL / RAG / Hybrid) answered a query.
const LABELS = { sql: "SQL", rag: "RAG", hybrid: "Hybrid" };

export default function QueryPathBadge({ path }) {
  return <span className={`path-badge path-badge--${path}`}>{LABELS[path] ?? path}</span>;
}
