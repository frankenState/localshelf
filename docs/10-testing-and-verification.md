# 10 — Testing and verification

LocalShelf has one automated test: `backend/smoke_test.py`. It is an end-to-end
run of the real server against a throwaway storage root, with a deterministic
mock LLM and the network blocked. It is not a unit-test suite, and there is no
coverage metric. This chapter explains what it proves, what it cannot prove, and
how to check the rest by hand.

## Running it

```bash
backend/.venv/Scripts/python backend/smoke_test.py
```

- Takes about a minute on the target machine.
- Creates `.tmp-smoke/` in the repository root (gitignored) and wipes it first.
- Prints one line per check and a final `N/23 checks passed`.
- Exit code 0 when every check passes, 1 otherwise.

Nothing else in the repo is touched: the root, the bootstrap pointer and the
network log are all inside `.tmp-smoke/`.

## How the isolation works

```
.tmp-smoke/
├── cfg/bootstrap.json        {"storage_root": ".tmp-smoke/root"}
├── root/                     the throwaway storage root
│   ├── workspace.db
│   ├── tables.duckdb
│   ├── captures/             fills during the OCR check
│   ├── ocr_cache/            seeds from the bundle on first capture
│   └── embedding_cache/      starts EMPTY on purpose
├── netblock/sitecustomize.py socket hook that refuses non-loopback connect()
├── network-attempts.log      every refused address (should stay empty)
├── fixtures/                 field-notes.md, readings.csv, inventory.xlsx,
│                             site-brief.pdf, receipt.png (drawn with Pillow)
└── netprobe.py / control.log  the positive control
```

The engine subprocess is started with:

```
LOCALSHELF_BOOTSTRAP_DIR=<tmp>/cfg
PYTHONPATH=<tmp>/netblock;<existing PYTHONPATH>
LS_NETLOG=<tmp>/network-attempts.log
```

`sitecustomize` is imported automatically by CPython at startup, so the hook is
installed before the engine imports `fastembed` or ONNX Runtime. It wraps
`socket.socket.connect` and `connect_ex`:

- loopback (`127.0.0.1`, `::1`, `localhost`, `0.0.0.0`, empty) passes through,
- anything else is appended to the log and refused (`OSError` / return 111),
- on import it writes `network-attempts.log.armed`, proving the hook loaded in
  *that* process rather than failing silently.

The positive control is important: a separate process makes the same hook attempt
`1.1.1.1:443` and must be refused. Without it, an empty log could just mean the
hook never loaded.

## The 23 checks

| # | Check | Asserts |
| --- | --- | --- |
| 1 | `embedder/empty-cache` | `embedding_cache` is empty **before** the first ingest |
| 2 | `health` | `/system/health` answers `ok: true`, engine `mock` |
| 3 | `ingest` | all four fixtures (MD, CSV, 2-sheet XLSX, generated PDF) index without error |
| 4 | `embedder/seeded` | `embedding_cache/bge-small-en-v1.5/model_optimized.onnx` now exists at ≥ 10 MB |
| 5 | `network/armed` | the socket hook wrote its `.armed` marker inside the engine process |
| 6 | `network/offline` | zero outbound connection attempts were logged |
| 7 | `files/list` | 4 files listed, documents total ≥ 2 chunks |
| 8 | `tables/list` | exactly 3 tables (`readings`, `inventory_hardware`, `inventory_roster`) |
| 9 | `tables/query` | a `SELECT … WHERE station = 'north_ridge'` returns 42 mm as the max |
| 10 | `tables/guard` | `DROP TABLE readings` is rejected with HTTP 400 |
| 11 | `chat/documents` | SSE produces tokens, sources and a `done` frame |
| 12 | `chat/tables` | SSE produces an executed `sql` event containing `SELECT` |
| 13 | `ocr/status` | `available` and `bundled` are true and 7 image types are advertised (measured before any capture, so `seeded: false`) |
| 14 | `ocr/extract` | a 900×380 receipt PNG drawn with Pillow comes back as 4 lines containing `TOTAL` and `42.00` at confidence > 0.5 (measured 0.988 in 2.2 s) |
| 15 | `ocr/markdown` | the draft carries all four front-matter keys plus `## Extracted text`; the original is in `root/captures/` and `ocr_cache/rapidocr/` now holds the recogniser |
| 16 | `ocr/index` | `/ocr/commit` reports ≥ 1 chunk, the file row carries `meta.source = "ocr"`, and a `chat/documents` turn cites the committed `.md` |
| 17 | `sessions/persist` | the session holds exactly `["user", "assistant"]` |
| 18 | `sessions/export` | the Markdown export starts with `# ` |
| 19 | `system/stats` | RAM total > 0, engine RSS reported |
| 20 | `settings/save` | saving `top_k = 6` is echoed back |
| 21 | `models/scan` | no models found in the fresh root, models dir reported |
| 22 | `settings/root` | switching to `root-two` with copy creates `workspace.db` there and reports copied entries (now including `captures` and `ocr_cache`) |
| 23 | `ocr/offline` | the socket log is still empty after every OCR call — deliberately the last check, so an OCR-time download would be caught |

Checks 1–6 and 23 together are the offline proof: the cache was empty, indexing
succeeded anyway, the weights appeared from the bundle, the blocker was armed,
nothing tried to leave the machine, and the OCR path added no attempts of its
own. Because OCR runs *after* most of the suite and the log assertion runs last,
a download attempt during recognition cannot hide behind an earlier pass.

Check 14 is the one that proves OCR actually reads: a synthetic receipt is
text-LCD-crisp, so the assertion is about the pipeline (detect → recognise →
threshold → render), not about camera-photo quality. Real photos were checked by
hand — see the manual checklist.

Two structural notes about the test:

- It imports `fitz`, `pandas` and `PIL` **before** launching the subprocess.
  Loading those DLLs lazily while the engine process is alive stalls inside the
  Windows loader — a real deadlock that cost 90 s before it was diagnosed.
- The network control uses `Popen` with `stdout/stderr=DEVNULL` and a result
  file, not `capture_output=True`. Piped handles inherited by the engine
  subprocess made `communicate()` wait forever.

## What this test does not cover

- **A real GGUF model.** Every chat check runs `--mock-llm`, which streams a
  canned reply. Token quality, tokens/second, KV-cache behaviour and RAM under a
  real model are untested here.
- **The frozen engine.** The smoke test runs `server.py` through the venv.
  `sitecustomize` does not load inside PyInstaller, so the bundled binary needs
  the proxy trick described below.
- **The installed application.** No check installs the NSIS package.
- **The frontend.** No browser automation, no DOM assertions. UI regressions are
  caught by reading the code or using the app.
- **Tauri/Rust.** No Rust tests; `lib.rs` is exercised only by running the app.

## Testing the frozen engine

The weights live at `_internal/assets/embedder` inside the bundle, and
`sys._MEIPASS` resolves there at runtime. To check a frozen build end to end:

```bash
# 1. fresh root with an empty cache (run from the repository root)
TESTROOT="$(pwd)/.tmp-frozen"
mkdir -p "$TESTROOT/root/embedding_cache" "$TESTROOT/cfg"
printf '{"storage_root":"%s"}' "$(cygpath -w "$TESTROOT/root")" \
  > "$TESTROOT/cfg/bootstrap.json"

# 2. run the binary with every proxy black-holed
cd backend/dist/localshelf-engine
LOCALSHELF_BOOTSTRAP_DIR="$(cygpath -w "$TESTROOT/cfg")" \
HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 \
ALL_PROXY=http://127.0.0.1:1 NO_PROXY= \
./localshelf-engine.exe --mock-llm --port 8811
```

`cygpath` comes with Git Bash and converts the POSIX path to the Windows form
the engine expects. If you are in PowerShell instead, write the JSON with
`Set-Content` and a literal `D:\…` path.

Then POST a document to `/ingest` and confirm:

- the response is `ok: true` in a few seconds,
- `<root>/embedding_cache/bge-small-en-v1.5/model_optimized.onnx` appears
  (~63 MiB),
- `/chat` streams, and a `sources` frame carries a real score.

This was done on this machine: ingest succeeded in 2.7 s from an empty cache and
retrieval returned a 0.733 score, with all proxies pointed at a dead port.

The proxy block is weaker evidence than the socket hook — it only stops
libraries that honour proxy variables. It is still meaningful here because the
embedder is loaded from an explicit local directory with
`local_files_only=True`, so there is nothing to fetch in the first place.

## Manual acceptance checklist

For a release candidate, on a clean machine:

**Install**

- [ ] Installer completes and the app launches.
- [ ] Sidebar shows `Offline ready` within ~5 s.
- [ ] Header pill shows the storage root; `C:\LocalShelf` was created.
- [ ] `%LOCALAPPDATA%\LocalShelf\bootstrap.json` exists and points at the root.

**Offline first index**

- [ ] Disconnect the network (or disable the adapter).
- [ ] Delete `<root>\embedding_cache` contents.
- [ ] Index a PDF in *Knowledge Base*.
- [ ] The file reports `indexed`; the cache repopulates.
- [ ] `%USERPROFILE%\.cache\huggingface` was **not** created.

**Scan & Import**

- [ ] Open *Scan & Import*: the engine card shows `rapidocr 3.10.0 / PP-OCRv6
      small`, `Models bundled`, `Ready yes`, and no model is needed.
- [ ] Photograph a real receipt with a phone, transfer the JPEG, drop it in.
- [ ] The queue shows a thumbnail and a confidence chip; the draft text matches
      the paper line by line, including the total.
- [ ] Correct one misread digit, press *Add to Knowledge Base*, and land on
      *Knowledge Base* with the new `<capture-id>.md` row and `1 chunk`.
- [ ] Ask Chat Studio a question whose answer is only on the receipt: the
      citation names the `.md`.
- [ ] `<root>\captures\` holds both the image and the Markdown;
      `<root>\ocr_cache\rapidocr\` holds three ONNX files.
- [ ] With the network adapter disabled, scan again — it still works.
- [ ] *Discard* a second draft: nothing new appears in *Knowledge Base*.

**Model**

- [ ] Download a GGUF on another machine, copy it to `D:\models`.
- [ ] *Models & Hardware* → *Import .gguf* → *Load*.
- [ ] Engine card shows `llama_cpp` and the file name; RSS jumps.
- [ ] Ask a document question: tokens stream, citations cite `[1]`.
- [ ] Ask a spreadsheet question: SQL appears, rows are returned, summary uses
      the real numbers.
- [ ] *Unload & free RAM* drops RSS back.

**Data**

- [ ] Re-sync a document after changing chunk size: chunk count changes.
- [ ] Remove a file: its rows disappear, the original file is untouched.
- [ ] Export a session: the `.md` opens with title, turns and SQL.
- [ ] Switch the root to `D:\LocalShelf` with copy: data appears there and the
      header pill updates.
- [ ] Restart the app: history, files and the root persist.

**Failure paths**

- [ ] Chat with no model shows the "No model selected yet" card and, if forced,
      an explicit error rather than a hang.
- [ ] `DROP TABLE x` in the SQL runner shows the rejection reason.
- [ ] A scanned PDF with no text layer reports "No extractable text".

## Measuring real performance

Once you have a model, there is no benchmark harness — use the app and the API:

```
GET /system/stats      → app_ram_mb, cpu_percent, model.rss_mb
```

- **RAM**: read `app_ram_mb` before loading, after loading, and after one answer.
- **Speed**: time a fixed prompt with `curl -N … /chat` and count tokens, or
  watch how fast the bubble fills for a ~200-word answer.
- **Retrieval latency**: `rag.search` runs inside the chat request; with a few
  thousand chunks it is tens of milliseconds, dominated by the query embedding.

Reported figures in these docs for RAM and tokens/second are **design targets**,
not measurements from this repository's machine.

## Status

| Claim | Evidence |
| --- | --- |
| First index works with an empty cache and no network | 23/23 smoke checks, socket-blocked |
| Weights ship inside the frozen engine | `_internal/assets/embedder` present; frozen ingest in 2.7 s |
| Image OCR → Markdown → retrieval | smoke `ocr/status`, `ocr/extract` (0.988), `ocr/markdown`, `ocr/index` (cited) |
| The new tab renders and files a scan | live preview against a throwaway root: generated PNG → draft → 1 chunk in *Knowledge Base* |
| OCR never dials out | smoke `ocr/offline` (socket log empty after every OCR call) |
| Retrieval and citations work | smoke `chat/documents`, frozen run score 0.733 |
| SQL guard rejects writes | smoke `tables/guard` |
| Root migration copies data | smoke `settings/root` |
| Debug installer contains the weights | file timestamp/size inspection, not installation |
| Real GGUF inference and RAM | **not verified here** (no `.gguf` available) |
| Installed layout seeds correctly | **not verified here** (installer never installed) |
| Release installer | **not produced** |
