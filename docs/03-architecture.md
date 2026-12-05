# 03 — Architecture

## Two processes, one loopback

LocalShelf is a desktop shell around a local HTTP engine. There is no cloud
component, no database server and no message queue.

```
┌──────────────────────────────────────────────────────────────────────┐
│  localshelf.exe  (Tauri 2 / Rust)                                    │
│                                                                      │
│  ┌────────────────────────────┐      ┌───────────────────────────┐   │
│  │ WebView2                    │      │ EngineState               │   │
│  │ frontend/ (ES modules)      │      │  port: Mutex<Option<u16>> │   │
│  │  api.js ── fetch/SSE ───────┼──┐   │  child: Mutex<Child>      │   │
│  └────────────────────────────┘  │   └───────────────────────────┘   │
│                                  │              │ spawn + stdout      │
└──────────────────────────────────┼──────────────┼────────────────────┘
                                   │              ▼
                    http://127.0.0.1:<port>   ┌──────────────────────────┐
                                   │          │ localshelf-engine.exe    │
                                   └─────────▶│  (or python server.py)   │
                                              │  FastAPI + uvicorn       │
                                              │  SQLite / DuckDB / ONNX  │
                                              └──────────────────────────┘
```

Both processes run as the same Windows user. The engine listens on
`127.0.0.1` only; the shell never proxies traffic, it just tells the webview
which port to use.

## Component map

| Path | Responsibility |
| --- | --- |
| `src-tauri/src/lib.rs` | Spawns the engine, parses its port, exposes `get_api_base`, kills it on exit |
| `src-tauri/tauri.conf.json` | Window, CSP, bundle resources (`backend/dist/localshelf-engine` → `engine`) |
| `frontend/index.html` | Static shell: sidebar, header, one `#view-root` |
| `frontend/js/app.js` | Hash router, health polling, collapse/theme, toast bridge |
| `frontend/js/api.js` | Base-URL discovery, JSON requests, the hand-written SSE reader |
| `frontend/js/ui.js` | Escaping, minimal Markdown, formatting, toasts, Tauri pickers |
| `frontend/js/views/*.js` | One module per screen (`chat`, `files`, `capture`, `tables`, `history`, `models`, `settings`) |
| `backend/ocr_engine.py` | Image → text: bundled PP-OCRv6 ONNX, Pillow preprocessing, captures dir, Markdown rendering |
| `backend/server.py` | All 23 HTTP routes, routing decision, prompt assembly, SSE framing |
| `backend/config_manager.py` | Bootstrap pointer, config persistence, SQLite schema, root migration |
| `backend/rag_engine.py` | Page extraction, chunking, embeddings, seeding, cosine search |
| `backend/tabular_engine.py` | pandas → DuckDB ingest, schema introspection, SQL validation |
| `backend/llm_client.py` | llama.cpp / Ollama / mock, model load/unload, RAM estimate |
| `backend/build_sidecar.ps1` | PyInstaller onedir build, weights guard |
| `backend/smoke_test.py` | 18-check end-to-end test with network blocked |

## Startup sequence

```
Tauri setup()
   └─ start_engine()
        ├─ debug build?   backend/.venv/Scripts/python.exe backend/server.py
        └─ packaged?      <resources>/engine/localshelf-engine.exe
        • stdin/stdout/stderr piped, CREATE_NO_WINDOW
        • stdout reader thread: parse JSON lines → { "port": 51xxx }

engine main()
   1. config.ensure()
        • read %LOCALAPPDATA%\LocalShelf\bootstrap.json
        • candidates: pointer → C:\LocalShelf → %LOCALAPPDATA%\LocalShelf\data
        • first writable wins; create models\ and embedding_cache\
        • load config.json, merge defaults, save it back
        • create SQLite tables + indexes (WAL)
   2. configure_paths()  → FASTEMBED_CACHE_PATH, HF_HOME, *_OFFLINE
   3. _bind(port)        → 127.0.0.1, port 0 = ephemeral unless --port given
   4. print {"port": N, "root": "...", "engine": "..."} + flush
   5. spawn stdin watcher: read() until EOF → os._exit(0)
   6. uvicorn.Server(...).run(sockets=[sock])

webview
   api.js → __TAURI__.core.invoke("get_api_base")
          → up to 40 attempts, 250 ms apart, while the sidecar binds
          → cache the base for the session
   app.js → GET /system/health every 10 s, pill turns green
```

The engine does **not** print a banner before the JSON line; the shell reads
the first parseable line containing `port`. Nothing else may be written to
stdout by the engine, or port discovery would wait for another line — this is
why `uvicorn` runs with `access_log=False`.

## Shutdown sequence

```
user closes window
   → RunEvent::Exit
   → stop_engine()
        drop(child.stdin)      # EOF in the engine's stdin watcher
        sleep 150 ms
        child.kill()           # only if it is still alive
        child.wait()
```

The stdin-EOF path is the graceful one: it lets uvicorn stop accepting
connections and the process exit without a forced kill. The `kill()` is a
safety net for a wedged model load.

## Base-URL resolution in the UI

`api.js::apiBase()` resolves once per page load, in this order:

1. `?api=http://127.0.0.1:PORT` query parameter (handy for testing a second
   engine),
2. `localStorage["localshelf.api"]` (set by `setApiBase`, exposed for
   development),
3. the Tauri command `get_api_base`,
4. `http://127.0.0.1:8765` — the fixed port used by the development workflow.

That is why `START.cmd` (which starts both) or `python backend/server.py --port 8765` works in a
plain browser with no Tauri at all.

## Concurrency and state

uvicorn runs **one** worker event loop. Every route is a plain `def`
(synchronous), so FastAPI dispatches it to the threadpool; the SSE routes return
a generator that is consumed on that threadpool. Consequences:

- A long ingest blocks one threadpool worker, not the loop; other requests still
  answer.
- `LlmClient` guards `load()`/`unload()` with a `threading.Lock`. Generation is
  not queued — two chat requests against the same loaded model would interleave
  inside llama.cpp. The app is single-user and the UI disables **Send** while
  streaming, so this does not happen in practice.
- `RagEngine._matrix` caches the whole vector matrix in RAM. It is invalidated
  (`None`) by ingest, delete, root switch and `reset()`, and rebuilt lazily on
  the next search. There is no lock; the assumption is one indexing operation at
  a time, which the UI enforces.
- Tables are read from DuckDB per request through a short-lived connection, so a
  stale table list is impossible.

## Route decision

```
POST /chat ──▶ _choose_route(message, mode)
                 │
                 ├─ mode == "documents" | "tables"  → that
                 ├─ no DuckDB tables                → documents
                 ├─ message contains a table name   → tables
                 ├─ aggregate vocabulary match      → tables
                 ├─ vector index empty              → tables
                 └─ otherwise                        → documents
```

The decision is logged into the assistant message's `meta_json`, so a resumed
session shows the same route pill.

## Document pipeline (RAG)

```
ingest(path)
  │
  ├─ suffix .pdf?  PyMuPDF, page.get_text("text") per page → [(page_no, text)]
  └─ else          read_text(utf-8, errors="replace")     → [(None, text)]
  │
  ├─ chunk_text(size=chunk_size, overlap=chunk_overlap)
  │     whitespace normalised, sliding window, step = size − overlap
  │
  ├─ embed(chunks)          fastembed bge-small-en-v1.5 → float32[384] each
  │
  └─ SQLite: DELETE chunks WHERE file_id; INSERT chunks; UPSERT files row
```

```
POST /chat (documents)
  │
  ├─ rag.search(question, top_k)
  │     load matrix (all embeddings, one vstack) → cosine → argsort top-k
  ├─ prompt: system = config.system_prompt + numbered context blocks
  │            user  = the question
  ├─ SSE: meta → sources → token* → done
  └─ persist assistant message with sources in meta_json
```

Context blocks are formatted `[n] (file.pdf p.3)` followed by the chunk text,
which is what the model is told to cite.

## Spreadsheet pipeline (Text-to-SQL)

```
ingest(path)
  │
  ├─ .csv/.tsv  → pandas.read_csv(sep)              → one frame, table = file stem
  └─ .xlsx/.xlsm/.sheet/.sheets → read_excel(sheet_name=None) → one frame per sheet
  │
  ├─ columns slugged: lowercase, [^0-9a-z_] → "_", leading digit → "t_"
  ├─ DuckDB: CREATE OR REPLACE TABLE "stem_sheet" AS SELECT * FROM _frame
  └─ SQLite files row: kind="table", meta_json = [{table, sheet, rows, columns}]
```

```
POST /chat (tables)
  │
  ├─ schema_prompt(): up to 8 tables → "TABLE name (col type, …) -- N rows"
  │                   plus two sample rows per table
  ├─ llm.stream(temperature 0, max 320) → text containing ```sql … ```
  ├─ extract the first fenced SQL block
  ├─ validate(): single statement, SELECT/WITH, keyword deny-list
  ├─ DuckDB execute(fetchmany 200), enable_external_access=false
  ├─ SSE: sql {sql, columns, rows}
  ├─ second prompt: summarise the rows using the real numbers
  └─ SSE: token* (SQL text, heading, summary) → done
```

The two-pass design is deliberate: the SQL is shown and executed before the
model is allowed to describe it, so a hallucinated table name surfaces as an
error instead of a confident paragraph.

## SSE sequence (document question)

```
client                          engine
  │  POST /chat {message,…}        │
  │ ─────────────────────────────▶ │  ensure session, persist user msg
  │ ◀──── event: meta ──────────── │  {route, session_id, engine}
  │ ◀──── event: sources ───────── │  [{index, file, page, score, preview}]
  │ ◀──── event: token ─────────── │  {"text":"The "}
  │ ◀──── event: token ─────────── │  {"text":"north "}
  │            …                   │
  │ ◀──── event: done ──────────── │  {message_id, session_id}
```

Every frame is `event: <name>\ndata: <json>\n\n`. The browser reader splits on
`\n\n`, so a token containing a newline is safe (JSON escapes it).

## Development vs packaged

| | `cargo tauri dev` / `START.cmd` | Installed app |
| --- | --- | --- |
| Engine entry | `backend/server.py` through the venv interpreter | `engine/localshelf-engine.exe` (PyInstaller onedir) |
| Frontend | `scripts/localshelf.py --ui-only` on `127.0.0.1:1420`, hot reload by refresh | static files embedded in the exe |
| Embedder path | `backend/assets/embedder` | `_internal/assets/embedder` inside the resource dir |
| Native dialogs | available (`tauri dev`) | available |
| Browser-only `START.cmd` | dialogs fall back to typed paths | n/a |

The onedir bundle is chosen over onefile deliberately: onefile unpacks ~200 MB
into `%TEMP%` on every launch, which costs seconds of cold start and leaves
garbage behind. onedir starts in roughly 0.2 s.

## Failure modes and what you see

| Failure | Symptom | Handled by |
| --- | --- | --- |
| Engine binary missing | sidebar stuck on `Starting engine`; shell logs `engine bundle missing` | `lib.rs` prints the expected path |
| Port bind fails | process exits before printing JSON | pick another `--port`, or let it use port 0 |
| Engine crashes mid-turn | SSE ends without `done`; UI keeps the partial answer | `chat.js` catches the stream error |
| Model not loaded | chat answers with an explicit "No inference engine is ready" | `LlmError` → SSE `error` frame |
| Embedder missing/corrupt | ingest returns "bundled embedding model … could not be loaded" | `EmbeddingUnavailable` |
| Root not writable | switch refused with the OS error | `PermissionError` → HTTP 400 |
| Rejected SQL | red status line with the keyword or rule | `QueryRejected` → HTTP 400 |
