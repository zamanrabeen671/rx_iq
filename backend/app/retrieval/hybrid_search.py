"""Step 3: hybrid retrieval over notes — BM25 + dense (pgvector) + rerank.

Not yet implemented. Will run BM25 keyword search and pgvector cosine search
in parallel, combine results with reciprocal rank fusion, then rerank the
top-k fused candidates with a cross-encoder before returning them to
rag_agent.py.
"""
