# Bundled embedding weights

These files are shipped inside the installer so that the very first index works
with no network connection. On first use the engine copies them into
`<STORAGE_ROOT>\embedding_cache\bge-small-en-v1.5\` and loads them from there.

| Field | Value |
| --- | --- |
| Source repo | [`qdrant/bge-small-en-v1.5-onnx-q`](https://huggingface.co/qdrant/bge-small-en-v1.5-onnx-q) |
| Revision | `aa8f8b060edb00e03bfdd08813a2949946c8ba55` |
| Upstream model | `BAAI/bge-small-en-v1.5` (MIT) |
| Files | `config.json`, `tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`, `model_optimized.onnx` |
| Size | ~66 MiB, 384 dimensions, 512-token truncation |

Refresh them with:

```bash
backend/.venv/Scripts/python backend/fetch_embedder.py
```

`backend/build_sidecar.ps1` refuses to build when these files are missing, so a
release can never ship without them.
