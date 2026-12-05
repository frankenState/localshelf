# 05 — Models

This is the chapter to read if you want LocalShelf to actually answer questions.
Indexing, browsing and SQL work without a model; **chat does not**.

LocalShelf runs GGUF models. A `.gguf` file is a single-file, quantised
language model produced for `llama.cpp`: weights plus tokenizer plus metadata,
no Python, no PyTorch, no separate config tree.

```
.gguf file ──▶ llama.cpp (CPU) ──▶ tokens ──▶ SSE ──▶ chat bubble
     ▲
     └── you download it once; LocalShelf never fetches anything
```

## The one thing to understand first

**LocalShelf has no model downloader, by design.** There is no "browse models"
button, no Hugging Face token field, and no model URL that the app will fetch.
The engine only ever opens a path you gave it. That is what keeps the offline
promise honest: the app has no code path that could contact a model host.

You therefore obtain the file in one of three ways:

| Route | When to use it | Where the file ends up |
| --- | --- | --- |
| Browser download | simplest; one file, one click | your Downloads folder, then you move it |
| Hugging Face CLI | repeatable, resumable, scriptable | wherever `--local-dir` points |
| Ollama | you already run Ollama and want its model store | Ollama's own store (never copied) |

## What to download

### Recommended: a 3B instruct model, Q4_K_M

For the target machine (i5-8th-gen, 16 GB, no GPU), a 3-billion-parameter model
at `Q4_K_M` is the sweet spot: fast enough to feel interactive on 4 CPU threads,
small enough to leave the machine usable, and good enough at following the
"answer only from this context" instruction.

| Model | Repo | File | Size | Licence |
| --- | --- | --- | --- | --- |
| Qwen 2.5 3B Instruct | [`Qwen/Qwen2.5-3B-Instruct-GGUF`](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF) | `qwen2.5-3b-instruct-q4_k_m.gguf` | ~1.9 GB | Qwen licence — check the card |
| Qwen 2.5 3B Instruct (alt quantiser) | [`bartowski/Qwen2.5-3B-Instruct-GGUF`](https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF) | `Qwen2.5-3B-Instruct-Q4_K_M.gguf` | 1.93 GB | inherits Qwen licence |
| Llama 3.2 3B Instruct | [`bartowski/Llama-3.2-3B-Instruct-GGUF`](https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF) | `Llama-3.2-3B-Instruct-Q4_K_M.gguf` | 2.02 GB | Llama 3.2 Community Licence |
| Llama 3.2 3B Instruct (alt) | [`unsloth/Llama-3.2-3B-Instruct-GGUF`](https://huggingface.co/unsloth/Llama-3.2-3B-Instruct-GGUF) | `Llama-3.2-3B-Instruct-Q4_K_M.gguf` | 2.02 GB | Llama 3.2 Community Licence |

Either family works with the app; Qwen 2.5 is multilingual and tends to follow
formatting instructions (like "cite as [1]") a little more literally, which
suits the citation prompt. Llama 3.2 is similarly capable in English.

Filenames vary slightly between uploaders (case, prefix, shard suffixes). What
matters is `.gguf` at the end and `Q4_K_M` in the name.

### Quantisation, sizes and what they cost you

For the same 3B model:

| Quant | Approx. file | Approx. RAM with 4k context | Quality |
| --- | --- | --- | --- |
| `Q3_K_M` | 1.6 GB | ~2.0 GB | noticeably degraded reasoning; only for very tight RAM |
| `Q4_K_S` | 1.8 GB | ~2.2 GB | slightly below Q4_K_M |
| **`Q4_K_M`** | **1.9–2.0 GB** | **~2.3 GB** | **default recommendation** |
| `Q5_K_M` | 2.2 GB | ~2.7 GB | small quality gain, slower |
| `Q6_K` | 2.6 GB | ~3.1 GB | marginal gain over Q5 on a 3B |
| `Q8_0` | 3.3 GB | ~4.0 GB | effectively lossless; not worth the RAM here |
| `F16` | 6.2 GB | ~7.5 GB | beyond this machine's budget |

The app's own estimate is `file size × 1.18 + 420 MB`, which covers the KV cache
for 4k context and the runtime overhead. It is shown next to every model in
*Models & Hardware* as `~N GB RAM`.

For 7B–8B models, expect ~4.1–4.4 GB files at Q4_K_M and ~5 GB RAM; still
workable on 16 GB, roughly half the speed of a 3B.

### Anything else?

- Any `.gguf` produced for llama.cpp should load: Mistral, Phi-3, Gemma 2,
  DeepSeek-R1-Distill, etc.
- **Instruction-tuned** models are strongly preferred; base models tend to
  continue text instead of answering.
- Multi-part (sharded) GGUFs (`…-00001-of-00002.gguf`) are **not** supported by
  the importer — it wants a single file.
- Vision (mmproj), embedding-only and MTP GGUFs are not useful here.
- `.safetensors`, `.bin`, `.pt`, GGML `.bin` (pre-GGUF) and Ollama blobs are not
  loadable.

## Route 1 — download in a browser

1. Open the repo page, e.g.
   <https://huggingface.co/bartowski/Qwen2.5-3B-Instruct-GGUF>.
2. Go to **Files and versions**.
3. Click the `Q4_K_M` `.gguf` file, then the download icon (or the direct
   `resolve/main/…` link).
4. Wait for ~2 GB. No account is needed for these public repos; gated repos
   (some Llama uploads) ask you to accept a licence first.
5. Move the file somewhere permanent — `D:\models\` is a good choice — not your
   Downloads folder, because that folder gets cleaned.

A single file is all you need. There is no config, tokenizer or folder to keep
alongside it.

## Route 2 — Hugging Face CLI (resumable)

Requires Python and `pip install -U "huggingface_hub[cli]"`. Downloading is a
one-time step on an internet-connected machine; the model itself then works
offline.

```bash
# current CLI
hf download Qwen/Qwen2.5-3B-Instruct-GGUF \
  --include "*Q4_K_M*.gguf" \
  --local-dir "D:/models"

# older CLI (same flags, different command name)
huggingface-cli download Qwen/Qwen2.5-3B-Instruct-GGUF \
  --include "*Q4_K_M*.gguf" \
  --local-dir "D:/models"
```

`--include` keeps the download to the one quant you want; without it you would
pull every quantisation in the repo (tens of GB). Interrupted transfers resume
on the next run.

If you are preparing a machine that will never see a network, do this on another
machine and copy the file over USB. Nothing else is needed — the embedder is
already inside the installer.

## Route 3 — Ollama (no GGUF handling at all)

If Ollama is installed and running, LocalShelf can use it as the inference
backend and skip GGUF files entirely.

```bash
ollama pull qwen2.5:3b-instruct-q4_K_M
ollama serve          # usually already running as a tray service
```

The engine probes `http://127.0.0.1:11434/api/tags` with a 0.6 s timeout on every
status check, and *Models & Hardware* shows **Ollama fallback: available** when
it answers. Chat then streams from `/api/chat`.

Details and trade-offs:

- The default model name is `qwen2.5:3b-instruct-q4_K_M`. Override it by adding
  `"ollama_model": "llama3.2:3b"` to `config.json` — this key is not exposed in
  the UI and cannot be set through `POST /settings`.
- The URL is configurable with `ollama_url` (same caveat: edit `config.json`).
- Ollama is only used when **no** llama.cpp model is loaded. It is a fallback,
  not a parallel option.
- Ollama's models live in Ollama's store, not in `<STORAGE_ROOT>\models`; that
  is the one exception to "everything in the storage root". It is still local and
  still offline after the pull.
- Ollama's own server does listen on `127.0.0.1:11434`, so the "loopback only"
  property holds.

## Importing the file into LocalShelf

Two ways, same result: the file is known to the app and can be loaded.

### The UI (normal path)

1. Open **Models & Hardware** (`#models`).
2. Press **Import .gguf**.
   - In the installed app the native file dialog opens, filtered to `gguf`. Pick
     the file. It is imported immediately in **link** mode.
   - In a browser tab the dialog is unavailable; a small card appears instead.
     Paste the absolute path, then press **Link** or **Copy in**.
3. The model appears in **Installed models** with its size and estimated RAM
   and is loaded into RAM right away. A 9B model takes about a minute to load;
   the toast says so and then reports either "loaded - chat is ready" or the
   reason loading failed.
4. If you removed it from memory with **Unload & free RAM**, press **Load** on
   its row to bring it back.

`Link` vs `Copy in`:

| | Link | Copy in |
| --- | --- | --- |
| File location | stays where it is | copied into `<STORAGE_ROOT>\models` |
| Disk cost | none | a second full copy |
| Remembered in | `config.json` → `linked_models` | the `models\` folder scan |
| Best when | the model lives on a big drive, or is shared with llama.cpp/Ollama | the storage root is what you back up or move |
| If you later move the file | the row breaks until re-imported | unaffected |

Both modes reject anything that is not an existing `.gguf` with
`Choose an existing .gguf file.`

Note that **dragging a file onto the window is for documents, not models.** The
drag-drop handler feeds *Knowledge Base*; a dropped `.gguf` there is rejected as
an unsupported type. Use the import card.

### The API (scripts, automation)

```bash
# 1. tell the engine about the file (link mode)
curl -s -X POST http://127.0.0.1:8765/models/import \
  -H "Content-Type: application/json" \
  -d '{"path":"D:\\models\\Qwen2.5-3B-Instruct-Q4_K_M.gguf","mode":"link"}'

# or copy it into the storage root
curl -s -X POST http://127.0.0.1:8765/models/import \
  -H "Content-Type: application/json" \
  -d '{"path":"D:\\models\\Qwen2.5-3B-Instruct-Q4_K_M.gguf","mode":"copy"}'

# 2. load it (this is what allocates RAM)
curl -s -X POST http://127.0.0.1:8765/models/load \
  -H "Content-Type: application/json" \
  -d '{"path":"D:\\models\\Qwen2.5-3B-Instruct-Q4_K_M.gguf"}'

# 3. confirm
curl -s http://127.0.0.1:8765/system/health

# 4. free the RAM again
curl -s -X POST http://127.0.0.1:8765/models/unload
```

*Models & Hardware* loads a model as part of the import, and the **Load**
button does the same for any row. Loading writes `model_path` into
`config.json`, so the app remembers your choice across restarts — but it does
**not** auto-load on startup. After a restart, press **Load** once. That is
intentional: an app that grabs 2.3 GB the moment it opens is unwelcome on a
shared machine.

## What loading actually does

`POST /models/load` calls `llama_cpp.Llama(...)` with:

| Parameter | Value | Source |
| --- | --- | --- |
| `model_path` | your file | the request |
| `n_ctx` | 4096 (default) | `config.n_ctx` |
| `n_threads` | 4 (default) | `config.n_threads` |
| `n_batch` | 256 | fixed |
| `n_gpu_layers` | 0 | fixed — CPU only |
| `use_mlock` | false | fixed |
| `verbose` | false | fixed |

Consequences worth knowing:

- Loading reads ~2 GB from disk; the first load after a reboot takes noticeably
  longer than later ones (Windows file cache).
- Context size is allocated at load time. Changing `n_ctx` in *Models & Hardware*
  and saving **unloads the model** (`POST /settings` calls `llm.unload()` when
  `n_ctx` changes). Reload to apply.
- `n_threads` is not exposed in the UI; set it in `config.json` and reload.
  On a 4-core/8-thread i5, `4`–`6` is the useful range.
- Unloading closes the context, drops the object and calls `gc.collect()`. RSS
  on the engine drops back within a second or two.

## Confirming it worked

- **Chat**: the empty state changes from "No model selected yet" to "Ask your
  shelf", and the first reply streams token by token.
- **Sidebar pill**: `Offline ready — <file name> · llama_cpp`.
- **Models & Hardware → Engine**: backend `llama_cpp`, active model name,
  **Unload & free RAM** releases it.
- **Gauges**: *Engine process* RSS jumps by roughly the model size plus 20 %.

`GET /system/health` is the machine-readable version:

```json
{
  "ok": true,
  "version": "1.0.0",
  "root": "C:\\LocalShelf",
  "root_fallback": false,
  "engine": "llama_cpp",
  "model": "Qwen2.5-3B-Instruct-Q4_K_M.gguf",
  "has_model": true
}
```

## Verifying the file before loading

Cheap checks that catch most bad downloads:

1. **Size** — compare with the repo's file size (e.g. 1.93 GB). A file of a few
   hundred megabytes is an HTML error page or a partial download.
2. **Magic bytes** — a GGUF file starts with `GGUF`:

   ```bash
   head -c 4 "D:/models/Qwen2.5-3B-Instruct-Q4_K_M.gguf"; echo
   # GGUF
   ```

3. **Checksum** — if the repo lists a SHA256, compare:

   ```powershell
   Get-FileHash "D:\models\Qwen2.5-3B-Instruct-Q4_K_M.gguf" -Algorithm SHA256
   ```

4. **Extension** — must be `.gguf`, lowercase or uppercase is fine; the engine
   lowercases before comparing.

## Troubleshooting model problems

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Choose an existing .gguf file.` | wrong path, or not `.gguf` | check the path; `dir` it |
| `Only .gguf model files can be loaded.` | you linked a `.bin`/`.safetensors` | convert to GGUF or pick another file |
| `llama-cpp-python is not installed in this build…` | this Python build has no llama.cpp wheel | install the CPU wheel (see [09](09-build-and-run.md)) or use Ollama |
| Load succeeds, first answer is very slow | model being read from disk into RAM | wait; subsequent turns are faster |
| Answer quality is poor / it ignores the context | model too small, or a base (non-instruct) model | use a 3B+ instruct model at Q4_K_M or better |
| `No inference engine is ready…` | no model imported/loaded and no Ollama | import a model, press **Load**, start Ollama, or run `--mock-llm` |
| Engine dies during load | not enough free RAM for `n_ctx` | lower `n_ctx` to 2048, close other apps, retry |
| Model row missing after restart | it was a *linked* file that moved | re-import the new path |
| Chroma/vector errors are irrelevant here | — | LocalShelf does not use Chroma |

Memory pressure maths: a 3B Q4_K_M at 4k context plus the engine plus the
embedder is ~2.6–3.2 GB total. At 8k context add roughly 0.3–0.5 GB. If Windows
starts swapping, answers become seconds-per-token rather than tokens-per-second.

## Licensing and redistribution

LocalShelf ships **no** language model. The installer contains only the
`bge-small-en-v1.5` ONNX embedder (MIT, see its `MANIFEST.md`), because indexing
cannot work without it. Every GGUF you use is your own download, under its own
licence:

- **Qwen 2.5** — the Qwen licence (`qwen-research` tag on the GGUF repos); read
  the model card before commercial redistribution.
- **Llama 3.2** — the Llama 3.2 Community Licence, which includes an acceptable
  use policy and a 700-million-monthly-active-user clause.
- **Mistral / Gemma / Phi** — Apache-2.0 or their own community licences,
  depending on the release.

Running a model locally for your own use is the ordinary case these licences
allow. Bundling a model into an installer you hand to other people is a
different act — check the licence first. That is one reason LocalShelf keeps
models out of the installer.

## Cost and performance expectations

On the target CPU with a 3B Q4_K_M at 4 threads, expect roughly:

- ~15–30 tokens/second generation (highly machine-dependent),
- a 200-word answer in 8–20 seconds,
- retrieval + prompt assembly under 100 ms on a few thousand chunks.

On this development machine those numbers were **not** measured: no `.gguf` was
available. The UI gauges and `/system/stats` will report real RSS, CPU and thread
counts as soon as you load a model, so you can check your own numbers directly.
