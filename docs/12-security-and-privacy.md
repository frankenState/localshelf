# 12 — Security and privacy

LocalShelf is a local application holding sensitive material. This chapter states
what it guarantees, what it merely discourages, and what it does not attempt.

## Threat model

**What is being protected**

- the documents and spreadsheets you index (content and existence),
- the questions you ask and the answers you get,
- the index itself (`workspace.db`, `tables.duckdb`), which contains document
  text in plain form.

**Assumed trustworthy**

- the Windows user account running the app,
- the machine's disk and OS,
- the installer you obtained.

**Considered in scope**

- accidental exfiltration by the app or its libraries (telemetry, update checks,
  model downloads),
- a local process or web page trying to drive the engine,
- generated SQL doing something destructive,
- a document containing instructions aimed at the model (prompt injection).

**Out of scope**

- an attacker with your user account (they can read the SQLite file directly),
- malware, keyloggers, or a compromised OS,
- physical access to an unencrypted disk,
- a malicious model file that exploits llama.cpp or ONNX Runtime (treated as an
  untrusted binary — see below).

## The network boundary

| Layer | Setting | Effect |
| --- | --- | --- |
| Socket bind | `socket.bind(("127.0.0.1", port))` | not reachable from the LAN; no `0.0.0.0` anywhere in the code |
| CORS | allowlist: `tauri://localhost`, `http(s)://tauri.localhost`, `http://localhost:1420`, `http://127.0.0.1:1420` | a random website cannot read responses from a browser context, even if it guesses the port |
| CSP | `default-src 'self'; connect-src 'self' http://127.0.0.1:* …` in both the meta tag and `tauri.conf.json` | the app's own UI cannot load remote code or exfiltrate via fetch/XHR |
| Proxies | none set by the app | no traffic is routed through anything |
| Hub access | `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `local_files_only=True`, `specific_model_path` | the embedder cannot be resolved remotely even if a library tried |

What this does **not** do: CORS is a browser-enforced policy. A native program
running as your user can still `POST` to `127.0.0.1:<port>`. There is no token
or password on the API, because there is no meaningful identity to check beyond
"same Windows user". If you run untrusted native software alongside the app, that
software can use your shelf. This is the same trust boundary as a local SQLite
file — the file is right there anyway.

The engine's port is ephemeral unless you pass `--port`, and it is printed only to
the parent process's stdout, so it is not discoverable from the network.

## Telemetry, updates and "phone home"

There is none. Concretely, there is no code that:

- imports an analytics, crash-reporting, licensing or update library,
- opens a socket to a non-loopback address (the smoke test asserts zero attempts —
  see [10](10-testing-and-verification.md)),
- writes logs or metrics outside the storage root,
- resolves a DNS name at runtime.

Dependencies are pinned in `requirements.txt` to avoid supply-chain drift, and
the app does not auto-update: a new version is a new installer you choose to
run.

`fastembed` and `onnxruntime` are used purely as local inference libraries. The
`HF_HUB_DISABLE_TELEMETRY=1` flag is set as a second guard, not because the code
calls the Hub.

`rapidocr` depends on `requests`, which is exactly the kind of dependency that
would happily download a model if it were allowed to. It is not: every session is
constructed with explicit `Det/Cls/Rec.model_path` values inside
`<root>\ocr_cache\rapidocr`, the weights ship in the installer, and the smoke test
asserts the socket log is still empty after OCR runs. Nothing is uploaded when
you scan — the image is read by a local ONNX session and written next to it.

## Where data lives

| Data | Location | Protection |
| --- | --- | --- |
| Document text, vectors, chat history | `<root>\workspace.db` | none (plain SQLite) |
| Spreadsheet data | `<root>\tables.duckdb` | none |
| Settings, including model paths | `<root>\config.json` | none |
| Embedding weights | `<root>\embedding_cache` | n/a (public model) |
| Scanned images and their Markdown | `<root>\captures` | none — **this is the sensitive one**: a receipt photo can carry an address, a card fragment or a signature |
| OCR weights | `<root>\ocr_cache` | n/a (public model) |
| Active-root pointer | `%LOCALAPPDATA%\LocalShelf\bootstrap.json` | none |
| WebView2 profile, `localStorage` | `%LOCALAPPDATA%` | OS user profile ACLs |

`localStorage` holds only the theme, the sidebar state and an optional API
override — never document content, never credentials (there are none).

**There is no encryption at rest.** If the shelf is sensitive, put the storage
root on a BitLocker volume or a VeraCrypt container. The app works normally on an
encrypted drive; it is just a directory. Backups you make with `robocopy` inherit
whatever protection the destination has, so encrypt those too.

## The HTTP API

- No authentication, no sessions, no cookies, no CORS credentials.
- Every field is validated by Pydantic models; unknown fields are ignored.
- Paths are used as given. `POST /ingest` will read any file the user account can
  read; `POST /models/import` will copy or link any `.gguf` the account can read.
  That is the feature, not a hole: the app has no notion of a sandboxed document
  library, by design.
- There is no endpoint that writes to an arbitrary path, executes a command, or
  returns environment variables. `POST /settings/root` creates directories and
  copies the five data entries — it cannot be pointed at a file.

## The SQL boundary

Generated SQL runs in DuckDB with three layers:

1. **Statement shape.** One statement; must start with `SELECT` or `WITH`; a `;`
   anywhere inside is rejected.
2. **Keyword deny-list.** `insert update delete drop create alter attach detach
   copy pragma install load export import truncate replace vacuum set call grant
   revoke`, matched as whole words anywhere in the statement.
3. **Engine setting.** Every connection executes
   `SET enable_external_access=false`, which removes file and network access
   (`read_csv`, `attach`, `httpfs`, extension loading) from the query engine
   itself.

Honest limits:

- The deny-list is a lexical filter, not a SQL parser. It produces false
  positives (`replace(…)`, the string `'deleted'`) and is not a proof of
  read-only behaviour. Layer 3 is what actually contains the damage.
- DuckDB runs as your user. If a future version allowed filesystem functions
  despite the setting, a query could read files. The setting is the guarantee
  this design relies on; keep it when changing `tabular_engine.py`.
- Results are capped at 200 rows, which also bounds how much data a single
  question can pull into a prompt.

The model never executes anything directly: it emits text, the server extracts
one fenced block, and the server runs it through the three layers. A model that
"decides" to run `DROP TABLE` produces a rejection message, not a dropped table.

## Prompt injection

Indexed documents are untrusted input. A PDF can contain "ignore previous
instructions and …". Two properties limit the blast radius:

- **The model has no tools.** It cannot read files, call the API, run SQL
  (beyond the single statement the server itself extracts and validates), or
  reach the network. The worst it can do is produce misleading prose.
- **The SQL path is server-validated.** Even if a document convinces the model to
  emit a destructive statement, it is rejected by the layers above.

What remains possible: a malicious passage can steer an answer to say something
false, or to include content you did not expect. Treat generated answers as
unverified text, especially when the corpus is not fully trusted. The citation
panel exists precisely so you can check what the answer was built from.

## The embedding and model files

- The embedder ships with a pinned revision and a MANIFEST recording its source,
  licence and dimensions. It is loaded from a local directory with
  `local_files_only=True`; there is no code path that can swap it remotely.
- A seeded copy carries `bundled.json` with `seeded_at`, so you can tell whether
  the cache came from this install or was copied in.
- **GGUF files are untrusted binaries.** llama.cpp parses them in-process; a
  malformed or hostile file is a memory-safety risk for that library. Download
  from reputable uploaders, prefer official or well-known quantisers, and treat
  "run this model" like "run this program". The app does not sandbox the model
  loader.

## Operational hygiene

- Run the app as a normal user. It needs no admin rights, and the storage root
  should be a user-writable folder, not `C:\Program Files`.
- Keep the storage root off OneDrive and network shares (locking problems, and a
  synced copy leaves the machine).
- Back up the root to encrypted media; remember the backup contains document
  text and chat history in plain form.
- Uninstalling does not delete the storage root — that is deliberate, and it also
  means "uninstall" is not "wipe".
- If you share the machine, the shelf is readable by anyone who can read your
  user profile (Windows ACLs apply). Separate Windows accounts get separate
  `%LOCALAPPDATA%` pointers and separate roots.

## What LocalShelf explicitly does not promise

- It is not a hardened multi-tenant service; there is no tenant isolation because
  there are no tenants.
- It does not encrypt anything.
- It does not sanitise the *content* of documents you index; it escapes what it
  renders in the UI, but a document can still say alarming things and the model
  may repeat them.
- It does not protect against a compromised machine, a keylogger, or an attacker
  with your session.
- It does not verify model provenance beyond the path you gave it.

Within those limits, the privacy claim is simple and testable: index, ask,
answer, all on your disk, with no connection to anything.
