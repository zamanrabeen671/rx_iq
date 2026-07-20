"""Step 4: classify an incoming question as SQL, RAG, or Hybrid.

Not yet implemented. Will classify the query path (structured vs
unstructured vs both), and for Hybrid, run sql_agent first and feed its
result (e.g. matching patient IDs) into rag_agent as a filter.
"""
