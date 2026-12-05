"""LocalShelf engine — FastAPI server bound to loopback only.

Run modes:
  python server.py                       # real inference (GGUF or Ollama)
  python server.py --mock-llm            # deterministic streaming, no model
  python server.py --port 8765           # fixed port for frontend dev

The process prints one JSON line with the bound port on stdout so the Tauri
shell can discover it, then serves until SIGTERM / stdin EOF.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from config_manager import APP_VERSION, config, get_conn
from llm_client import LlmError, estimate_model_ram, llm
from ocr_engine import MAX_UPLOAD_BYTES, OcrUnavailable, ocr
from rag_engine import DOC_KINDS, EmbeddingUnavailable, rag
from tabular_engine import TABLE_KINDS, QueryRejected, tabular

ALLOWED_ORIGINS = [
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
    "http://localhost:1420",
    "http://127.0.0.1:1420",
]

app = FastAPI(title="LocalShelf Engine", version=APP_VERSION)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------- payloads
class IngestBody(BaseModel):
    paths: list[str] = []


class ChatBody(BaseModel):
    message: str
    session_id: str | None = None
    mode: str = "auto"
    temperature: float | None = None


class SettingsBody(BaseModel):
    patch: dict[str, Any]


class RootBody(BaseModel):
    path: str
    copy_data: bool = True


class ModelBody(BaseModel):
    path: str
    mode: str = "link"


class SessionBody(BaseModel):
    title: str | None = None


class QueryBody(BaseModel):
    sql: str


class OcrCommitBody(BaseModel):
    capture_id: str
    markdown: str
    confidence: float | None = None


# ----------------------------------------------------------------------- health
@app.get("/system/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "version": APP_VERSION,
        "root": str(config.root),
        "root_fallback": config.fallback_used,
        "engine": llm.status["engine"],
        "model": llm.status["model"],
        "has_model": bool(config.config.get("model_path")),
    }


@app.get("/system/stats")
def stats() -> dict[str, Any]:
    import psutil

    memory = psutil.virtual_memory()
    process = psutil.Process()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.15),
        "cpu_count": psutil.cpu_count(logical=False) or 4,
        "ram_used_gb": round((memory.total - memory.available) / 1024**3, 2),
        "ram_total_gb": round(memory.total / 1024**3, 2),
        "app_ram_mb": round(process.memory_info().rss / 1024**2, 0),
        "threads": process.num_threads(),
        "model": llm.status,
        "rag": rag.stats(),
        "root": str(config.root),
    }


# --------------------------------------------------------------------- settings
@app.get("/settings")
def get_settings() -> dict[str, Any]:
    return {"config": config.config, "root": str(config.root)}


@app.post("/settings")
def post_settings(body: SettingsBody) -> dict[str, Any]:
    if "n_ctx" in body.patch:
        body.patch["n_ctx"] = max(512, min(int(body.patch["n_ctx"]), 32768))
    updated = config.update(body.patch)
    if llm.status["loaded"] and "n_ctx" in body.patch:
        llm.unload()
    return {"config": updated}


@app.post("/settings/root")
def set_root(body: RootBody) -> dict[str, Any]:
    if Path(body.path).resolve() == config.root.resolve():
        return {"storage_root": str(config.root), "copied": [], "unchanged": True}
    try:
        result = config.migrate_root(body.path, copy=body.copy_data)
    except PermissionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface the reason to the UI
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    # New root: drop the loaded models too, so they are re-seeded there.
    rag.reset()
    ocr.reset()
    return result


# ------------------------------------------------------------------------ files
@app.get("/files")
def list_files() -> dict[str, Any]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM files ORDER BY added_at DESC").fetchall()
    finally:
        conn.close()
    files = []
    for row in rows:
        meta = json.loads(row["meta_json"]) if row["meta_json"] else None
        files.append(
            {
                "id": row["id"],
                "path": row["path"],
                "name": row["name"],
                "kind": row["kind"],
                "size": row["size"],
                "status": row["status"],
                "units": row["chunks"],
                "error": row["error"],
                "meta": meta,
                "added_at": row["added_at"],
            }
        )
    return {"files": files, "supported": sorted(DOC_KINDS | TABLE_KINDS)}


@app.post("/ingest")
def ingest(body: IngestBody) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for raw in body.paths:
        path = Path(raw)
        suffix = path.suffix.lower()
        try:
            if suffix in DOC_KINDS:
                results.append({"path": raw, "ok": True, **rag.ingest(raw)})
            elif suffix in TABLE_KINDS:
                results.append({"path": raw, "ok": True, **tabular.ingest(raw)})
            else:
                results.append(
                    {"path": raw, "ok": False, "error": f"Unsupported type {suffix}"}
                )
        except EmbeddingUnavailable as exc:
            results.append({"path": raw, "ok": False, "error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - per-file failure isolation
            results.append({"path": raw, "ok": False, "error": str(exc)})
    return {"results": results}


@app.delete("/files/{file_id}")
def delete_file(file_id: str) -> dict[str, Any]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM files WHERE id = ?", (file_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="File not indexed.")
        meta = json.loads(row["meta_json"]) if row["meta_json"] else []
        if row["kind"] == "table":
            for entry in meta or []:
                tabular.drop_table(entry["table"])
        conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
        conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
        conn.commit()
    finally:
        conn.close()
    rag._matrix = None
    return {"deleted": file_id}


# ------------------------------------------------------------------ scan & import
@app.get("/ocr/status")
def ocr_status() -> dict[str, Any]:
    return ocr.status()


@app.post("/ocr/extract")
async def ocr_extract(request: Request) -> dict[str, Any]:
    """OCR one image and return an editable Markdown draft. Nothing is indexed."""
    if not config.config.get("ocr_enabled", True):
        raise HTTPException(
            status_code=400, detail="Scan & Import is turned off in Settings."
        )

    content_type = (request.headers.get("content-type") or "").lower()
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(
                status_code=400, detail="Attach the image as the 'file' field."
            )
        data = await upload.read()
        name = Path(getattr(upload, "filename", "") or "capture.png").name
    else:
        try:
            payload = await request.json()
        except Exception as exc:  # noqa: BLE001 - malformed body is a client error
            raise HTTPException(
                status_code=400,
                detail='Send multipart form-data with a \'file\' field, or JSON {"path": ...}.',
            ) from exc
        raw = str((payload or {}).get("path") or "").strip()
        if not raw:
            raise HTTPException(
                status_code=400, detail='JSON body needs a "path" string.'
            )
        source = Path(raw).expanduser()
        if not source.is_file():
            raise HTTPException(status_code=400, detail=f"No file at '{raw}'.")
        if source.stat().st_size > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"'{source.name}' is larger than {MAX_UPLOAD_BYTES // 1024**2} MB.",
            )
        data = source.read_bytes()
        name = source.name

    try:
        return ocr.extract(data, name)
    except OcrUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - surface the reason to the UI
        raise HTTPException(
            status_code=500, detail=f"{type(exc).__name__}: {exc}"
        ) from exc


@app.post("/ocr/commit")
def ocr_commit(body: OcrCommitBody) -> dict[str, Any]:
    """Write the reviewed Markdown, index it, and tag the file as an OCR capture."""
    try:
        image = ocr.capture_path(body.capture_id)
        if image is None:
            raise HTTPException(
                status_code=404,
                detail="That capture is no longer on disk. Extract the image again.",
            )
        markdown_path = ocr.write_markdown(body.capture_id, body.markdown)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        result = rag.ingest(str(markdown_path))
    except EmbeddingUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    meta = {
        "source": "ocr",
        "image": image.name,
        "capture_id": body.capture_id,
    }
    if body.confidence is not None:
        meta["confidence"] = round(float(body.confidence), 3)
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE files SET meta_json = ? WHERE path = ?",
            (json.dumps(meta), str(markdown_path)),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        **result,
        "markdown": str(markdown_path),
        "image": str(image),
        "meta": meta,
    }


# ----------------------------------------------------------------------- tables
@app.get("/tables")
def list_tables() -> dict[str, Any]:
    return {"tables": tabular.list_tables()}


@app.post("/tables/query")
def run_query(body: QueryBody) -> dict[str, Any]:
    try:
        return tabular.run_query(body.sql)
    except QueryRejected as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ----------------------------------------------------------------------- models
def _scan_models() -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidates: list[Path] = []
    # A .gguf dropped straight into the storage root (for example D:\models
    # when that folder is the root) is a common "point the app at my models"
    # move, so the root is part of the shelf too.
    if config.root.exists():
        candidates.extend(sorted(config.root.glob("*.gguf")))
    if config.models_dir.exists():
        candidates.extend(sorted(config.models_dir.glob("*.gguf")))
    for linked in config.config.get("linked_models", []) or []:
        candidates.append(Path(linked))

    active = str(config.config.get("model_path") or "")
    for path in candidates:
        key = str(path.resolve()).lower()
        if key in seen or not path.exists() or path.suffix.lower() != ".gguf":
            continue
        seen.add(key)
        found.append(
            {
                "name": path.name,
                "path": str(path),
                "size_gb": round(path.stat().st_size / 1024**3, 2),
                "est_ram_gb": round(estimate_model_ram(path) / 1024, 2),
                "location": "library"
                if config.models_dir in path.parents
                else "shelf root"
                if path.parent == config.root
                else "linked",
                "active": str(path) == active,
            }
        )
    return found


@app.get("/models")
def list_models() -> dict[str, Any]:
    return {
        "models": _scan_models(),
        "status": llm.status,
        "models_dir": str(config.models_dir),
        "config": {
            k: config.config[k]
            for k in ("n_ctx", "n_threads", "temperature", "top_k", "max_tokens")
        },
    }


@app.post("/models/import")
def import_model(body: ModelBody) -> dict[str, Any]:
    source = Path(body.path)
    if not source.exists() or source.suffix.lower() != ".gguf":
        raise HTTPException(status_code=400, detail="Choose an existing .gguf file.")
    if body.mode == "copy":
        import shutil

        target = config.models_dir / source.name
        if source.resolve() != target.resolve():
            shutil.copy2(source, target)
        chosen = target
    else:
        chosen = source
        linked = list(config.config.get("linked_models", []) or [])
        if str(chosen) not in linked:
            linked.append(str(chosen))
            config.update({"linked_models": linked})
    return {"path": str(chosen), "mode": body.mode, "models": _scan_models()}


@app.post("/models/load")
def load_model(body: ModelBody) -> dict[str, Any]:
    try:
        return llm.load(body.path)
    except (FileNotFoundError, ValueError, LlmError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/models/unload")
def unload_model() -> dict[str, Any]:
    return llm.unload()


# --------------------------------------------------------------------- sessions
@app.get("/sessions")
def list_sessions() -> dict[str, Any]:
    conn = get_conn()
    try:
        rows = conn.execute(
            """SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS n
               FROM sessions s ORDER BY s.updated_at DESC"""
        ).fetchall()
    finally:
        conn.close()
    return {
        "sessions": [
            {
                "id": row["id"],
                "title": row["title"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "messages": row["n"],
            }
            for row in rows
        ]
    }


@app.post("/sessions")
def create_session(body: SessionBody) -> dict[str, Any]:
    session_id = uuid.uuid4().hex
    stamp = _now()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO sessions (id, title, created_at, updated_at) VALUES (?,?,?,?)",
            (session_id, body.title or "New session", stamp, stamp),
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": session_id, "title": body.title or "New session", "created_at": stamp}


@app.get("/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    conn = get_conn()
    try:
        session = conn.execute(
            "SELECT * FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if session is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        rows = conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at, rowid",
            (session_id,),
        ).fetchall()
    finally:
        conn.close()
    return {
        "id": session["id"],
        "title": session["title"],
        "messages": [
            {
                "id": row["id"],
                "role": row["role"],
                "content": row["content"],
                "meta": json.loads(row["meta_json"]) if row["meta_json"] else None,
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


@app.delete("/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
        conn.commit()
    finally:
        conn.close()
    return {"deleted": session_id}


@app.get("/sessions/{session_id}/export")
def export_session(session_id: str) -> dict[str, Any]:
    payload = get_session(session_id)
    lines = [f"# {payload['title']}", ""]
    for message in payload["messages"]:
        lines.append(f"**{message['role'].title()}**")
        lines.append("")
        lines.append(message["content"])
        sql = (message.get("meta") or {}).get("sql")
        if sql:
            lines.extend(["", "```sql", sql, "```"])
        lines.append("")
    return {"markdown": "\n".join(lines)}


# ------------------------------------------------------------------------- chat
AGGREGATE = re.compile(
    r"\b(sum|total|average|avg|count|how many|highest|lowest|top|group by|"
    r"rows|column|table|dataset|trend|max|min|median)\b",
    re.IGNORECASE,
)


def _choose_route(message: str, mode: str) -> str:
    if mode in {"documents", "tables"}:
        return mode
    tables = tabular.list_tables()
    if not tables:
        return "documents"
    names = [t["table"] for t in tables]
    if any(name.lower() in message.lower() for name in names):
        return "tables"
    if AGGREGATE.search(message):
        return "tables"
    if rag.stats()["chunks"] == 0:
        return "tables"
    return "documents"


def _sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _persist(session_id: str, role: str, content: str, meta: dict | None = None) -> str:
    message_id = uuid.uuid4().hex
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO messages (id, session_id, role, content, meta_json, created_at) "
            "VALUES (?,?,?,?,?,?)",
            (
                message_id,
                session_id,
                role,
                content,
                json.dumps(meta) if meta else None,
                _now(),
            ),
        )
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?", (_now(), session_id)
        )
        conn.commit()
    finally:
        conn.close()
    return message_id


def _ensure_session(session_id: str | None, first_message: str) -> str:
    if session_id:
        conn = get_conn()
        try:
            exists = conn.execute(
                "SELECT 1 FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        finally:
            conn.close()
        if exists:
            return session_id
    title = first_message.strip().splitlines()[0][:60] or "New session"
    return create_session(SessionBody(title=title))["id"]


def _doc_prompt(message: str) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    chunks = rag.search(message, config.config["top_k"])
    blocks = []
    sources = []
    for index, chunk in enumerate(chunks, start=1):
        location = (
            f"{chunk.file_name} p.{chunk.page}" if chunk.page else chunk.file_name
        )
        blocks.append(f"[{index}] ({location})\n{chunk.text}")
        sources.append(
            {
                "index": index,
                "file": chunk.file_name,
                "page": chunk.page,
                "score": round(chunk.score, 3),
                "preview": chunk.text[:280],
            }
        )
    context = "\n\n".join(blocks) if blocks else "(no matching context found)"
    system = (
        f"{config.config['system_prompt']}\n\nContext:\n{context}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": message}], sources


def _sql_prompt(message: str) -> list[dict[str, str]]:
    schema = tabular.schema_prompt()
    system = (
        "You write DuckDB SQL. Use only the tables below, quote identifiers, "
        "return exactly one SELECT statement inside a ```sql block, then one short "
        "sentence describing it. Never write other statements.\n\n" + schema
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": message}]


SQL_BLOCK = re.compile(r"```sql\s*(.+?)```", re.DOTALL | re.IGNORECASE)


@app.post("/chat")
def chat(body: ChatBody) -> StreamingResponse:
    session_id = _ensure_session(body.session_id, body.message)
    route = _choose_route(body.message, body.mode)
    _persist(session_id, "user", body.message)

    def events() -> Iterator[str]:
        answer = ""
        meta: dict[str, Any] = {"route": route, "session_id": session_id}
        try:
            yield _sse("meta", {**meta, "engine": llm.status["engine"]})
            if route == "tables":
                messages = _sql_prompt(body.message)
                raw = ""
                for token in llm.stream(messages, temperature=0.0, max_tokens=320):
                    raw += token
                    answer += token
                    yield _sse("token", {"text": token})
                match = SQL_BLOCK.search(raw)
                if not match:
                    note = "\n\nNo SQL statement was produced for this question."
                    answer += note
                    yield _sse("token", {"text": note})
                else:
                    sql = match.group(1).strip()
                    try:
                        result = tabular.run_query(sql)
                        meta["sql"] = result["sql"]
                        yield _sse("sql", result)
                        summary_prompt = [
                            {
                                "role": "system",
                                "content": (
                                    "You summarise a SQL result for a user. Be brief and "
                                    "use the actual numbers. The query was:\n" + result["sql"]
                                ),
                            },
                            {
                                "role": "user",
                                "content": (
                                    f"Question: {body.message}\n\nRows: "
                                    f"{json.dumps(result['rows'][:20], default=str)}"
                                ),
                            },
                        ]
                        yield _sse("token", {"text": "\n\n**Result summary**\n\n"})
                        answer += "\n\n**Result summary**\n\n"
                        for token in llm.stream(summary_prompt, max_tokens=220):
                            answer += token
                            yield _sse("token", {"text": token})
                    except QueryRejected as exc:
                        note = f"\n\nQuery rejected: {exc}"
                        answer += note
                        yield _sse("token", {"text": note})
                    except Exception as exc:  # noqa: BLE001
                        note = f"\n\nQuery failed: {exc}"
                        answer += note
                        yield _sse("token", {"text": note})
            else:
                messages, sources = _doc_prompt(body.message)
                meta["sources"] = sources
                yield _sse("sources", sources)
                for token in llm.stream(messages, temperature=body.temperature):
                    answer += token
                    yield _sse("token", {"text": token})

            message_id = _persist(session_id, "assistant", answer, meta)
            yield _sse("done", {"message_id": message_id, "session_id": session_id})
        except (LlmError, EmbeddingUnavailable) as exc:
            yield _sse("error", {"error": str(exc), "session_id": session_id})
        except Exception as exc:  # noqa: BLE001 - keep the stream well-formed
            yield _sse("error", {"error": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ------------------------------------------------------------------------ launch
def _bind(host: str, port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)
    return sock


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LocalShelf engine")
    parser.add_argument("--port", type=int, default=0)
    # Loopback by default; the container passes 0.0.0.0 so the published ports
    # reach it. Nothing outside the host/container can connect either way.
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--mock-llm", action="store_true")
    parser.add_argument("--print-config", action="store_true")
    args = parser.parse_args(argv)

    os.environ.setdefault("PYTHONUTF8", "1")
    config.ensure()
    # Import-free path setup: fastembed reads these at first use.
    from rag_engine import configure_paths

    configure_paths()
    if args.mock_llm:
        llm.set_mock(True)

    if args.print_config:
        print(json.dumps({"root": str(config.root), "config": config.config}))
        return 0

    import uvicorn

    sock = _bind(args.host, args.port)
    port = sock.getsockname()[1]
    print(json.dumps({"port": port, "root": str(config.root), "engine": llm.status["engine"]}), flush=True)

    # Exit cleanly if the parent closes our stdin (Tauri teardown).
    #
    # A double-clicked exe or `... server.py --port 8765` from a shell also hits
    # EOF, immediately, because nothing is holding the other end. Exiting there
    # made the engine unusable standalone: it printed its port and vanished. So
    # an EOF within the first couple of seconds means "no parent to follow" and
    # we keep serving; a later EOF still means the parent went away.
    started = time.monotonic()

    def watch_stdin() -> None:
        try:
            sys.stdin.read()
        except Exception:
            pass
        if time.monotonic() - started < 2.0:
            return
        os._exit(0)

    threading.Thread(target=watch_stdin, daemon=True).start()

    server = uvicorn.Server(
        uvicorn.Config(app, log_level="warning", access_log=False, lifespan="on")
    )
    server.run(sockets=[sock])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
