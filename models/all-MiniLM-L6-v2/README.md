# all-MiniLM-L6-v2 (vendored)

These files are the ONNX export of
[sentence-transformers/all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2)
at revision `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`, used by the local encoder in
`src/thoughtpins/memory/embeddings.py`. That module checks every model file here against a pinned
SHA-256 before loading it.

The model is licensed under the Apache License 2.0 by its authors. A copy of the licence is in
[`LICENSE`](../../LICENSE) at the repository root.

One file was changed from upstream: `tokenizer_config.json` adds `"max_length": 256`, the
model's own `max_seq_length` from its `sentence_bert_config.json`, so that texts longer than
256 tokens are truncated the same way sentence-transformers truncates them.
