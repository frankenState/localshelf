# LocalShelf — documentation

LocalShelf is an offline desktop app that indexes PDFs, Markdown notes and
spreadsheets from your own disk and answers questions about them with a local
GGUF model. There are no accounts, no telemetry and no network calls: the
embedding weights ship inside the installer, and the language model is a file
you put on your own drive.

This folder is the full manual. It describes version **1.0.0** of the code in
this repository — not a roadmap.

---

## Start here

| If you want to… | Read |
| --- | --- |
| Understand what the app is and what it refuses to do | [01 — Overview](01-overview.md) |
| Use the app: chat, indexing, spreadsheets, history, settings | [02 — Features](02-features.md) |
| **Get a model and load it** | [05 — Models](05-models.md) |
| Know how the pieces fit together | [03 — Architecture](03-architecture.md) |
| Find your data, back it up, move it to another drive | [04 — Storage and data](04-storage-and-data.md) |
| Call the HTTP API or parse the SSE stream | [07 — API reference](07-api-reference.md) |
| Build the engine and the installer yourself | [09 — Build and run](09-build-and-run.md) |
| Verify that indexing is really offline | [06](06-embeddings-and-retrieval.md), [10](10-testing-and-verification.md) |
| Fix something that is broken | [11 — Troubleshooting](11-troubleshooting.md) |

---

## The 60-second tour

```
┌─────────────────────────────┐         ┌──────────────────────────────┐
│ Tauri shell (WebView2)      │  HTTP   │ Python engine (FastAPI)      │
│ frontend/ — vanilla ES mods │  + SSE  │ backend/server.py            │
│ sidebar → seven views       │ ──────▶ │ SQLite · DuckDB · ONNX       │
└─────────────────────────────┘         │ llama.cpp / Ollama / mock    │
                                        └──────────────────────────────┘
        both processes run on 127.0.0.1, on your machine, only
```

1. **Install** the NSIS setup and launch LocalShelf. The shell starts the
   engine as a child process, reads the port it prints on stdout, and shows
   `Offline ready` in the sidebar once the engine answers.
2. **Index** something in *Knowledge Base*: drop a PDF, Markdown, CSV or Excel
   file, or paste an absolute path. Documents become overlapping text chunks
   with ONNX embeddings in SQLite; spreadsheets become DuckDB tables, one per
   sheet.
3. **Add a model** in *Models & Hardware*: download a `.gguf` file yourself,
   point the app at it, press **Load**.
4. **Ask** in *Chat Studio*. Document questions retrieve the top-k passages and
   answer with `[1] file p.3` citations. Spreadsheet questions are turned into a
   read-only SQL query, executed in DuckDB, and summarised — the SQL is always
   shown.
5. **Everything stays** in the storage root you chose (`C:\LocalShelf` by
   default): config, SQLite workspace, DuckDB file, models and the embedding
   cache. Move it to `D:` from *Settings* whenever you like.

Ingestion, the Data Explorer and the SQL runner work **without any model at
all**. Only chat needs one.

---

## What leaves this machine

Nothing. Concretely:

- The engine binds `127.0.0.1` and nothing else; there is no listening socket
  on a LAN interface.
- Embedding weights are bundled with the app (pinned revision) and loaded from
  `<storage root>\embedding_cache` with `local_files_only=True`;
  `HF_HUB_OFFLINE=1` is set before `fastembed` is imported.
- The app never downloads a model. You obtain the `.gguf` yourself.
- DuckDB runs with `enable_external_access=false`, so generated SQL cannot read
  files or open sockets.
- No analytics, crash reporting, licence checks or update pings exist in the
  code.

Details and caveats: [12 — Security and privacy](12-security-and-privacy.md).

---

## Chapter list

| # | Chapter | What it covers |
| --- | --- | --- |
| 01 | [Overview](01-overview.md) | Purpose, principles, capabilities, non-goals, status |
| 02 | [Features](02-features.md) | Every screen and control, including the no-model state |
| 03 | [Architecture](03-architecture.md) | Processes, startup, routing, both pipelines, boundaries |
| 04 | [Storage and data](04-storage-and-data.md) | Layout, config keys, SQLite schema, DuckDB naming, backup |
| 05 | [Models](05-models.md) | Downloading, choosing, importing, loading, tuning, errors |
| 06 | [Embeddings and retrieval](06-embeddings-and-retrieval.md) | bge-small, chunking, vector search, offline seeding |
| 07 | [API reference](07-api-reference.md) | All 23 endpoints, request/response shapes, SSE contract |
| 08 | [Frontend](08-frontend.md) | Router, view contract, SSE reader, markdown, theming |
| 09 | [Build and run](09-build-and-run.md) | Dev modes, PyInstaller bundle, installers, known build errors |
| 10 | [Testing and verification](10-testing-and-verification.md) | The 18 smoke checks, network blocker, what is unverified |
| 11 | [Troubleshooting](11-troubleshooting.md) | Symptom → cause → fix, in order of how often it happens |
| 12 | [Security and privacy](12-security-and-privacy.md) | Threat model, guarantees, limits, prompt injection |

---

## Conventions used in these docs

- `<STORAGE_ROOT>` is the active storage root: `C:\LocalShelf` on a fresh
  install, or whatever you chose in *Settings*.
- `<APP_DIR>` is the source checkout (`backend/`, `frontend/`, `src-tauri/`).
- Commands are shown for **Windows** with Git Bash or PowerShell, because the
  shipped installer is Windows-only. Paths use backslashes inside prose and
  forward slashes inside shell commands where both work.
- `python` means the project virtual environment interpreter,
  `backend/.venv/Scripts/python.exe`, unless stated otherwise.
- File references are relative to the repository root.
- Diagrams are ASCII on purpose: they render in any editor, on GitHub, and in a
  terminal pager.

## About the name

The shipped product is **LocalShelf**: that is the window title, the
`app.localshelf.desktop` bundle identifier, the `localshelf-engine.exe`
sidecar and the NSIS installer name. The folder this checkout lives in is
`deskshelf`, which is a directory name only; nothing in the code, config or
installer uses it.
