# LocalShelf

Offline local RAG and data studio. Indexes PDFs, Markdown and spreadsheets from
your own disk, reads photos of printed text into Markdown with a bundled OCR
model, answers questions with a local `.gguf` model, and turns spreadsheet
questions into read-only SQL you can inspect. No accounts, no network calls, no
cloud.

```
┌── Tauri shell (WebView2) ──┐        ┌── Python engine (sidecar) ──┐
│ frontend/ (vanilla ES6)   │  HTTP  │ backend/server.py (FastAPI) │
│ sidebar → seven views     │ ─────▶ │ SQLite · DuckDB · fastembed │
└───────────────────────────┘  SSE   │ llama.cpp / Ollama / mock   │
                                     └─────────────────────────────┘
```

## Layout on disk

```
<STORAGE_ROOT>\            default C:\LocalShelf (configurable to D:\LocalShelf, …)
├── config.json            active root, model path, sampling + chunking params
├── workspace.db           SQLite: files, chunks + vectors, sessions, messages
├── tables.duckdb          DuckDB: one table per CSV / Excel sheet
├── models\                your .gguf files (or links to them)
├── embedding_cache\       fastembed / ONNX weights — never %USERPROFILE%\.cache
├── captures\              scanned images + the Markdown filed from them
└── ocr_cache\             OCR weights, seeded from the installer
```

A ~200-byte pointer at `%LOCALAPPDATA%\LocalShelf\bootstrap.json` records which
root is active, because the root cannot be discovered before it is chosen.
WebView2 keeps its own profile under `%LOCALAPPDATA%` — that is the only
OS-level directory the app does not control.

## Requirements

- Windows 10/11 with the WebView2 runtime (present on current Windows builds)
- Python 3.11–3.14 with a local venv (deps install from wheels only) — the launcher
  creates and fills the venv for you on first run
- Rust 1.77+ (`rustup`) only when building the desktop shell / installer
- Docker (optional) for the container mode
- A GGUF model, e.g. Qwen 2.5 3B Instruct Q4_K_M or Llama 3.2 3B Instruct
  Q4_K_M (~2 GB RAM each) — never bundled with the installer

## Run it locally

There is no Node, no npm and no build step. Two wrappers and one Python script:

```bash
START.cmd          # Windows: menu → 1) Local  2) Docker  3) Auto
./START.sh         # Linux / macOS: same menu
```

**Local** checks `backend/.venv` against the pins in `backend/requirements.txt`
(and offers to create the venv or install what is missing), starts the engine on
`127.0.0.1:8765`, serves the UI on `http://127.0.0.1:1420`, and stops both on
Ctrl+C. **Docker** runs the same app in a container with its data in a named
volume. **Auto** takes the local path when the venv is ready and Docker when it
is not.

```bash
# skip the menu
python scripts/localshelf.py --mode local
python scripts/localshelf.py --mode docker

# UI only (what `cargo tauri dev` runs as beforeDevCommand)
python scripts/localshelf.py --ui-only

# no .gguf yet? deterministic mock replies instead:
python scripts/localshelf.py --mode local --mock
```

The UI falls back to `http://127.0.0.1:8765` when it is not running inside
Tauri; append `?api=http://127.0.0.1:PORT` to point it elsewhere.

Or run the whole desktop app (the shell spawns the engine itself). This is the
only path that needs Rust:

```bash
cargo install tauri-cli --locked --version ^2   # once
cargo tauri dev
```

Without a loaded model, chat reports a clear error; ingestion and the Data
Explorer work immediately. `--mock-llm` streams deterministic tokens so the
whole SSE/citation/SQL path can be exercised on a machine with no model.

## Build the installer

```bash
PACKAGE.cmd / ./PACKAGE.sh
# prints the current version, recommends the next patch (1.0.0 → 1.0.1), lets you
# type any N.N.N, then rebuilds the engine and runs `cargo tauri build`.
```

Steps the script performs, if you want them individually:

```bash
powershell -NoProfile -ExecutionPolicy Bypass -File backend/build_sidecar.ps1
#   PyInstaller onedir bundle → backend/dist/localshelf-engine
cargo tauri build
#   NSIS installer → src-tauri/target/release/bundle/nsis
```

The engine ships as a **onedir** bundle (fast cold start) referenced from
`bundle.resources` in `src-tauri/tauri.conf.json`, and `src-tauri/src/lib.rs`
launches it on app start, reads the port it prints on stdout, exposes it to the
webview via the `get_api_base` command, and kills it on exit.

## How the two pipelines work

| Input | Parser | Storage | Retrieval |
| --- | --- | --- | --- |
| `.pdf` | PyMuPDF (`fitz`) per page | `chunks` table, float32 embedding blobs | cosine top-k in NumPy, page-level citations |
| `.md`, `.txt` | plain read | same | same |
| `.png .jpg .jpeg .webp .bmp .tif .tiff` | **Scan & Import**: PP-OCRv6 small ONNX (bundled) → editable Markdown → `.md` | `captures\<sha1>.md` + `chunks` | cosine top-k like any document |
| `.csv`, `.xlsx`, `.sheet` | pandas + openpyxl, one table per sheet | `tables.duckdb` | schema + sample rows → SQL → executed result → summary |

SQL is validated as a single `SELECT`/`WITH` statement, forbidden keywords are
rejected, and DuckDB runs with `enable_external_access=false`, so a generated
query cannot touch the filesystem or the network. The executed SQL is always
shown in the inspector.

Embeddings use `bge-small-en-v1.5` (ONNX, 384 dimensions, ~66 MB) through
`fastembed` (ONNX Runtime, ~150 MB RAM, no PyTorch). The weights ship **inside
the installer** in `backend/assets/embedder` (pinned revision, see its
`MANIFEST.md`), so indexing never needs a network. On first use the engine copies
them into `<STORAGE_ROOT>\embedding_cache\bge-small-en-v1.5\` and loads that
copy with `specific_model_path` + `local_files_only`; `HF_HUB_OFFLINE=1` is set
before `fastembed` is imported as a second guard. Nothing is downloaded and no
`%USERPROFILE%` cache is created.

`backend/build_sidecar.ps1` embeds the folder next to the engine
(`_internal/assets/embedder`) and refuses to build if the weights are missing.
Refresh them with `backend/.venv/Scripts/python backend/fetch_embedder.py`.

OCR follows the same rule: `backend/assets/ocr` carries the three PP-OCRv6 small
ONNX files (32 MiB, Apache-2.0, digests in its `MANIFEST.md`), seeded into
`<STORAGE_ROOT>\ocr_cache\rapidocr` and loaded through explicit local
`model_path` values, so a scan needs no `.gguf`, no network and no chat model.
Refresh them — offline, from the installed wheel — with
`backend/.venv/Scripts/python backend/fetch_ocr.py`.

## Verification

```bash
backend/.venv/Scripts/python backend/smoke_test.py
```

Indexes a Markdown note, a CSV, a two-sheet workbook and a generated PDF into a
throwaway root, OCRs a generated receipt image into Markdown and files it, then
checks health, listing, table queries, the SQL guard, document chat with
citations, table chat with an executed SQL statement, session persistence/export,
settings and model scanning — 23 checks in all.

It runs the engine with the network blocked: a `sitecustomize` hook on
`PYTHONPATH` refuses every non-loopback `connect()` and logs the attempt, and the
storage root starts with an **empty** `embedding_cache`. The run therefore proves
that first-launch indexing seeds the weights from the bundle and works offline:
`embedder/empty-cache`, `embedder/seeded`, `network/armed` and `network/offline`
pass alongside the pipeline checks, and `ocr/offline` re-asserts the empty log
after every OCR call.

## Documentation

The full manual lives in [`docs/`](docs/README.md):

| Chapter | Contents |
| --- | --- |
| [01 Overview](docs/01-overview.md) | Purpose, design principles, non-goals, status |
| [02 Features](docs/02-features.md) | Every screen and control |
| [03 Architecture](docs/03-architecture.md) | Processes, startup, routing, both pipelines |
| [04 Storage and data](docs/04-storage-and-data.md) | Layout, config keys, schemas, backup |
| [05 Models](docs/05-models.md) | **Downloading, importing and loading a GGUF** |
| [06 Embeddings](docs/06-embeddings-and-retrieval.md) | bge-small, chunking, offline seeding |
| [07 API reference](docs/07-api-reference.md) | 23 endpoints and the SSE contract |
| [08 Frontend](docs/08-frontend.md) | Router, view contract, SSE reader |
| [09 Build and run](docs/09-build-and-run.md) | Dev modes, bundle, installers |
| [10 Testing](docs/10-testing-and-verification.md) | The 23 smoke checks and what is unverified |
| [11 Troubleshooting](docs/11-troubleshooting.md) | Symptom → cause → fix |
| [12 Security](docs/12-security-and-privacy.md) | Threat model and boundaries |

## Known limits

- Real inference, RAM and tokens/sec on an i5-8250U/16 GB were **not** measured
  in this environment: no `.gguf` file was available. The UI's hardware gauges
  report real numbers from `psutil` as soon as a model is loaded.
- `llama-cpp-python` for Python 3.14 comes from a community CPU wheel; without
  it the engine falls back to a local Ollama daemon and says so in the UI.
- Re-sync a document after changing chunk size/overlap — existing chunks keep
  the settings they were indexed with.
- OCR reads printed text, not handwriting, and it does not re-OCR scanned PDFs
  in place: export pages as images and use *Scan & Import*.
- The Apple/Linux bundles are configured but only the Windows NSIS target is
  wired up.
