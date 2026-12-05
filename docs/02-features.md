# 02 — Features

The UI is a single window with a collapsible sidebar and seven views, selected by
hash route. Nothing opens in a second window; no view is a modal.

```
#chat      Chat Studio          ask across documents and tables
#files     Knowledge Base       index, re-sync, remove files
#capture   Scan & Import        image → OCR → Markdown → shelf
#tables    Data Explorer        inspect tables, run read-only SQL
#history   Chat History         resume, export, delete sessions
#models    Models & Hardware    import/load .gguf, tune inference, gauges
#settings  Settings             storage root, prompt, chunking, OCR, theme
```

A view is a module exporting `meta`, `render(container, context)` and an
optional `unmount()`. Switching views calls `unmount()` on the old one and
replaces the DOM; there is no client-side cache to go stale.

The header always shows the active storage root in a pill (`C:\LocalShelf`).
The sidebar footer shows engine status, refreshed every 10 seconds:

| Pill text | Meaning |
| --- | --- |
| `Offline ready` + model name and engine | engine answered `/system/health` |
| `Engine offline` / `start it with START.cmd` | no answer within 5 s; the shell is polling |

While the engine has never answered, a banner sits above the stage: *The local
engine is not running* with the command to start it and a **Retry** button. It
hides itself as soon as `/system/health` succeeds, so a mid-session engine
restart does not take over the screen.

---

## Chat Studio (`#chat`)

The default view. An empty thread shows one of two states:

- **No model selected yet** — a card explaining that chat needs a `.gguf`, with
  a link to *Models & Hardware*. This appears when
  `health.has_model` is false and the engine is not in mock mode.
- **Ask your shelf** — the normal empty state explaining citations and SQL.

### Composer

- Multi-line textarea that grows to 180 px, then scrolls.
- **Enter** sends; **Shift+Enter** inserts a newline.
- **Send** becomes `Streaming…` and is disabled while a turn is in flight, so
  you cannot queue two answers into the same thread.
- A segmented control chooses the route: **Auto**, **Documents**, **Tables**.

### Auto routing

`Auto` is the default. The decision is made *server-side* in
`server.py::_choose_route`, in this order:

1. Explicit mode wins (`Documents` or `Tables`).
2. If no DuckDB tables exist → **documents**.
3. If the message contains a table name (case-insensitive substring) → **tables**.
4. If the message matches the aggregate pattern (`sum`, `total`, `average`,
   `avg`, `count`, `how many`, `highest`, `lowest`, `top`, `group by`, `rows`,
   `column`, `table`, `dataset`, `trend`, `max`, `min`, `median`) → **tables**.
5. If the vector index is empty → **tables** (nothing to retrieve).
6. Otherwise → **documents**.

The route is echoed in the `meta` SSE frame and shown as a small pill on the
answer.

### Streaming

The assistant bubble updates on `requestAnimationFrame` while tokens arrive, so
the caret moves smoothly rather than once per network chunk. Markdown is
rendered incrementally (bold, headings, inline code, lists, fenced code).

### Citations and the inspector

For document questions the engine sends a `sources` frame before the first
token. The right-hand **Inspector** panel lists each retrieved chunk:

```
[1] site-brief.pdf · p.1        0.733
The north ridge station is powered by a 3 kW solar array…
```

The score is cosine similarity, rounded to three decimals. The preview is the
first 280 characters of the chunk. The model is instructed to cite `[1]`, `[2]`
matching these numbers.

For table questions the inspector shows the **executed SQL** with a Copy button
and the returned rows (up to 200) in a table, so a wrong query is visible
immediately rather than hidden behind a confident sentence.

The inspector opens automatically when a query runs; otherwise use the
**Inspector** / **Hide inspector** button. **New** clears the thread (the old
one stays in history) — it does not delete anything.

### What gets persisted

Both the user message and the answer are written to `workspace.db` as they
happen. An assistant message stores `meta_json`: the route, the sources, and the
SQL if a query ran. That metadata is what the inspector rebuilds when you resume
a session later, and what the Markdown export includes.

If the engine reports an error mid-stream (no model, embedding failure), the
error text is appended to the visible answer and shown as a toast, and no
assistant row is written — the failed turn is not silently stored as an answer.

---

## Knowledge Base (`#files`)

The ingestion screen. It shows an **Index status** card (documents, tables,
vector chunks, storage root) and the list of indexed sources.

### Adding files — three routes

1. **Drop files** onto the dropzone. In the desktop app the Tauri drag-drop event
   delivers real filesystem paths, which is what the engine needs. In a browser
   tab the drop is ignored (a browser cannot expose paths).
2. **Add files…** opens the native dialog (Tauri `dialog.open`), filtered to
   `pdf, md, markdown, txt, csv, xlsx, xlsm`, multi-select allowed.
3. **Add by path** reveals a text field for an absolute path. This is the
   fallback in a browser tab, and handy for scripting a batch.

In a browser tab both native buttons fall back to the path field with a toast
saying the picker is desktop-only.

### Supported types

| Extension | Pipeline | Becomes |
| --- | --- | --- |
| `.pdf` | document | text per page → chunks |
| `.md`, `.markdown`, `.txt` | document | whole file → chunks |
| `.csv`, `.tsv` | table | one DuckDB table named after the file |
| `.xlsx`, `.xlsm` | table | one DuckDB table per sheet |
| `.sheet`, `.sheets` | table | one DuckDB table per sheet |
| `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tif`, `.tiff` | OCR | Markdown, via [Scan & Import](#scan--import-capture) |

Anything else is rejected per-file with `Unsupported type .xyz`; the rest of the
batch still runs.

### The list

Each row shows:

- a `doc` or `table` badge,
- the file name (tooltip = full path),
- `N chunks` for documents or `N rows` for tables, size, relative age, and
  `N sheet(s)` when a workbook had several sheets,
- **Re-sync** — re-ingests the same path (same file id, chunks replaced),
- **Remove** — deletes the file's rows and, for a table, drops its DuckDB
  tables.

Removal never touches the original file on disk. Re-sync is how you apply new
chunk settings to an existing document.

### Behaviour worth knowing

- Ingestion is synchronous per request. A 300-page PDF takes a few seconds
  because every chunk must be embedded.
- Re-syncing the same path keeps the file id, so the row updates in place rather
  than duplicating.
- A document with no extractable text (scanned pages) fails with
  `No extractable text found in this file.` If the pages are printed text, export
  them as images and use *Scan & Import* instead.
- A workbook with no non-empty sheets fails with
  `No rows found in this spreadsheet.`
- Failures are isolated per file: one bad file does not abort the batch.

---

## Scan & Import (`#capture`)

Photos of printed text — receipts, invoices, delivery notes, labels, a page
photographed with a phone, a screenshot of a statement — become Markdown
documents on the shelf here. OCR is a separate, small model: **no chat model is
needed**, nothing is downloaded, and the image never leaves the machine.

### The flow

1. **Drop** images on the dropzone (Explorer drag-drop delivers real paths in the
   desktop app) or press **Choose images…** for the native picker. PNG, JPEG,
   WebP, BMP and TIFF, up to 25 MB each.
2. The engine copies the original to `<STORAGE_ROOT>\captures\` and reads it with
   the bundled PP-OCRv6 small models. The queue shows a thumbnail, the line
   count, the elapsed time and a confidence percentage.
3. The selected capture opens as an **editable Markdown draft**: YAML
   front-matter (`source`, `captured`, `ocr`, `confidence`), a `# title`, then the
   extracted text verbatim.
4. **Add to Knowledge Base** writes `<captures>\<id>.md`, embeds it through the
   same pipeline as any document, and tags the row
   `meta = {"source": "ocr", "image": …, "confidence": …}`. **Discard** drops the
   draft; nothing is indexed and the original stays in `captures\`.

The two steps exist for the same reason the SQL runner shows the query before the
rows: a bad read never silently becomes an answer. The raw text is never
generated by the LLM — with a model loaded and *Add a line-items table* on, one
local completion may append a `## Line items` table, and if that call fails the
section is simply absent while the verbatim text stays complete.

### What it reads well, and what it does not

| Input | Result |
| --- | --- |
| Sharp, flat photo of printed text (receipt, invoice, label, screenshot) | reliable, typically 97–99 % confidence on clean renders |
| Angled or shadowed photo of a page | usable, expect some misread characters — fix them in the draft |
| Handwriting, cursive | poor; not a supported input |
| Crumpled, low-light or motion-blurred photos | poor |
| Dense multi-column tables | text is captured, column structure is not; the dash table above is only a starting point |

The first capture in a session takes ~2 s longer while the three ONNX sessions
load; afterwards each image is roughly 1–2 s on the four-core target. This works
with **no `.gguf` at all** — the OCR models are independent of chat inference.

Scanned **PDFs** are still not OCR'd by this feature: `/ingest` reports
`No extractable text found` for them. Export the pages as images (or screenshot
them) and drop those in here.

---

## Data Explorer (`#tables`)

Two halves: a SQL runner and a gallery of tables.

### Read-only SQL runner

- A monospace textarea, `Ctrl+Enter` (or `Cmd+Enter`) to run.
- The result table replaces the previous output; the status line reports
  `N row(s) · M column(s)` in green, or the rejection reason in red.
- **Clear** empties the box and output.

Rules enforced by the engine, not by the UI:

- exactly one statement (no `;` inside, trailing `;` is stripped),
- must start with `SELECT` or `WITH`,
- a keyword deny-list (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `CREATE`, `ALTER`,
  `ATTACH`, `DETACH`, `COPY`, `PRAGMA`, `INSTALL`, `LOAD`, `EXPORT`, `IMPORT`,
  `TRUNCATE`, `REPLACE`, `VACUUM`, `SET`, `CALL`, `GRANT`, `REVOKE`),
- DuckDB itself opens with `enable_external_access=false`,
- at most 200 rows are returned.

Because `REPLACE` is on the deny-list, the SQL string function `replace(…)` is
also rejected. Use `regexp_replace` if you need it.

### Table gallery

One card per DuckDB table: name, row count, column count, up to six columns with
types, and a three-row sample. **Query** pre-fills
`SELECT * FROM "table" LIMIT 20;` and focuses the runner.

Table names are slugged from file and sheet names: lowercase, non-alphanumerics
collapsed to `_`, a leading digit prefixed with `t_`, 56 characters max. A file
`Q3 Sales.xlsx` with sheet `North America` becomes `q3_sales_north_america`.

---

## Chat History (`#history`)

A list of sessions from `workspace.db`, newest first, each showing the title
(the first 60 characters of the first user message), message count and when it
last changed.

- **Resume** navigates to `#chat?session=<id>`; the thread, citations and SQL
  inspector are rebuilt from stored metadata.
- **Export** downloads a Markdown file
  `localshelf-session-<first 8 hex>.md` containing the title, each message with
  its role, and any executed SQL in a fenced block.
- **Delete** removes the session and its messages in one transaction. The files
  and tables it discussed are untouched.

Nothing syncs anywhere; the list is a `SELECT` over your own SQLite file.

---

## Models & Hardware (`#models`)

The inference control panel. Three areas.

### Installed models

`GET /models` scans three places: every `*.gguf` directly inside the storage
root, every `*.gguf` inside `<STORAGE_ROOT>\models`, and every path in
`config.linked_models`. Each row shows the file name, size on disk, estimated
RAM (`size × 1.18 + 420 MB`), and whether it is `shelf root`, `library` or
`linked`. The active model has a green dot and a `loaded` pill; the others have
a **Load** button.

The card header prints the models directory path so you always know where to put
files. **Rescan** re-reads the directory; **Import .gguf** starts the import
flow.

### Import

Pressing **Import .gguf** opens the native file picker filtered to `gguf`. If
the picker returns a path, the app imports it immediately in **link** mode. If
the picker is unavailable (browser tab), a small card appears where you can
paste a path and then choose:

- **Link** — remember the path in `config.linked_models`; the file stays where it
  is. Use this when the model already lives on `D:\models` and you do not want a
  second copy.
- **Copy in** — copy the file into `<STORAGE_ROOT>\models`. Use this when the
  storage root is the thing you back up.

Both modes verify the path exists and ends in `.gguf` before doing anything.
An import then loads the model straight away, so a freshly added model is ready
for chat without a second click; if loading fails (for example the inference
wheel is missing) the toast says why and the model stays in the list.
Full detail, including where to get the file: [05 — Models](05-models.md).

### Inference settings

| Slider | Range | Default | Effect |
| --- | --- | --- | --- |
| Context window | 1024–8192 (step 512) | 4096 | `n_ctx`; **unloads the model** when saved |
| Temperature | 0–1.5 (step 0.05) | 0.2 | sampling temperature for document chat |
| Retrieved chunks (top-k) | 1–10 | 4 | how many passages are put in the prompt |
| Max answer tokens | 128–2048 (step 64) | 768 | generation cap |

**Save** writes them to `config.json`. Context size is the one setting that
cannot change under a loaded model (llama.cpp allocates the KV cache at load
time), so saving a new `n_ctx` unloads the model; reload it to apply.

### Live resources

Polled from `/system/stats` every 2 seconds while the view is open, and stopped
on `unmount`:

- **CPU** — system-wide percentage, bar turns amber above 60 %, red above 85 %.
- **System RAM** — used / total GB.
- **Engine process** — the Python engine's RSS in MB, as a share of a 7 GB
  budget.

### Engine card

Backend (`llama_cpp`, `ollama`, `mock`, or `none`), active model name, and
whether a local Ollama daemon answered on `/api/tags`. **Unload & free RAM**
calls `/models/unload`, drops the llama.cpp context and runs a garbage
collection.

---

## Settings (`#settings`)

### Storage root

Shows the active root, a **Browse…** button (native directory picker) and an
editable path field. **Switch root** posts to `/settings/root`; with
**copy existing data** ticked (the default) the app copies `config.json`,
`workspace.db`, `tables.duckdb`, `models\`, `embedding_cache\`, `captures\` and
`ocr_cache\` to the new
location *before* updating the pointer file. The result line reports which
entries were copied.

The loaded embedder and the in-memory vector matrix are dropped on a root
change, so the next embedding use re-seeds the cache at the new location. If the
target is not writable, nothing is switched and the error is shown inline.

### Answer behaviour

The **system prompt** applies to document questions only; spreadsheet questions
use a dedicated SQL prompt. The default prompt tells the model to answer only
from the provided context, say so when the answer is absent, and cite numbered
blocks.

### Chunking

Chunk size (400–4000 chars) and overlap (0–600 chars). They apply to files
indexed *after* saving; re-sync existing files to apply them. The engine clamps
values: size to at least 200, overlap to at most half the size.

### Appearance

Dark / light segmented control. The theme is stored in `localStorage` for this
window and also written to `config.json`; no restart needed.

### Scan & Import

| Control | Range | Default | Effect |
| --- | --- | --- | --- |
| Read images in Scan & Import | on/off | on | `ocr_enabled`; off makes `/ocr/extract` return 400 |
| Script | English / Latin / Chinese | English | `ocr_language`; all three are served by the one PP-OCRv6 small recogniser |
| Max image edge | 800–3000 px (step 100) | 1600 | `ocr_max_dimension`; the long edge handed to the detector |
| Minimum line confidence | 0–0.9 (step 0.05) | 0.45 | `ocr_min_confidence`; lines below it are dropped from the draft (never all of them) |
| Add a line-items table | on/off | on | `ocr_structure_with_llm`; one local completion, only when a model is loaded |

These apply to the next capture; nothing is re-processed retroactively.

### Workspace files

A short legend of what lives in the root (`workspace.db`, `tables.duckdb`,
`embedding_cache\`, `models\`, `captures\`, `ocr_cache\`), so the folder is
understandable without reading these docs.

---

## Keyboard and interaction summary

| Where | Key | Action |
| --- | --- | --- |
| Chat composer | `Enter` | send |
| Chat composer | `Shift+Enter` | newline |
| SQL runner | `Ctrl+Enter` / `Cmd+Enter` | run query |
| Anywhere | Tab / Shift+Tab | normal focus traversal; no traps |
| Sidebar | collapse button | icon-only rail, remembered in `localStorage` |

## What works before you have a model

This trips people up, so plainly: with no `.gguf` loaded and no Ollama running,
you can still install, index PDFs/Markdown/CSV/Excel, **OCR images in Scan &
Import**, inspect tables, run SQL,
switch the storage root, and browse/export history. Only the two chat routes
need an inference engine, and they fail with an explicit message rather than
hanging:

> No inference engine is ready. Open Models & Hardware, import a .gguf model
> and press Load, start Ollama, or launch the engine with `--mock-llm` for a
> demo.
