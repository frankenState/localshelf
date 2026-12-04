# 09 — Build and run

Three things can be built independently: the **engine** (Python → PyInstaller),
the **UI** (already static), and the **installer** (Tauri → NSIS). For everyday
work you need none of them — `npm run tauri:dev` runs the source directly.

## Prerequisites

| Requirement | Version | Why |
| --- | --- | --- |
| Windows 10/11 | — | only the Windows NSIS target is wired up |
| WebView2 runtime | current | Evergreen on Windows 11; a separate install on old Windows 10 |
| Python | 3.11–3.14 (64-bit) | engine; wheels only, no compiler needed |
| Node.js | 20+ | only for the Tauri CLI |
| Rust (rustup) | 1.77+ | desktop shell |
| MSVC build tools | VS 2022 C++ workload | `rustc` link step for the shell |
| ~4 GB free disk | — | Rust target dir is large; the engine bundle is ~200 MB |

Verified on this machine: Python 3.14.5, Node 24.14.1, Rust 1.99.1.

## One-time setup

```bash
# 1. engine virtualenv
python -m venv backend/.venv
backend/.venv/Scripts/pip install -r backend/requirements.txt

# 2. optional: real llama.cpp inference (see the caveat below)
backend/.venv/Scripts/pip install llama_cpp_python-0.3.16-cp314-cp314-win_amd64.whl

# 3. UI tooling (Tauri CLI only)
npm install
```

`backend/requirements.txt` is CPU-only and deliberately small:

```
fastapi==0.128.0      uvicorn==0.41.0      pymupdf==1.26.7
fastembed==0.7.4      onnxruntime==1.32.0  numpy==2.3.5
pandas==2.3.3         openpyxl==3.1.5      duckdb==1.4.3
psutil==7.1.3
```

No PyTorch, no LangChain, no transformers. That is what keeps the bundle near
200 MB and the cold start under a second.

### The llama.cpp wheel caveat

`llama-cpp-python` has no official PyPI wheel for Python 3.14. `requirements-llm.txt`
documents the community CPU build used here:

```
pip install llama_cpp_python-0.3.16-cp314-cp314-win_amd64.whl
python -c "import llama_cpp; print(llama_cpp.__version__)"
```

If you are on Python 3.11–3.13, `pip install llama-cpp-python` from PyPI is the
simpler route. Without either, the engine still runs: it falls back to Ollama,
and mock mode needs nothing at all.

## Run modes

### A. Engine only (no UI)

```bash
backend/.venv/Scripts/python backend/server.py --mock-llm --port 8765
```

| Flag | Effect |
| --- | --- |
| `--port N` | fixed port (default 0 = ephemeral, printed on stdout) |
| `--mock-llm` | deterministic streaming, no model required |
| `--print-config` | print the resolved root and config, then exit |

It prints one JSON line and then serves quietly (uvicorn log level `warning`,
access log off). Stop it with Ctrl+C; it also exits when stdin closes, which is
how the shell tears it down.

### B. UI only (browser)

```bash
npm run dev            # http://127.0.0.1:1420
```

With the engine on port 8765 the UI finds it by default. To point elsewhere, use
`http://127.0.0.1:1420/?api=http://127.0.0.1:9000`. Native file/directory
dialogs are unavailable here, so views fall back to typed paths.

### C. Whole desktop app (normal development)

```bash
npm run tauri:dev
```

Tauri runs `scripts/dev-server.mjs` as `beforeDevCommand`, opens the window, and
the Rust `setup()` hook spawns `backend/.venv/Scripts/python.exe server.py`. The
webview gets the port from `get_api_base`. Native dialogs work. This is the mode
to use when touching Rust or testing drag-drop.

## Building the engine bundle

```bash
npm run build:engine
# equivalent:
powershell -NoProfile -ExecutionPolicy Bypass -File backend/build_sidecar.ps1
```

What the script does:

1. **Fails immediately** if `backend/assets/embedder/model_optimized.onnx` is
   missing — a release must never ship without the offline weights.
2. Fails if `backend/assets/ocr/PP-OCRv6_rec_small.onnx` is missing, for the same
   reason: Scan & Import must work on a machine that has never been online.
3. Fails if the venv interpreter is missing.
4. Installs/updates PyInstaller (skip with `-SkipInstall`).
5. Runs PyInstaller with `--onedir --clean --noconfirm`, excluding `tkinter`,
   `matplotlib`, `scipy`, `pytest`, `IPython`, `torch`, collecting uvicorn and
   fitz submodules, ONNX Runtime binaries, fastembed data, the `cv2` binaries and
   the `rapidocr` package data, plus
   `--add-data "<embedder>;assets/embedder"` and
   `--add-data "<ocr>;assets/ocr"`.
6. Prints the output path.

Output:

```
backend/dist/localshelf-engine/
├── localshelf-engine.exe          18,278,172 bytes
└── _internal/
    ├── assets/embedder/           the 63 MiB ONNX bundle
    ├── assets/ocr/                the 32 MiB PP-OCRv6 small bundle
    ├── fastembed/ onnxruntime/ …  libraries and data
    └── …
```

`--onedir` (not `--onefile`) is deliberate: onefile re-extracts ~200 MB into
`%TEMP%` on every launch. Startup with onedir is ~0.2 s.

### Testing the frozen engine without the installer

```bash
cd backend/dist/localshelf-engine
HTTP_PROXY=http://127.0.0.1:1 HTTPS_PROXY=http://127.0.0.1:1 \
ALL_PROXY=http://127.0.0.1:1 NO_PROXY= ./localshelf-engine.exe --mock-llm --port 8811
```

Pointing every proxy at a dead loopback port is a coarse but effective network
block for a frozen binary (the `sitecustomize` hook used by the smoke test does
**not** load inside PyInstaller — see [10](10-testing-and-verification.md)). Then
`POST /ingest` a file with an empty `embedding_cache` and confirm it seeds and
indexes, then `POST /ocr/extract` the same image twice — once with an empty
`ocr_cache` — and confirm `/ocr/status` reports `bundled: true`, the cache fills
with three ONNX files, and the response contains the text. `sitecustomize` does
not exist here, so the proxy trick is the only network block; that is acceptable
because both loaders use explicit local paths.

## Building the installer

```bash
npm run tauri:build                       # release
npx tauri build --debug --bundles nsis    # debug, much faster
```

| | Debug | Release |
| --- | --- | --- |
| Rust profile | unoptimised | `opt-level="s"`, LTO, strip |
| Installer path | `src-tauri/target/debug/bundle/nsis/` | `src-tauri/target/release/bundle/nsis/` |
| Approx. build time | several minutes | longer (LTO + single codegen unit) |
| Measured installer | **129.5 MiB** (`LocalShelf_1.0.0_x64-setup.exe`) | not built on this machine |

The installer is large because it contains the Python runtime, ONNX Runtime,
pandas/NumPy, DuckDB, PyMuPDF, the 63 MiB embedder and — since Scan & Import —
the 32 MiB OCR weights plus `opencv-python-headless`, so expect roughly **+95 MB**
over the 1.0.0 figure. That is the price of shipping an offline engine with no
installer-time downloads. If you need the old size back, dropping
`--collect-binaries cv2` is not enough: `rapidocr` imports OpenCV itself.

What gets bundled: `bundle.resources` maps
`../backend/dist/localshelf-engine` → `engine` inside the resource directory.
`lib.rs` therefore looks for `<resources>\engine\localshelf-engine.exe` in a
packaged build, and runs the venv interpreter in a debug build. **Always rebuild
the engine before the installer**, otherwise the installer carries stale Python
code.

Build order matters:

```
backend/assets/embedder   ← must exist (vendored in this repo)
        ↓ build:engine
backend/dist/localshelf-engine
        ↓ tauri build
LocalShelf_1.0.0_x64-setup.exe
```

### Runtime environment variables

| Variable | Read by | Purpose |
| --- | --- | --- |
| `LOCALSHELF_BOOTSTRAP_DIR` | `config_manager` | override where `bootstrap.json` lives (tests) |
| `LOCALSHELF_EMBEDDER_DIR` | `rag_engine` | override the bundled weights directory |
| `LOCALSHELF_PORT` / `PORT` | `scripts/dev-server.mjs` | UI dev server port (default 1420) |
| `FASTEMBED_CACHE_PATH`, `HF_HOME`, `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE` | set **by** the engine | keep caches in the root, forbid downloads |

None are required in normal use.

## Known build problems

### `os error 32` — file in use by another process

```
failed to bundle project: The process cannot access the file because it is
being used by another process. (os error 32)
```

Cause: an earlier `makensis.exe` (usually from a build you interrupted or that
timed out) still holds the output `.exe`. Fix:

1. list `makensis.exe` processes and note their PIDs,
2. kill those specific PIDs (not by name pattern — your own shell may match),
3. delete the stale `bundle\nsis\LocalShelf_*.exe`,
4. rebuild.

### `Bundled embedding weights missing`

The guard in `build_sidecar.ps1` fired. The weights live at
`backend/assets/embedder/` and must not be gitignored. Restore them with:

```bash
backend/.venv/Scripts/python backend/fetch_embedder.py
```

### `Python venv missing`

```bash
python -m venv backend/.venv
backend/.venv/Scripts/pip install -r backend/requirements.txt
```

### Tauri: `failed to run custom build command` / linker errors

The MSVC C++ workload is missing, or `rustup` has no `stable-x86_64-pc-windows-msvc`
toolchain. Install the Visual Studio Build Tools and re-run `cargo build` once.

### UI loads but every call fails

The engine is not running, or is on a different port. Check
`GET http://127.0.0.1:8765/system/health` in a browser; if it fails, start the
engine with `--port 8765`, or open the UI with `?api=…`.

### `npm run dev` binds the wrong port

Some shells export `PORT=0`. The server ignores non-positive values and falls
back to 1420, but if you set `LOCALSHELF_PORT` to something in use the bind
fails. Unset it or pick another port.

## Clean rebuild

```bash
# engine
rm -rf backend/build backend/dist backend/*.spec
npm run build:engine

# shell + installer
rm -rf src-tauri/target          # expensive: full Rust rebuild
npm run tauri:build
```

`backend/localshelf-engine.spec` is generated by PyInstaller and gitignored. If
you keep a hand-edited spec, remember it embeds an absolute path to the weights
folder, so it is machine-specific.

## Where the artifacts land

| Artifact | Path |
| --- | --- |
| Engine bundle | `backend/dist/localshelf-engine/` |
| Installer | `src-tauri/target/{debug,release}/bundle/nsis/LocalShelf_1.0.0_x64-setup.exe` |
| Installed app | `%LOCALAPPDATA%\LocalShelf` (Tauri default), engine under its `resources\engine` |
| User data | the storage root, not the install directory |

Uninstalling removes the program, not your storage root — your documents, index
and models survive. Delete the root yourself if you want them gone.

## What was actually built here

On this machine the debug installer was produced and is 129.5 MiB, newer than
both the vendored weights and the engine bundle, so it contains them. It has
**not been installed or launched**, so the installed-layout resource path is
inferred from `tauri.conf.json` and `lib.rs`, not exercised. A release installer
has not been produced. Details: [10](10-testing-and-verification.md).
