// Step 6: expandable citations — SQL query text or note excerpts with
// (patient_ref, date_prescribed). Not yet implemented.
export default function SourceCitations({ sources }) {
  return <div>{sources?.length ?? 0} source(s)</div>;
}
