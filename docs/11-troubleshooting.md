# 11 — Troubleshooting

Ordered roughly by how often each problem occurs. Every entry names the cause, so
you can decide whether the fix applies before trying it.

## First, two diagnostics

```bash
# is the engine alive, and on which port / root / model?
curl -s http://127.0.0.1:8765/system/health

# what is it doing? (engine stderr, one line per event)
#   installed app: no console — use the dev engine to see logs
backend/.venv/Scripts/python backend/server.py --mock-llm --port 8765
```

If `/system/health` answers, the engine is fine and the problem is in the UI or
in a specific operation. If it does not answer, nothing in the UI will work and
you can skip to the engine section.

---

## The sidebar says "Engine offline" / "Starting engine"

**Cause:** the webview cannot reach the engine. Five possibilities, in order of
likelihood.

0. **Only the UI was started.** `python scripts/localshelf.py --ui-only` serves
   `frontend/` and nothing else, so the app shows the orange banner *The local
   engine is not running*. Use `START.cmd` (both halves) and the banner
   disappears on the next health poll, or press **Retry** after starting
   `python backend/server.py --port 8765`.
1. **The engine is still starting.** The shell waits up to ~10 s for the port and
   the UI polls `/system/health` every 10 s. Give it a moment.
2. **The engine crashed at startup.** In a debug build, run
   `backend/.venv/Scripts/python backend/server.py --port 8765` in a terminal and
   read the traceback. The usual culprits: a missing dependency
   (`pip install -r backend/requirements.txt`), an unwritable storage root, or a
   port already in use.
3. **The installed engine binary is missing.** `lib.rs` logs
   `[localshelf] engine bundle missing at <path>` to stderr when
   `<resources>\engine\localshelf-engine.exe` is absent — a corrupted or
   hand-assembled install. Reinstall.
4. **A stale `localshelf.api` override** in `localStorage` points at a dead port.
   Clear it in DevTools (`localStorage.removeItem("localshelf.api")`) or open the
   URL with `?api=http://127.0.0.1:8765`.

## The UI loads but every action fails

**Cause:** the page is talking to the wrong base URL. In a browser, the fallback
is `http://127.0.0.1:8765`; if your engine is on another port, pass it:
`http://127.0.0.1:1420/?api=http://127.0.0.1:9000`.

In the installed app this should never happen, because the port comes from
`get_api_base`.

## "No inference engine is ready…"

```
No inference engine is ready. Open Models & Hardware, import a .gguf model and
press Load, start Ollama, or launch the engine with --mock-llm for a demo.
```

(If a model is remembered but unloaded, the text names it: `The model 'x.gguf'
is not loaded.`)

**Cause:** no llama.cpp model is loaded, no model is configured, and no Ollama
daemon answered within 0.6 s.

Fix: import and **Load** a model ([05](05-models.md)), start Ollama
(`ollama serve`, then confirm *Models & Hardware* shows `available`), or run the
engine with `--mock-llm` if you only want to exercise the UI.

Note that importing a model still leaves it unloaded after a restart: the path
is remembered, but the weights are not in RAM until you press **Load**. An
import in the current session loads the model for you.

## "llama-cpp-python is not installed in this build"

**Cause:** the engine's Python has no `llama_cpp` module. `requirements.txt`
deliberately does not include it, because there is no official wheel for every
Python version.

Fix: install the wheel named in `backend/requirements-llm.txt` (Python 3.14), or
`pip install llama-cpp-python` on 3.11–3.13, or use Ollama as the backend. The
known-good command for Python 3.14 is:

```bash
backend/.venv/Scripts/python -m pip install --only-binary :all: \
  --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
  "llama-cpp-python==0.3.36"
```

If you are on the **installed** app, this message means the bundled engine was
built on a machine without the wheel. Rebuild with it installed
([09](09-build-and-run.md)). Until then, Ollama or mock mode are the options.

## `WinError -1073741795` / `0xc000001d` when loading a model

**Cause:** the `llama_cpp` wheel was compiled for AVX-512 and this CPU does not
have it (8th-gen Intel and most laptops do not). The module imports fine and
dies inside `llama_backend_init`, so it looks like a model problem but is not.

Check what the build targets:

```bash
backend/.venv/Scripts/python -c "import llama_cpp; print(llama_cpp.llama_print_system_info())"
```

If it prints `AVX512`, reinstall the AVX2 build: the 0.3.36 CPU wheel from the
index above. The 0.3.38 CPU wheel is the one that currently ships AVX-512 code.

## "The bundled embedding model (bge-small-en-v1.5) could not be loaded"

**Cause:** the ONNX weights are missing from the install, or the seeded copy is
incomplete. The message names both paths it checked.

Fixes, cheapest first:

1. Check `<root>\embedding_cache\bge-small-en-v1.5\model_optimized.onnx` — it
   should be 66,465,124 bytes. A 0-byte or few-MB file is a truncated copy.
2. Delete the whole `bge-small-en-v1.5` folder and index again; it re-seeds from
   the bundle.
3. If it still fails, the bundle itself is missing: in a source checkout run
   `backend/.venv/Scripts/python backend/fetch_embedder.py`; in an install,
   reinstall the app.

Note this is *not* a network problem. If the app were trying to download, the
error would be a Hub timeout instead. See [06](06-embeddings-and-retrieval.md).

## Ingest fails with "No extractable text found in this file"

**Cause:** the PDF has no text layer — it is a scan or an image-only export, and
PyMuPDF returns empty strings for every page.

`/ingest` does not OCR PDFs, but *Scan & Import* does read printed text as an
image. Two routes:

- Export each page as PNG/JPEG (Acrobat, PowerToys, any screenshot tool), then
  drop the images into *Scan & Import* and commit the Markdown. This keeps the
  reviewed-text step, which matters for a page of dense numbers.
- Run the PDF through `ocrmypdf` first and index the resulting text PDF.

The same message appears for an empty `.txt`/`.md` (zero bytes or whitespace
only).

## Ingest fails with "Unsupported type …"

**Cause:** the extension is not in either pipeline. Supported:
`.pdf .md .markdown .txt` (documents) and `.csv .tsv .xlsx .xlsm .sheet .sheets`
(tables).

`.docx`, `.pptx`, `.html`, `.rtf`, `.json`, `.parquet`, `.gguf` are not
supported. Convert to Markdown/CSV, or extend `DOC_KINDS` in `rag_engine.py` and
`TABLE_KINDS` in `tabular_engine.py` with a matching parser.

## Scan & Import: "No text was found in this image"

**Cause:** the detector found no text at all — the photo is blurred, too dark,
mostly a table border, or the print is tiny relative to the frame.

- Crop to the printed area and try again; the model works on the pixels it gets.
- Raise *Settings → Scan & Import → Max image edge* to 2400–3000 px for small
  print. It costs time, not accuracy.
- Check the file really is an image: a 0-byte or corrupt JPEG fails the same way.

## Scan & Import: text comes back garbled or truncated

That is the honest limit of a ~32 MB OCR model, not a bug.

- Handwriting, cursive and stylised logos are out of scope.
- Crumpled, angled or low-light photos lose characters; straighten and light
  the page.
- Lines below *Minimum line confidence* (default 0.45) are dropped on purpose.
  Lower it to 0.2 to see everything, then fix the text by hand — the draft is
  editable precisely because the model is not perfect.
- A dense multi-column table keeps its text but not its columns.

## Scan & Import is disabled or returns 503

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Scan & Import is turned off in Settings.` | `ocr_enabled` is false | Turn it on in *Settings → Scan & Import* |
| 503 `The OCR engine (rapidocr) is not installed in this build` | the frozen bundle was built without the OCR dependencies | rebuild the engine (`PACKAGE.cmd`, or `powershell -File backend/build_sidecar.ps1`) after `pip install -r backend/requirements.txt` |
| 503 `No OCR weights at … and no usable copy at …` | corrupted install or a source checkout without the assets | `backend/.venv/Scripts/python backend/fetch_ocr.py`, or reinstall |

A 400 for a 25 MB+ image is the upload cap, not a failure of the model.

## The first capture takes noticeably longer than the rest

**Cause:** three ONNX sessions (detect, classify, recognise) are created on the
first call. Measured 2.2 s total for the first image on the four-core target,
~1–2 s afterwards. Same pattern as the embedder's first seed — see
`ocr_cache\rapidocr\`, which is empty until the first capture.

## The first index of a file takes 2–3 seconds longer than expected

**Cause:** the embedder is being seeded and the ONNX session created for the
first time (~2.4–2.7 s measured). It is a one-time cost per storage root.

You can watch it happen: `embedding_cache\bge-small-en-v1.5\` is empty until the
first ingest, then fills with 63 MiB.

## Answers are very slow, or the machine swaps

**Cause:** the model does not fit the RAM left over, or the context window is too
large for the CPU.

- Watch *Models & Hardware* → *Engine process*; if RSS approaches your free RAM,
  unload and use a smaller quant (`Q4_K_S`) or a smaller model.
- Lower `n_ctx` from 8192 to 2048–4096 — the KV cache scales with it.
- Set `n_threads` to the number of physical cores (4 on the target machine), not
  the logical count; oversubscribing hurts.
- Close other memory-heavy apps before loading.

There is no GPU path: `n_gpu_layers` is fixed at 0.

## "Choose an existing .gguf file."

**Cause:** `POST /models/import` got a path that does not exist, is a directory,
or does not end in `.gguf` (case-insensitive).

Check with `dir "D:\models"` or `ls -l`; quote paths that contain spaces.

## The model disappears after a restart

**Cause:** it was imported in **link** mode and the file has since moved or been
renamed. `linked_models` stores absolute paths, and the scanner skips entries
that no longer exist without an error.

Fix: re-import the new path, or use **Copy in** so the model lives inside the
storage root and moves with it.

## Switching the storage root is refused

```
'D:\LocalShelf' is not writable: [WinError 5] Access is denied: …
```

**Cause:** the target cannot be created or written — a protected folder
(`C:\Program Files`), a read-only drive, a disconnected network share, or a
folder owned by another user.

Fix: choose a normal folder on a local drive. The writability test creates and
deletes a temp file, so passing it means writes really work.

## Everything looks empty after switching the root

**Cause:** *copy existing data* was unticked, so the new root started with empty
databases by design (that is the "second separate shelf" mode).

Fix: switch back to the previous root, or copy `workspace.db` and
`tables.duckdb` from it into the new root while the app is closed. Your old data
was not deleted.

## SQL is rejected: "Keyword '…' is not allowed."

**Cause:** the deny-list matches the word anywhere in the statement, including in
identifiers and string literals.

```
SELECT replace(name, 'a', 'b') FROM t;          -- rejected: 'replace'
SELECT * FROM orders WHERE status = 'deleted';  -- rejected: 'delete'
```

Fix: rename the column/alias, use `regexp_replace`, or restructure the filter.
This is a deliberate blunt safety net, not a parser.

Other rejections:

| Message | Meaning |
| --- | --- |
| `Only a single statement is allowed.` | a `;` appears inside the SQL |
| `Only read-only SELECT queries are allowed.` | does not start with `SELECT`/`WITH` |
| `Empty SQL statement.` | whitespace only |

## "Table with name … does not exist"

**Cause:** table names are slugged from the file and sheet. `Q3 Sales.xlsx` ⇒
`q3_sales`; sheet `North America` ⇒ `q3_sales_north_america`. A leading digit
gets a `t_` prefix.

Fix: open *Data Explorer* and read the exact names from the gallery; the
**Query** button fills in the correct one.

Also remember that deleting a spreadsheet through *Knowledge Base* drops its
tables — the rows in `files` are the source of truth.

## Ollama shows "not detected"

**Cause:** nothing is listening on `http://127.0.0.1:11434`, or the daemon is
bound to a different port/host.

Checks:

```bash
curl -s http://127.0.0.1:11434/api/tags
ollama list
```

Fixes: start Ollama; if it uses another port, set `ollama_url` in `config.json`
and restart the engine. Only loopback URLs make sense for an offline app.

## The window is blank, or the app closes immediately

**Cause (blank):** WebView2 runtime missing or broken. Windows 11 ships it; old
Windows 10 may not. Install the Evergreen WebView2 Runtime from Microsoft.

**Cause (closes):** the shell panicked while building the window — check the
installed app's event log, or run `cargo tauri dev` to see console output.

## Antivirus quarantines the engine or the install

**Cause:** a PyInstaller binary that spawns a local HTTP server and touches
SQLite looks like a dropper to heuristics. Unsigned binaries are worse.

Fixes: add an exclusion for the install directory and the storage root, or sign
the build. If you are building from source, the bundle is unsigned by default.

Symptom to recognise: the app starts, then the engine never answers, and the
engine exe is missing from `resources\engine`.

## Port already in use

```
OSError: [WinError 10048] Only one usage of each socket address …
```

**Cause:** another process (often an old engine that outlived its window) holds
the port.

Fix: let the engine choose an ephemeral port (omit `--port`), or find and stop
the holder:

```powershell
Get-NetTCPConnection -LocalPort 8765 | Select-Object OwningProcess
Stop-Process -Id <pid>
```

Do not kill by process-name pattern; you may hit an unrelated process.

## Data on OneDrive or a network drive misbehaves

**Cause:** SQLite and DuckDB are not designed for cloud-sync folders or SMB
shares. OneDrive can lock files mid-write; SMB adds latency and locking rules
that produce `database is locked`.

Fix: keep the storage root on a local NTFS drive. If you want sync, sync a
backup copy, not the live root.

## Answers say "the context does not contain the answer" when it clearly does

**Cause:** retrieval returned the wrong chunks — a top-k/chunking/language
mismatch, not a model failure.

Try, in order:

1. Ask with wording closer to the document (embedding search is semantic, not
   keyword-exact).
2. Raise **Retrieved chunks (top-k)** from 4 to 6–8.
3. Re-sync the file after lowering **Chunk size** to 800–1000, so a passage is
   not diluted inside a huge chunk.
4. Check the inspector: if the right chunk is there with a low score, the
   question is the issue; if it is absent entirely, retrieval is.
5. Remember the embedder is English-only.

## Nothing here matches

Collect three things before digging further:

1. `GET /system/health` and `GET /system/stats` output,
2. the exact error text from the UI (toasts carry the engine's `detail`),
3. the engine's stderr, which in a dev run is right in your terminal and in an
   installed app is the Tauri log.

Then look at the relevant chapter: [03](03-architecture.md) for where the failure
sits in the flow, [07](07-api-reference.md) to reproduce it with `curl`, and
[10](10-testing-and-verification.md) to distinguish "broken" from "never
verified here".
