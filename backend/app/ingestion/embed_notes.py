"""Step 3: chunk and embed `notes.content` into `notes.embedding` (pgvector).

Not yet implemented. Will read notes rows with embedding IS NULL, chunk long
free text, embed with the model configured in Settings.embedding_model, and
write the resulting vectors back via batched UPDATEs.
"""
