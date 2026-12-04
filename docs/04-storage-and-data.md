# 04 — Storage and data

Everything LocalShelf knows lives under one directory you choose. This chapter
documents that layout precisely enough to inspect, back up, migrate or repair it
by hand.

## The storage root

```
<STORAGE_ROOT>\                         default C:\LocalShelf
├── config.json                         active root marker + all settings
├── workspace.db                        SQLite: files, chunks+vectors, sessions, messages
├── workspace.db-wal                    SQLite write-ahead log (while open)
├── workspace.db-shm                    SQLite shared-memory index (while open)
├── tables.duckdb                       DuckDB: one table per CSV / Excel sheet
├── tables.duckdb.wal                   DuckDB WAL (while open)
├── models\                             your .gguf files (nothing is downloaded here)
│   └── Qwen2.5-3B-Instruct-Q4_K_M.gguf
└── embedding_cache\                    ONNX weights, seeded from the installer
    └── bge-small-en-v1.5\
        ├── config.json
        ├── tokenizer.json
        ├── tokenizer_config.json
        ├── special_tokens_map.json
        ├── model_optimized.onnx        66,465,124 bytes
        └── bundled.json                provenance of the seed
├── captures\                           scanned originals + the Markdown filed from them
│   ├── 532c66aa…ff.png                 original, named by the SHA-1 of its bytes
│   └── 532c66aa…ff.md                  what was indexed
└── ocr_cache\                          OCR weights, seeded from the installer
    └── rapidocr\
        ├── PP-OCRv6_det_small.onnx     9,929,594 bytes
        ├── PP-OCRv6_rec_small.onnx     21,234,383 bytes
        ├── ch_ppocr_mobile_v2.0_cls_mobile.onnx   585,532 bytes
        └── bundled.json                provenance of the seed
```

`models\`, `embedding_cache\` and `captures\` are created on every startup if
missing. The
embedding cache is **empty until the first embedding call** — seeding happens
lazily on the first ingest or search, so a freshly installed app shows an empty
folder until you index something.

### The one file outside the root

```
%LOCALAPPDATA%\LocalShelf\bootstrap.json
{
  "storage_root": "D:\\LocalShelf"
}
```

This ~200-byte pointer exists because the app cannot know which root is active
until it has read the answer from somewhere. The location can be overridden for
tests with the `LOCALSHELF_BOOTSTRAP_DIR` environment variable (that is how the
smoke test keeps its throwaway root isolated).

Resolution order at startup:

1. the pointer file, if it exists and the target is writable;
2. `C:\LocalShelf`;
3. `%LOCALAPPDATA%\LocalShelf\data`.

The first writable candidate wins. Writability is tested by creating and
deleting a temporary file, not by checking permissions. If a fallback was used
instead of the pointer or default, `/system/health` reports
`root_fallback: true`.

WebView2 keeps its own browser profile elsewhere under `%LOCALAPPDATA%`; that
is the only other OS-level write, and it is managed by Windows, not by
LocalShelf.

## `config.json`

Written with 2-space indentation on every change. Unknown keys you add by hand
survive restarts (the file is merged over the defaults), but only keys present
in the default set can be changed through `POST /settings`.

| Key | Default | Type | Effect |
| --- | --- | --- | --- |
| `storage_root` | `C:\LocalShelf` | string | Informational; overwritten with the resolved root on every save. Ignored by `POST /settings` |
| `model_path` | `""` | string | Absolute path of the loaded GGUF; set by `/models/load`. Empty = no model chosen |
| `engine` | `"auto"` | string | Reserved (`auto`/`llama_cpp`/`ollama`/`mock`). The effective engine is decided at runtime, not by this value |
| `ollama_url` | `http://127.0.0.1:11434` | string | Base URL probed on `/api/tags` and used for `/api/chat` |
| `n_ctx` | `4096` | int | llama.cpp context window; clamped to 512–32768 by `POST /settings` |
| `n_threads` | `4` | int | CPU threads passed to llama.cpp at load |
| `temperature` | `0.2` | float | Sampling temperature for document chat (SQL generation forces 0) |
| `top_k` | `4` | int | Retrieved chunks per document question |
| `max_tokens` | `768` | int | Generation cap for document answers |
| `chunk_size` | `1200` | int | Target characters per chunk (min 200) |
| `chunk_overlap` | `200` | int | Overlap characters (max half the chunk size) |
| `ocr_enabled` | `true` | bool | Master switch for Scan & Import; off makes `/ocr/extract` return 400 |
| `ocr_language` | `"en"` | string | `en`, `latin` or `ch`; anything else falls back to the model default |
| `ocr_max_dimension` | `1600` | int | Long edge in pixels fed to the detector (clamped to 400–4000) |
| `ocr_min_confidence` | `0.45` | float | Recognition score below which a line is dropped from the draft |
| `ocr_structure_with_llm` | `true` | bool | Allow one local completion to add a `## Line items` table |
| `system_prompt` | see below | string | System message for document chat |
| `theme` | `"dark"` | string | Persisted preference; the live theme is also kept in `localStorage` |
| `linked_models` | *absent* | list[string] | Absolute paths of models imported with **Link**; created on first link |
| `ollama_model` | *absent* | string | Overrides the default Ollama model name; **not** writable through `/settings` (not in the defaults), edit `config.json` |

Default system prompt:

> You are LocalShelf, a fully offline assistant. Answer only from the provided
> context. If the context does not contain the answer, say so plainly instead of
> guessing. Cite sources as [1], [2] matching the numbered context blocks.

## SQLite: `workspace.db`

Created with `PRAGMA journal_mode=WAL`, so expect the `-wal` and `-shm` sidecars
while the app runs. Four tables, no ORM, no migrations — `CREATE TABLE IF NOT
EXISTS` on every startup.

### `files`

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | TEXT PK | 32-hex stable id. Re-ingesting the same path keeps it |
| `path` | TEXT | Absolute path as given to `/ingest` |
| `name` | TEXT | File name for display and citations |
| `kind` | TEXT | `document` or `table` |
| `size` | INTEGER | Bytes at ingest time |
| `status` | TEXT | `indexed` (the only value written today; `pending` exists in the default) |
| `chunks` | INTEGER | Chunk count for documents, **row count** for tables |
| `error` | TEXT | Always `NULL` after a successful ingest |
| `meta_json` | TEXT | Tables: JSON list of `{table, sheet, rows, columns[{name,type}]}`. OCR documents: `{"source":"ocr","image":…,"capture_id":…,"confidence":…}`. Other documents: `NULL` |
| `added_at` | TEXT | ISO-8601 UTC, second precision |

### `chunks`

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | TEXT PK | Random hex per chunk |
| `file_id` | TEXT | FK by convention to `files.id` (no enforced constraint) |
| `page` | INTEGER | 1-based PDF page, `NULL` for Markdown/TXT |
| `ord` | INTEGER | Position within the file |
| `text` | TEXT | Normalised chunk text |
| `embedding` | BLOB | `float32[384]`, little-endian, 1536 bytes |

Index: `idx_chunks_file (file_id)`.

### `sessions`

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | TEXT PK | Random hex |
| `title` | TEXT | First 60 characters of the first user message |
| `created_at` | TEXT | ISO-8601 UTC |
| `updated_at` | TEXT | Bumped on every persisted message |

### `messages`

| Column | Type | Meaning |
| --- | --- | --- |
| `id` | TEXT PK | Random hex |
| `session_id` | TEXT | Parent session |
| `role` | TEXT | `user` or `assistant` |
| `content` | TEXT | Markdown answer, or the raw question |
| `meta_json` | TEXT | Assistant only: `{route, session_id, sources?, sql?}` |
| `created_at` | TEXT | ISO-8601 UTC; ordering also uses `rowid` for ties |

Index: `idx_messages_session (session_id)`.

There are no foreign keys and no cascade deletes: deleting a file removes its
chunks in the same transaction; deleting a session removes its messages.

### Reading it yourself

```sql
-- SQLite (DB Browser for SQLite, sqlite3.exe, Python)
SELECT name, kind, chunks, added_at FROM files ORDER BY added_at DESC;
SELECT COUNT(*) FROM chunks;
SELECT title, updated_at FROM sessions ORDER BY updated_at DESC;
```

Vectors are BLOBs, so a plain SQL viewer shows length 1536. To sanity-check one
in Python:

```python
import sqlite3, numpy as np
con = sqlite3.connect(r"C:\LocalShelf\workspace.db")
blob = con.execute("SELECT embedding FROM chunks LIMIT 1").fetchone()[0]
vec = np.frombuffer(blob, dtype=np.float32)
print(vec.shape, float(np.linalg.norm(vec)))   # (384,) ~1.0
```

## DuckDB: `tables.duckdb`

One physical table per indexed flat file or sheet.

| Input | Table name |
| --- | --- |
| `readings.csv` | `readings` |
| `readings.tsv` | `readings` |
| `Q3 Sales.xlsx`, sheet `North America` | `q3_sales_north_america` |
| `inventory.xlsx`, sheets `hardware`, `roster` | `inventory_hardware`, `inventory_roster` |

Naming rules (`_slug()`):

1. replace every run of characters outside `[0-9a-zA-Z_]` with `_`,
2. strip leading/trailing `_`,
3. lowercase,
4. if it starts with a digit, prefix `t_`,
5. truncate to 56 characters.

Column names get the same treatment, so `Unit Cost ($)` becomes
`unit_cost`. Duplicate column names after slugging are passed through as pandas
produced them (DuckDB will suffix duplicates itself).

Every connection runs:

```sql
SET enable_external_access=false
```

so a query cannot `read_csv`, `attach`, or open a network connection. Note this
also means DuckDB extensions cannot be installed or loaded at query time.

### Removing tables

Deleting an indexed spreadsheet through the UI drops its tables (from the
`meta_json` list) and its `files` row. Manually dropping a table in DuckDB
leaves an orphan row in `workspace.db` showing a file with tables that no longer
exist — remove the file through **Knowledge Base** instead.

## The embedding cache

`embedding_cache\bge-small-en-v1.5\` holds a byte-for-byte copy of the weights
that ship inside the engine bundle. `bundled.json` records provenance:

```json
{
  "repo": "qdrant/bge-small-en-v1.5-onnx-q",
  "revision": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
  "upstream": "BAAI/bge-small-en-v1.5",
  "license": "mit",
  "dim": 384,
  "seeded_at": "2026-11-24T08:04:11+00:00"
}
```

Seeding is atomic: files are copied into `.<name>.seeding`, the manifest is
written, then the staging directory is `replace()`d over the target. A crash
mid-copy leaves the staging folder, not a half-valid model; the next attempt
deletes it and starts again.

A copy is considered usable only if every required file exists and
`model_optimized.onnx` is at least 10 MB. Otherwise the app re-seeds from the
bundle. If the bundle itself is missing (a corrupted install), ingestion fails
with a message naming both paths.

Full detail: [06 — Embeddings and retrieval](06-embeddings-and-retrieval.md).

## The OCR cache and `captures\`

`ocr_cache\rapidocr\` holds the three PP-OCRv6/cls ONNX files that ship inside
the engine bundle, seeded lazily on the first capture. `bundled.json` records the
same provenance shape as the embedder (engine version, upstream revision,
Apache-2.0, per-file SHA256 — see `backend/assets/ocr/MANIFEST.md`). A copy is
usable only when all three files exist and each is at least 500 KB, so a
truncated copy is re-seeded rather than trusted.

`captures\` keeps both halves of every scan:

- `<sha1>.<png|jpg|…>` — the original bytes, exactly as uploaded. The name is the
  SHA-1 of the content, so re-scanning the same image reuses one file.
- `<sha1>.md` — the reviewed Markdown that was actually indexed. Deleting the
  document in *Knowledge Base* removes the row and its chunks but leaves both
  files here, so a mis-click is recoverable.

Nothing prunes this folder. A receipt photo is a few hundred KB, so a thousand
scans is a few hundred MB — check *Settings → Workspace files* if you care, and
delete pairs by hand when they are no longer wanted.

## Switching storage roots

**Settings → Storage root → Switch root** calls `POST /settings/root`. With
*copy existing data* ticked:

1. the target is created if needed and writability-tested;
2. these entries are copied (`shutil.copytree(dirs_exist_ok=True)` /
   `copy2`): `config.json`, `workspace.db`, `tables.duckdb`, `models\`,
   `embedding_cache\`, `captures\`, `ocr_cache\`;
3. `models\`, `embedding_cache\` and `captures\` are ensured in the target;
4. the bootstrap pointer is rewritten;
5. config is re-merged and saved, the SQLite schema is re-created;
6. the engine drops the loaded embedder, the OCR sessions and the cached vector
   matrix, so the next embedding or capture re-seeds at the new location.

What is **not** copied:

- SQLite's `-wal` / `-shm` sidecars. Switch roots while the app is idle (no
  ingest or chat in flight) if you care about the last few writes. Quitting the
  app first is the safe route; a subsequent launch uses the new pointer.
- The original source documents. They stay where they are; `files.path` in the
  database continues to point at them by absolute path.
- The old root's leftovers. Nothing is deleted from the source.

With *copy existing data* unticked the app simply points at the target and
creates empty databases there. That is the way to start a second, separate shelf
on the same machine.

## Backup, restore and reset

### Back up

Close the app (so WAL files are checkpointed and released), then copy the whole
storage root:

```bash
robocopy "C:\LocalShelf" "E:\backups\localshelf-2026-11-25" /E /R:1 /W:1
```

That single copy contains your corpus index, vectors, tables, chat history,
models and embedder. It does not contain your original PDFs or spreadsheets —
back those up as you normally would.

### Restore

Copy the folder back to any drive, then either:

- open **Settings** and switch the root to the restored path, or
- write `%LOCALAPPDATA%\LocalShelf\bootstrap.json` by hand:

```json
{ "storage_root": "E:\\backups\\localshelf-2026-11-25" }
```

Both work. The app re-creates missing subfolders and re-seeds the embedder if the
cache is absent.

### Reset

There is no reset button, and nothing is deleted behind your back. To start
over, close the app and delete `workspace.db`, `tables.duckdb` (and their `-wal`
files) from the root; both are re-created empty on the next launch. Keeping
`models\` and `embedding_cache\` saves you a re-seed.

Deleting the whole root and the bootstrap pointer is equivalent to a fresh
install (minus the installed binaries).

## Disk footprint

| Item | Typical size |
| --- | --- |
| Embedder cache (seeded) | 63 MiB |
| OCR cache (seeded) | 32 MiB (3 ONNX files) |
| `captures\` | the photos you scan, plus their `.md` twins |
| `workspace.db` | ~2 KB per chunk + text; 1,000 chunks ≈ 3–5 MB |
| `tables.duckdb` | roughly the size of the source CSVs, plus overhead |
| `config.json` | < 2 KB |
| A 3B Q4_K_M GGUF | ~1.9–2.1 GB |
| A 7B Q4_K_M GGUF | ~4.1–4.4 GB |

The vector payload is exactly 1,536 bytes per chunk (384 float32), independent of
document length; the chunk text is stored twice (once in `chunks.text`, once
inside the SQLite page) but is small relative to the vectors for short chunks.

## Portability notes

- The root can live on any local or removable drive; it needs write access, not
  admin rights.
- Paths in `files.path` and `linked_models` are absolute, so moving the *source
  documents* breaks re-sync and shows stale rows until you re-add them from the
  new location.
- The database files are not encrypted. If the shelf is sensitive, use BitLocker
  or a VeraCrypt volume and point the storage root at it.
- Nothing in the root is machine-locked: copying it to another Windows machine
  with the same app version works, and the embedder is re-seeded if needed.
