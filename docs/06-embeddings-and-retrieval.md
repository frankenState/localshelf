# 06 — Embeddings and retrieval

This chapter explains how documents become searchable, why the first index works
with no network, and what the retrieval scores mean.

## The model

| Property | Value |
| --- | --- |
| Upstream model | [`BAAI/bge-small-en-v1.5`](https://huggingface.co/BAAI/bge-small-en-v1.5) (MIT) |
| Shipped artefact | [`qdrant/bge-small-en-v1.5-onnx-q`](https://huggingface.co/qdrant/bge-small-en-v1.5-onnx-q) |
| Pinned revision | `aa8f8b060edb00e03bfdd08813a2949946c8ba55` |
| Format | ONNX quantised, run by ONNX Runtime |
| Dimensions | 384 |
| Max input | 512 tokens (truncation) |
| Size on disk | 66,465,124 bytes for `model_optimized.onnx` |
| Runtime RAM | ~150–250 MB |
| Files | `config.json`, `tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`, `model_optimized.onnx` |

Why this model:

- **CPU-friendly.** ONNX Runtime, int8-quantised, a few hundred MB of RAM, no
  PyTorch (which would add ~2 GB of wheel and a slow import).
- **Small vectors.** 384 float32 = 1,536 bytes per chunk, so 10,000 chunks is
  ~15 MB of vectors — a NumPy matmul over that is milliseconds.
- **Good enough.** bge-small-en-v1.5 is a strong retrieval model for its size
  and is well behaved on short English passages, which is exactly what chunks
  are.

It is **English**. Retrieval quality drops for other languages even though the
app will happily index them.

## Where the weights come from

They are **vendored in this repository** at `backend/assets/embedder/` (65 MB)
and copied into the PyInstaller bundle at build time. Nothing is fetched at
runtime.

```
backend/assets/embedder/            (source checkout)
        │  PyInstaller --add-data
        ▼
_internal/assets/embedder/          (inside the frozen engine)
        │  first embedding call: ensure_embedding_model()
        ▼
<STORAGE_ROOT>\embedding_cache\bge-small-en-v1.5\
        │  TextEmbedding(specific_model_path=…, local_files_only=True)
        ▼
    384-dim vectors
```

`bundled_embedder_dir()` resolves the source directory:

- frozen build: `Path(sys._MEIPASS) / "assets" / "embedder"`,
- source checkout: `backend/assets/embedder`,
- override: `LOCALSHELF_EMBEDDER_DIR` (handy for tests).

## Seeding on first use

Seeding is **lazy**, not part of startup. The app boots in well under three
seconds because it does not copy 63 MB before showing a window. The first
ingest (or the first search on an existing index) does this:

```
ensure_embedding_model()
  │
  ├─ target = <root>/embedding_cache/bge-small-en-v1.5
  ├─ embedder_complete(target)?  ── yes ──▶ return target
  │
  ├─ source = bundled_embedder_dir()
  ├─ embedder_complete(source)?  ── no ───▶ return None  (ingest fails with a clear error)
  │
  ├─ staging = <root>/embedding_cache/.bge-small-en-v1.5.seeding
  ├─ copy the five files, write bundled.json (repo, revision, seeded_at)
  ├─ rmtree(target); staging.replace(target)      # atomic-ish swap
  └─ return target
```

A directory counts as complete when all five files exist and
`model_optimized.onnx` is at least 10 MB. That rejects a truncated copy, an
empty folder, or a leftover staging directory.

Measured cost of the first seed on this machine: **~2.4–2.7 s** for one ingest
(63 MiB copy plus ONNX session creation). Every later embedding call reuses the
loaded model and takes milliseconds per chunk.

`RagEngine.reset()` forgets the loaded model, the error state and the cached
vector matrix. It is called when the storage root changes, so the new root gets
its own seeded copy.

## The offline guard rails

`configure_paths()` runs before `fastembed` is imported and sets:

| Variable | Value | Purpose |
| --- | --- | --- |
| `FASTEMBED_CACHE_PATH` | `<root>\embedding_cache` | keep FastEmbed out of `%USERPROFILE%\.cache` |
| `HF_HOME` | `<root>\embedding_cache\hf` | keep the Hub cache inside the root too |
| `HF_HUB_OFFLINE` | `1` | Hub calls fail fast instead of trying the network |
| `TRANSFORMERS_OFFLINE` | `1` | same for transformers-based loaders |
| `HF_HUB_DISABLE_TELEMETRY` | `1` | no usage ping |
| `HF_HUB_DISABLE_SYMLINKS_WARNING` | `1` | quieter logs on Windows |
| `ORT_DISABLE_ALL_OPTIMIZATIONS` | `0` (default) | leave ONNX Runtime graph optimisation on |

Then the model is constructed with both belts:

```python
TextEmbedding(
    model_name="BAAI/bge-small-en-v1.5",
    cache_dir=str(config.cache_dir),
    specific_model_path=str(model_dir),   # load THIS directory
    local_files_only=True,                # never resolve from the Hub
)
```

With `specific_model_path` the Hub is not consulted at all; the offline flags
exist so that a bug or a library change fails loudly instead of silently
downloading. If seeding or loading fails, ingest raises `EmbeddingUnavailable`
with a message naming both the bundle path and the cache path, and the file is
reported as failed rather than half-indexed.

## Chunking

Text is normalised (all whitespace runs collapsed to single spaces) and cut with
a sliding window:

```
size    = max(200, config.chunk_size)          # default 1200 chars
overlap = min(config.chunk_overlap, size // 2) # default 200 chars
step    = size - overlap                       # 1000 chars
```

A 2,500-character note with the defaults becomes:

```
chunk 0: chars    0 – 1200
chunk 1: chars 1000 – 2200
chunk 2: chars 2000 – 2500
```

Properties:

- Chunks never split mid-whitespace (the text is already normalised, so a chunk
  boundary can land mid-word only when the window falls inside one).
- A file shorter than `size` becomes exactly one chunk.
- PDFs are chunked **per page**, so a chunk never spans a page break and every
  chunk has a definite page number. This is what makes `p.7` citations exact.
- Empty chunks (whitespace only) are dropped; a file that produces none fails
  with `No extractable text found in this file.`
- Chunk size and overlap are snapshotted at ingest time. Changing them later
  affects only newly indexed files; existing chunks keep their old boundaries
  until you press **Re-sync**.
- With `chunk_size = 1200` chars ≈ 300 tokens, chunks stay comfortably under the
  embedder's 512-token limit. If you raise the size to 4000, long chunks will be
  truncated *for embedding only* (the stored text and the prompt still contain
  the full chunk), which quietly hurts retrieval precision.

## Storage format

Per chunk, one row:

```
chunks(text, embedding)   embedding = float32[384].tobytes() → 1536 bytes
```

Why blobs in SQLite instead of a vector database:

- no extra service to install, start or firewall,
- no loadable SQLite extension (`sqlite-vss`, `sqlite-vec`) to ship, which is a
  real packaging hazard with PyInstaller,
- the whole matrix fits in RAM for realistic personal corpora (10k chunks =
  15 MB),
- the data is inspectable and backup-friendly with a single file copy.

The trade-off is honesty about scale: this is a linear scan. It performs well up
to tens of thousands of chunks and stops being the right design around a million.

## Search

```python
matrix  = np.vstack([frombuffer(row.embedding, float32) for row in chunks])
q       = embed([question])[0]
norm    = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(q) or 1.0)
scores  = (matrix @ q) / np.maximum(norm, 1e-9)
top     = np.argsort(-scores)[:top_k]
```

- Metric: cosine similarity, computed as a batched matmul.
- `top_k` comes from settings (default 4, range 1–10).
- Scores shown in the inspector are rounded to three decimals; 0.6–0.8 is a
  strong match for this model, below ~0.35 is usually noise.
- The full matrix is cached in `RagEngine._matrix` and rebuilt lazily after any
  ingest, delete, root switch or `reset()`.
- There is **no** keyword/BM25 hybrid, no reranker and no query expansion. If a
  question needs an exact identifier (a SKU, a clause number) that the embedder
  does not capture semantically, phrase the question around it or use the Data
  Explorer for structured lookups.

## Prompt assembly

```
system: <config.system_prompt>

        Context:
        [1] (site-brief.pdf p.1)
        The north ridge station is powered by a 3 kW solar array…

        [2] (field-notes.md)
        The sampling station on the north ridge logged 42 millimetres…

user:   How much rain fell at the north ridge?
```

With no chunks, the context string is `(no matching context found)` so the model
has something explicit to react to instead of an empty gap. Sources are also
sent to the UI as structured data (`index`, `file`, `page`, `score`, `preview`)
before generation starts, so the citation panel is populated even if you stop
reading halfway.

## Refreshing or replacing the embedder

Rarely needed, but reproducible:

```bash
backend/.venv/Scripts/python backend/fetch_embedder.py
```

This downloads the pinned revision from the Hub into `backend/assets/embedder`,
deletes the `.cache` bookkeeping folder, and asserts that every required file
exists. Use it if the vendored files are lost, or when you deliberately move the
pin (edit `EMBEDDER_SOURCE` in `rag_engine.py` as well, and update
`MANIFEST.md`).

If you change the model's dimensions, existing vectors become incompatible —
re-index everything (delete `workspace.db` or remove files and re-add them). The
app does not detect dimension changes for you.

## Proving it is offline

The bundled test does it end to end. `backend/smoke_test.py` starts with an
**empty** `embedding_cache`, installs a `sitecustomize.py` on `PYTHONPATH` that
refuses every non-loopback `socket.connect()`/`connect_ex()` and logs the
attempt, then ingests four fixtures and chats about them.

It asserts four things:

| Check | Assertion |
| --- | --- |
| `embedder/empty-cache` | the cache directory is empty before the first ingest |
| `ingest` | four files indexed successfully anyway |
| `embedder/seeded` | `bge-small-en-v1.5\model_optimized.onnx` now exists at ≥ 10 MB |
| `network/armed` + `network/offline` | the hook loaded in the engine process, and zero outbound attempts were logged |

A positive control (`network/control`) runs the same hook in a separate process
against `1.1.1.1:443` and requires it to be refused, so "no log lines" cannot be
explained by a hook that never installed.

Manual equivalent, for the suspicious:

1. Install, then delete `<root>\embedding_cache` entirely.
2. Disable the network adapter (or unplug it).
3. Index a PDF.
4. Watch the folder repopulate from the bundle and the file report `indexed`.

If step 3 succeeds, the weights came from the installer — there is no other code
path that could have produced them.
