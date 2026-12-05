# 09 — Build and run

Three things can be built independently: the **engine** (Python → PyInstaller),
the **UI** (already static), and the **installer** (Tauri → NSIS). For everyday
work you need none of them — `cargo tauri dev` runs the source directly, and
`START.cmd` runs everything in the browser with no Rust at all.

## Prerequisites

| Requirement | Version | Why |
| --- | --- | --- |
| Windows 10/11 | — | only the Windows NSIS target is wired up |
| WebView2 runtime | current | Evergreen on Windows 11; a separate install on old Windows 10 |
| Python | 3.11–3.14 (64-bit) | engine; wheels only, no compiler needed |
| Docker (optional) | any recent | only for the container mode |
| Rust (rustup) | 1.77+ | desktop shell and installer |
| MSVC build tools | VS 2022 C++ workload | `rustc` link step for the shell |
| ~4 GB free disk | — | Rust target dir is large; the engine bundle is ~200 MB |

Verified on this machine: Python 3.14.5, Rust 1.99.1, Docker 29.5.3 (the CLI;
the daemon was not running during those checks, so the container image was not
built here).

There is **no Node.js and no npm anywhere** in this project: the UI is static, the
launcher is Python, and the Tauri CLI is the Rust `cargo tauri`.

## One-time setup

```bash
# 1. engine virtualenv
python -m venv backend/.venv
backend/.venv/Scripts/pip install -r backend/requirements.txt

# 2. real llama.cpp inference (see the caveat below)
backend/.venv/Scripts/python -m pip install --only-binary :all: \
  --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
  "llama-cpp-python==0.3.36"

# 3. nothing else — no Node toolchain.
#    Only for the desktop shell / installer, once:
cargo install tauri-cli --locked --version ^2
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

PyPI has no official wheel for Python 3.14, but the project's CPU wheel index
does. `requirements-llm.txt` documents the exact command and the one trap:

```bash
backend/.venv/Scripts/python -m pip install --only-binary :all: \
  --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu \
  "llama-cpp-python==0.3.36"
backend/.venv/Scripts/python -c "import llama_cpp; print(llama_cpp.llama_print_system_info())"
```

Pin **0.3.36**. The 0.3.38 CPU wheel is built with AVX-512 and dies with
`0xc000001d` on any CPU without it (all 8th-gen Intel laptops, most others).
The `llama_print_system_info()` line above must only list flags your CPU has.
0.3.36 is also new enough for current architectures: Qwen3.5 (`qwen35`) support
landed in llama.cpp in February 2026.

On Python 3.11–3.13, `pip install llama-cpp-python` from PyPI is the simpler
route. Without any wheel the engine still runs: it falls back to Ollama, and
mock mode needs nothing at all. `PACKAGE` bundles `llama_cpp` into the engine
when it is installed in `backend/.venv`.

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
how the shell tears it down. An EOF within the first two seconds is ignored —
that is a double-clicked exe or a `--port` run from a shell with no parent
holding the other end, and exiting there made standalone runs die instantly.

### B. Local, one command (browser)

```bash
START.cmd              # Windows: menu → 1) Local  2) Docker  3) Auto
./START.sh             # Linux / macOS: same menu
```

Both wrappers only locate a Python and run `scripts/localshelf.py`. Pick
**Local** (or pass `--mode local`) and the launcher:

1. checks `backend/.venv` against the pins in `backend/requirements.txt` using
   `importlib.metadata` — no heavy imports, ~0.2 s — and offers to create the
   venv or `pip install -r` when they do not match (that is the only step that
   needs a network, once);
2. starts the engine on `127.0.0.1:8765` with its stdin held open, the same
   contract the Tauri shell uses, and prints the port line it emits;
3. serves `frontend/` on `http://127.0.0.1:1420` and prints both URLs;
4. stops the engine on Ctrl+C, and exits with the engine's code if it dies first.

| Flag | Effect |
| --- | --- |
| `--mode local\|docker\|auto` | skip the menu |
| `--mock` | `--mock-llm`: deterministic tokens, no model needed (`LOCALSHELF_MOCK=1` too) |
| `--ui-only` | serve `frontend/` only — Tauri's `beforeDevCommand` path |
| `--port N` / `--engine-port N` | move the UI (1420) or the engine (8765) |
| `--bind ADDR` | interface to listen on (default `127.0.0.1`) |
| `--system` | use the current interpreter instead of `backend/.venv` (container) |
| `--rebuild` | force a Docker image rebuild |
| `--yes` | accept the setup prompts |

### C. UI only (browser)

```bash
python scripts/localshelf.py --ui-only        # http://127.0.0.1:1420
```

With the engine on port 8765 the UI finds it by default. To point elsewhere, use
`http://127.0.0.1:1420/?api=http://127.0.0.1:9000`. Native file/directory
dialogs are unavailable here, so views fall back to typed paths.

When the engine is not reachable the shell shows a banner above the stage with
the commands to start it (`START.cmd`, or
`python backend/server.py --port 8765` when the UI is already up) and a
**Retry** button, instead of only retrying silently.

### D. Whole desktop app (normal development)

```bash
cargo tauri dev        # once: cargo install tauri-cli --locked --version ^2
```

Tauri runs `python scripts/localshelf.py --ui-only` as `beforeDevCommand`, opens
the window, and the Rust `setup()` hook spawns
`backend/.venv/Scripts/python.exe server.py`. The webview gets the port from
`get_api_base`. Native dialogs work. This is the mode to use when touching Rust
or testing drag-drop.

### E. Docker

```bash
python scripts/localshelf.py --mode docker    # or START.cmd → 2
```

That is `docker compose build` (first run only, or with `--rebuild`) followed by
`docker compose up`, with `docker compose down` on Ctrl+C. The compose file
publishes both ports on the loopback interface only — `127.0.0.1:1420` for the UI
and `127.0.0.1:8765` for the engine — and mounts the `localshelf-data` volume at
`/data`, which `LOCALSHELF_ROOT` makes the storage root. The image is
`python:3.13-slim` (3.13, because onnxruntime and fastembed publish no 3.14
wheels), installs `backend/requirements.txt` at build time, runs as an
unprivileged user and never writes into the image. `LOCALSHELF_MOCK=1` in the
environment gives mock tokens.

Docker Desktop has to be running: when the daemon does not answer, the launcher
says exactly that and exits instead of printing a compose stack trace.

## Building the engine bundle

```bash
powershell -NoProfile -ExecutionPolicy Bypass -File backend/build_sidecar.ps1
# PACKAGE.cmd runs exactly this before every installer build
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
PACKAGE.cmd                                # asks for the version, then builds both
cargo tauri build --debug --bundles nsis   # debug, much faster, no version prompt
```

`PACKAGE.cmd` / `PACKAGE.sh` (`scripts/package.py`) prints the current version
and the recommended next one (`1.0.0 → 1.0.1`, a patch bump), accepts Enter or
any `N.N.N` you type, and stamps the result into all three places that report it:
`src-tauri/tauri.conf.json` (the source of truth), `src-tauri/Cargo.toml` and
`APP_VERSION` in `backend/config_manager.py`. Then it rebuilds the engine bundle
(`--skip-engine` reuses `backend/dist`) and runs `cargo tauri build`. If the Tauri
CLI is missing it offers the one-time
`cargo install tauri-cli --locked --version ^2`. Non-interactive equivalents:
`--yes` (take the recommendation) and `--version 1.2.0`.

| | Debug | Release |
| --- | --- | --- |
| Rust profile | unoptimised | `opt-level="s"`, LTO, strip |
| Installer path | `src-tauri/target/debug/bundle/nsis/` | `src-tauri/target/release/bundle/nsis/` |
| Approx. build time | several minutes | longer (LTO + single codegen unit) |
| Measured installer | **129.5 MiB** (`LocalShelf_1.0.0_x64-setup.exe`) | **188.3 MiB** (197,404,813 bytes) |

The installer is large because it contains the Python runtime, ONNX Runtime,
pandas/NumPy, DuckDB, PyMuPDF, the 63 MiB embedder and — since Scan & Import —
the 32 MiB OCR weights plus `opencv-python-headless` - which is why the release
build measures 188.3 MiB against the 129.5 MiB debug figure from before Scan &
Import. That is the price of shipping an offline engine with no installer-time
downloads. If you need the old size back, dropping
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
| `LOCALSHELF_ROOT` | `config_manager` | force the storage root (the container sets `/data`) |
| `LOCALSHELF_EMBEDDER_DIR` | `rag_engine` | override the bundled weights directory |
| `LOCALSHELF_MOCK` | `scripts/localshelf.py` | `1` = `--mock-llm` (also passed into the container) |
| `LOCALSHELF_PORT` / `PORT` | `scripts/localshelf.py` | UI port when `--port` is not given (default 1420) |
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

### The launcher binds the wrong port

Some shells export `PORT=0`. `scripts/localshelf.py` falls back to 1420 there and
fails loudly when 1420 or 8765 is already taken. Pick another port with
`--port N` / `--engine-port N` (the UI follows the engine port only when you
pass `?api=`).

## Clean rebuild

```bash
# engine
rm -rf backend/build backend/dist backend/*.spec
powershell -NoProfile -ExecutionPolicy Bypass -File backend/build_sidecar.ps1

# shell + installer
rm -rf src-tauri/target          # expensive: full Rust rebuild
PACKAGE.cmd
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

On this machine `PACKAGE.cmd` (as `python scripts/package.py --version 1.0.0
--yes`) rebuilt the engine bundle and produced the release installer:
`src-tauri/target/release/bundle/nsis/LocalShelf_1.0.0_x64-setup.exe`, 197,404,813
bytes. It has **not been installed or launched**, so the installed-layout
resource path is still inferred from `tauri.conf.json` and `lib.rs` rather than
exercised. Details: [10](10-testing-and-verification.md).
