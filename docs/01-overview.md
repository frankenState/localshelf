# 01 — Overview

## What LocalShelf is

LocalShelf is a Windows desktop application for working with the documents and
spreadsheets already on your machine, without sending them anywhere.

It does two jobs, in one window:

1. **Document question answering.** You index PDFs, Markdown and plain-text
   files. The app splits them into overlapping chunks, embeds each chunk with a
   small ONNX model, and stores the vectors in a local SQLite database. A
   question retrieves the most similar chunks and the local language model
   answers from them, citing file and page.
2. **Spreadsheet question answering (Text-to-SQL).** You index CSV and Excel
   files. Each file (or each sheet) becomes a DuckDB table. A question is turned
   into a single read-only `SELECT`, validated, executed locally, and the rows
   are summarised. The SQL is always displayed so you can check it.

Both pipelines share one workspace: one storage root, one SQLite file, one
DuckDB file, one chat history, one model setting.

```
your files ──▶ parsers ──▶ chunks / tables ──▶ local indexes
                                                  │
your question ──▶ router ──▶ retrieval or SQL ──▶ local model ──▶ answer
                                                      │
                                            citations + executed SQL
```

## Why it exists

Most "chat with your documents" tools assume a cloud account, an API key, an
internet connection, and trust in somebody else's retention policy. LocalShelf
is the opposite bet:

- The corpus is confidential (contracts, field notes, medical or financial
  records) and should never leave the machine.
- The machine is ordinary: an 8th-generation i5, 16 GB of RAM, no GPU.
- The app must keep working in a basement, on a train, or behind an air gap.

That led to a small, boring, inspectable stack: Python + FastAPI, SQLite,
DuckDB, ONNX Runtime, llama.cpp, and a vanilla ES-module front end inside a
Tauri shell. No PyTorch, no LangChain, no vector database server, no bundler.

## Design principles

These are properties of the code, not aspirations. Each one is checkable.

### 1. Offline is the default, not a mode

- The embedding model (`bge-small-en-v1.5`, ~66 MB ONNX) is **vendored into the
  repository and into the installer**. First indexing on a machine that has
  never seen the internet works, because nothing is fetched.
- `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1` are set in
  `configure_paths()` *before* `fastembed` is imported, and the model is loaded
  with `specific_model_path=…, local_files_only=True`.
- `backend/build_sidecar.ps1` refuses to build an engine when the weights are
  missing, so a release cannot ship without them.

See [06 — Embeddings and retrieval](06-embeddings-and-retrieval.md).

### 2. Zero hidden `C:` cache

FastEmbed and Hugging Face normally write to `%USERPROFILE%\.cache`. LocalShelf
does not: `FASTEMBED_CACHE_PATH` and `HF_HOME` are pointed inside the storage
root, so moving the root to `D:` moves *all* app data. The only file outside
the root is a ~200-byte pointer at
`%LOCALAPPDATA%\LocalShelf\bootstrap.json`, which exists because the app cannot
know where the root is until it has read it.

`%LOCALAPPDATA%` also holds WebView2's own browser profile, which the app does
not control. That is the only other OS-level directory involved.

### 3. No accounts, no keys, no server

There is no login, no licence server, no cloud sync and no API key. The engine
binds `127.0.0.1` only and accepts requests from the Tauri origin, `localhost`
and `127.0.0.1` ports 1420 (development). If you are on the machine, you are the
user.

### 4. One process you can kill

The Tauri shell owns the engine: it starts it, reads its port from a single JSON
line on stdout, and closes its stdin on exit. If the UI dies, the engine dies.
There is no service, no scheduled task and no tray daemon.

### 5. Models are files you own

LocalShelf never downloads a GGUF. You download it in a browser (or with the
Hugging Face CLI, or through Ollama), put it wherever you like, and either
**link** it in place or **copy** it into `<STORAGE_ROOT>\models`. Swapping models
is a dropdown-free, one-button operation; unloading frees the RAM.

### 6. Boring, inspectable storage

Chat history is a SQLite file. Tables are a DuckDB file. Configuration is JSON.
Vectors are float32 blobs in a column you can read with any SQLite browser.
There is no opaque binary index format and no migration tool.

## Who it is for

- A consultant with a folder of client PDFs who wants answers with page
  citations and no upload.
- An analyst who receives Excel workbooks and wants to ask questions in English
  while seeing the SQL that produced the numbers.
- Anyone on an air-gapped or privacy-sensitive machine who still wants a
  competent document assistant.

## What you can do, at a glance

| Capability | Works offline | Needs a model | Where |
| --- | --- | --- | --- |
| Index PDF / Markdown / TXT | yes (bundled embedder) | no | Knowledge Base |
| Index CSV / XLSX / TSV | yes | no | Knowledge Base |
| OCR a photo of printed text into Markdown, then index it | yes (bundled OCR) | no | Scan & Import |
| Inspect tables, run read-only SQL | yes | no | Data Explorer |
| Document Q&A with citations | yes | **yes** | Chat Studio |
| Text-to-SQL Q&A with result summary | yes | **yes** | Chat Studio |
| Browse, export, delete chat history | yes | no | Chat History |
| Scan / import / load / unload models | yes | no | Models & Hardware |
| Move storage root, tune chunking, edit prompt | yes | no | Settings |
| Measure CPU/RAM while a model runs | yes | no | Models & Hardware |

## Explicit non-goals

- **Not a cloud product.** There is no hosted version and no plan for one.
- **Not a multi-user system.** One person, one machine, one storage root.
- **Not a model distributor.** No chat model is bundled or mirrored. The
  installer ships the embedder and the small OCR models only, because indexing
  and scanning cannot work without them.
- **Not a general SQL console.** Queries are single-statement, read-only, and
  cannot touch the filesystem or the network.
- **Not cross-platform yet.** The Tauri configuration lists Apple/Linux bundle
  targets, but only the Windows NSIS installer is wired up and tested.
- **Not a PDF OCR tool.** Text is extracted with PyMuPDF; a scanned image PDF
  with no text layer produces "No extractable text found". Printed text that you
  can *see* as an image (a photo, a screenshot, an exported page) is read by
  *Scan & Import*, which writes a Markdown document — but it does not rewrite
  PDFs in place.
- **Not a fine-tuning or training tool.** It runs inference over GGUF files.

## Hardware target

The design budget is an 8th-generation i5 (4 cores / 8 threads), 16 GB RAM, no
GPU:

| Component | Typical cost |
| --- | --- |
| Tauri shell + WebView2 | 150–250 MB |
| Python engine, idle (FastAPI + SQLite + NumPy + pandas + DuckDB) | 120–200 MB |
| ONNX embedder loaded | +150–250 MB |
| OCR sessions loaded (PP-OCRv6 small, ~1 s per image) | +250–350 MB |
| 3B Q4_K_M GGUF, 4k context, 4 threads | +2.0–2.4 GB |
| **Total while chatting** | **~2.6–3.2 GB** |

A 7–8B Q4_K_M model roughly doubles the model share (~4.7 GB) and is the upper
limit this target tolerates. The UI's gauges report the engine process's real
RSS from `psutil`.

> These figures are the design target. On this development machine no `.gguf`
> was available, so real RAM and tokens/second have **not** been measured — see
> [10 — Testing and verification](10-testing-and-verification.md).

## Status of version 1.0.0

| Area | State |
| --- | --- |
| Ingestion (PDF, MD, TXT, CSV, XLSX, TSV) | implemented, covered by the smoke test |
| Retrieval + citations | implemented, covered (mock LLM) |
| Text-to-SQL + guard + execution | implemented, covered |
| Sessions, export, deletion | implemented, covered |
| Storage-root migration | implemented, covered |
| Image OCR → Markdown → index (Scan & Import) | implemented, covered (no model needed) |
| Offline first index (empty `embedding_cache`, sockets blocked) | verified, 23/23 checks |
| Bundled embedder inside the frozen engine | verified |
| Real GGUF inference, RAM, tokens/sec | **not measured here** |
| Installed (NSIS) layout | built, **not installed** on this machine |
| Release build | **not produced** — only a debug installer exists |

The honest gap list lives in [chapter 10](10-testing-and-verification.md).
