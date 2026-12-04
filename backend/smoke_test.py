"""End-to-end smoke test: ingest, retrieve, Text-to-SQL and SSE streaming.

Runs the real server as a subprocess against a throwaway storage root and a
deterministic mock LLM, so the whole pipeline is exercised without a .gguf.

    python backend/smoke_test.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable

# Imported up front on purpose: loading numpy/pandas lazily while the engine
# subprocess is alive stalls inside the Windows DLL loader.
import fitz  # noqa: E402  (PyMuPDF, fixture PDF)
import pandas as pd  # noqa: E402  (fixtures + table checks)
from PIL import Image, ImageDraw, ImageFont  # noqa: E402  (OCR fixture image)

ROOT = Path(__file__).resolve().parent.parent
TMP = ROOT / ".tmp-smoke"
DATA_ROOT = TMP / "root"
CFG_DIR = TMP / "cfg"
NETBLOCK = TMP / "netblock"
NETLOG = TMP / "network-attempts.log"
EMBED_CACHE = DATA_ROOT / "embedding_cache"
SEEDED_MODEL = EMBED_CACHE / "bge-small-en-v1.5" / "model_optimized.onnx"
PYTHON = ROOT / "backend" / ".venv" / "Scripts" / "python.exe"
if not PYTHON.exists():  # non-Windows / system interpreter
    PYTHON = Path(sys.executable)

# Installed via PYTHONPATH into the engine subprocess: any connect() to a
# non-loopback address is refused and recorded, so an accidental download would
# show up as a failed ingest plus a log line.
SITECUSTOMIZE = '''
import os
import socket


def _is_loopback(address):
    if not isinstance(address, tuple) or not address:
        return True
    return str(address[0]) in {"127.0.0.1", "::1", "localhost", "0.0.0.0", ""}


def _record(address):
    path = os.environ.get("LS_NETLOG")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(f"{address}\\n")
    except OSError:
        pass


# Written only when this hook actually loaded inside the engine process.
_armed = os.environ.get("LS_NETLOG")
if _armed:
    try:
        open(_armed + ".armed", "w", encoding="utf-8").close()
    except OSError:
        pass


_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex


def connect(self, address):
    if not _is_loopback(address):
        _record(address)
        raise OSError(f"smoke test: network disabled, refused {address}")
    return _connect(self, address)


def connect_ex(self, address):
    if not _is_loopback(address):
        _record(address)
        return 111
    return _connect_ex(self, address)


socket.socket.connect = connect
socket.socket.connect_ex = connect_ex
'''


def make_fixtures() -> list[Path]:
    fixtures = TMP / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    md = fixtures / "field-notes.md"
    md.write_text(
        "# Field notes\n\nThe sampling station on the north ridge logged 42 "
        "millimetres of rain in March. The backup generator was serviced on the "
        "14th and the solar array produced 8.1 kWh per day on average.\n",
        encoding="utf-8",
    )
    paths.append(md)

    csv = fixtures / "readings.csv"
    csv.write_text(
        "station,month,rainfall_mm,power_kwh\n"
        "north_ridge,January,31,6.4\n"
        "north_ridge,February,28,6.9\n"
        "north_ridge,March,42,7.1\n"
        "south_gate,March,19,7.8\n",
        encoding="utf-8",
    )
    paths.append(csv)

    xlsx = fixtures / "inventory.xlsx"
    with pd.ExcelWriter(xlsx) as writer:
        pd.DataFrame(
            {
                "item": ["filter", "battery", "cable"],
                "quantity": [12, 4, 30],
                "unit_cost": [8.5, 99.0, 3.25],
            }
        ).to_excel(writer, sheet_name="hardware", index=False)
        pd.DataFrame({"crew": ["ana", "bo"], "shifts": [4, 3]}).to_excel(
            writer, sheet_name="roster", index=False
        )
    paths.append(xlsx)

    pdf = fixtures / "site-brief.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 96),
        "Site brief\n\nThe north ridge station is powered by a 3 kW solar array. "
        "Winter maintenance requires a four wheel drive vehicle.",
        fontsize=11,
    )
    doc.save(pdf)
    doc.close()
    paths.append(pdf)
    return paths


def make_receipt(path: Path) -> Path:
    """A printed-looking receipt, rendered locally so no image ships in the repo."""
    image = Image.new("RGB", (900, 380), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 42)
    except OSError:
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 42)
        except OSError:
            font = ImageFont.load_default(size=42)
    for index, line in enumerate(
        (
            "ACME HARDWARE STORE",
            "Cordless Drill  42.00",
            "Wood Screws  7.50",
            "TOTAL  49.50",
        )
    ):
        draw.text((40, 35 + index * 85), line, fill="black", font=font)
    image.save(path)
    return path


def post_multipart(
    port: int, path: str, field: str, filename: str, data: bytes, content_type: str
):
    boundary = f"----localshelf{uuid.uuid4().hex}"
    body = b"".join(
        [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'.encode(),
            data,
            b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
    )
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=body,
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def call(port: int, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def stream_chat(port: int, body: dict) -> dict[str, list]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/chat",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    events: dict[str, list] = {}
    with urllib.request.urlopen(request, timeout=180) as response:
        event = None
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event:
                events.setdefault(event, []).append(json.loads(line[5:].strip()))
    return events


class Checks:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def run(self, name: str, fn: Callable[[], tuple[bool, str]]) -> None:
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001 - a failed check is data
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        self.rows.append((name, ok, detail))

    @property
    def failed(self) -> list[tuple[str, bool, str]]:
        return [row for row in self.rows if not row[1]]


def main() -> int:
    if TMP.exists():
        shutil.rmtree(TMP, ignore_errors=True)
    DATA_ROOT.mkdir(parents=True)
    CFG_DIR.mkdir(parents=True)
    # Deliberately empty: first indexing has to seed it from the bundled copy.
    EMBED_CACHE.mkdir(parents=True)
    NETBLOCK.mkdir(parents=True)
    (NETBLOCK / "sitecustomize.py").write_text(SITECUSTOMIZE, encoding="utf-8")
    NETLOG.unlink(missing_ok=True)
    (CFG_DIR / "bootstrap.json").write_text(
        json.dumps({"storage_root": str(DATA_ROOT)}), encoding="utf-8"
    )

    env = {
        **os.environ,
        "LOCALSHELF_BOOTSTRAP_DIR": str(CFG_DIR),
        "PYTHONUTF8": "1",
        "PYTHONPATH": os.pathsep.join(
            [str(NETBLOCK), os.environ.get("PYTHONPATH", "")]
        ).rstrip(os.pathsep),
        "LS_NETLOG": str(NETLOG),
    }
    process = subprocess.Popen(
        [str(PYTHON), str(ROOT / "backend" / "server.py"), "--mock-llm"],
        cwd=str(ROOT / "backend"),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    checks = Checks()
    try:
        line = process.stdout.readline()
        if not line:
            print("server did not start:", process.stderr.read())
            return 1
        port = json.loads(line)["port"]
        print(f"engine listening on 127.0.0.1:{port}\n")

        paths = make_fixtures()
        receipt = make_receipt(TMP / "fixtures" / "receipt.png")
        draft: dict[str, str] = {}
        session: dict[str, str] = {}

        def netblock_control():
            """Positive control: the same hook must refuse a real outbound call."""
            script = TMP / "netprobe.py"
            result_file = TMP / "netprobe.out"
            result_file.unlink(missing_ok=True)
            script.write_text(
                "import socket, sys\n"
                "try:\n"
                "    socket.create_connection(('1.1.1.1', 443), 3).close()\n"
                "    text = 'CONNECTED'\n"
                "except OSError as exc:\n"
                "    text = f'blocked: {exc}'\n"
                "open(sys.argv[1], 'w', encoding='utf-8').write(text)\n",
                encoding="utf-8",
            )
            probe = subprocess.Popen(
                [str(PYTHON), str(script), str(result_file)],
                env={**env, "LS_NETLOG": str(TMP / "control.log")},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(300):
                if result_file.exists() or probe.poll() is not None:
                    break
                time.sleep(0.1)
            if probe.poll() is None:
                probe.kill()
            probe.wait(timeout=10)
            text = result_file.read_text(encoding="utf-8") if result_file.exists() else ""
            return (text.startswith("blocked"), text[:120] or "probe produced no result")

        checks.run(
            "embedder/empty-cache",
            lambda: (
                not any(EMBED_CACHE.iterdir()),
                f"{EMBED_CACHE} starts empty",
            ),
        )

        checks.run(
            "health",
            lambda: (
                (lambda h: (h["ok"] and h["engine"] == "mock", json.dumps(h)))(
                    call(port, "GET", "/system/health")
                )
            ),
        )

        def ingest():
            results = call(port, "POST", "/ingest", {"paths": [str(p) for p in paths]})
            failures = [r for r in results["results"] if not r["ok"]]
            return (
                not failures,
                json.dumps(failures) if failures else json.dumps(results["results"])[:220],
            )

        checks.run("ingest", ingest)

        def seeded():
            size = SEEDED_MODEL.stat().st_size / 1024**2 if SEEDED_MODEL.is_file() else 0
            return (size >= 10, f"{SEEDED_MODEL} ({size:.0f} MiB)")

        checks.run("embedder/seeded", seeded)

        def armed():
            marker = NETLOG.with_suffix(".log.armed")
            return (marker.exists(), f"blocker armed in engine pid ({marker.name})")

        checks.run("network/armed", armed)

        def offline():
            attempts = NETLOG.read_text(encoding="utf-8").strip() if NETLOG.exists() else ""
            return (not attempts, attempts or "no outbound connection attempts")

        checks.run("network/offline", offline)

        def files():
            payload = call(port, "GET", "/files")
            docs = [f for f in payload["files"] if f["kind"] == "document"]
            chunks = sum(f["units"] for f in docs)
            return (
                len(payload["files"]) == 4 and chunks >= 2,
                f"{len(payload['files'])} files, {chunks} chunk units",
            )

        checks.run("files/list", files)

        def tables():
            payload = call(port, "GET", "/tables")
            names = sorted(t["table"] for t in payload["tables"])
            return (len(names) == 3, f"{names}")

        checks.run("tables/list", tables)

        def query():
            result = call(
                port,
                "POST",
                "/tables/query",
                {
                    "sql": "SELECT month, rainfall_mm FROM readings WHERE station = "
                    "'north_ridge' ORDER BY rainfall_mm DESC LIMIT 2"
                },
            )
            return (result["rows"][0][1] == 42, json.dumps(result["rows"]))

        checks.run("tables/query", query)

        def guard():
            try:
                call(port, "POST", "/tables/query", {"sql": "DROP TABLE readings"})
            except urllib.error.HTTPError as exc:
                return (exc.code == 400, f"HTTP {exc.code}")
            except Exception as exc:  # noqa: BLE001
                return (True, f"rejected: {type(exc).__name__}")
            return (False, "DROP was accepted")

        checks.run("tables/guard", guard)

        def chat_docs():
            events = stream_chat(
                port, {"message": "How much rain fell at the north ridge?", "mode": "documents"}
            )
            answer = "".join(t["text"] for t in events.get("token", []))
            sources = events.get("sources", [[]])[0]
            session["id"] = events.get("meta", [{}])[0].get("session_id", "")
            return (
                bool(answer) and bool(sources) and "done" in events,
                f"{len(answer)} chars, sources={[(s['file'], s['page']) for s in sources]}",
            )

        checks.run("chat/documents", chat_docs)

        def chat_tables():
            events = stream_chat(
                port, {"message": "What is the total rainfall per station?", "mode": "tables"}
            )
            sql = events.get("sql", [])
            return (
                bool(sql) and "SELECT" in sql[0]["sql"].upper(),
                json.dumps(sql[0]["sql"]) if sql else "no sql event",
            )

        checks.run("chat/tables", chat_tables)

        def persisted():
            payload = call(port, "GET", f"/sessions/{session['id']}")
            roles = [m["role"] for m in payload["messages"]]
            return (roles == ["user", "assistant"], str(roles))

        def ocr_status():
            payload = call(port, "GET", "/ocr/status")
            return (
                payload["available"] and payload["bundled"],
                f"{payload['engine']}, seeded={payload['seeded']}, "
                f"{len(payload['extensions'])} image types",
            )

        checks.run("ocr/status", ocr_status)

        def ocr_extract():
            payload = post_multipart(
                port, "/ocr/extract", "file", "receipt.png", receipt.read_bytes(), "image/png"
            )
            draft["id"] = payload["capture_id"]
            draft["markdown"] = payload["markdown"]
            text = payload["text"]
            ok = "TOTAL" in text and "42.00" in text and payload["confidence"] > 0.5
            return (
                ok,
                f"{payload['lines']} lines, {payload['confidence']} conf, "
                f"{payload['elapsed_ms']} ms",
            )

        checks.run("ocr/extract", ocr_extract)

        def ocr_markdown():
            markdown = draft.get("markdown", "")
            required = ("---", "source:", "captured:", "ocr:", "confidence:", "## Extracted text")
            missing = [key for key in required if key not in markdown]
            image = DATA_ROOT / "captures" / f"{draft.get('id', '')}.png"
            seeded = DATA_ROOT / "ocr_cache" / "rapidocr" / "PP-OCRv6_rec_small.onnx"
            return (
                not missing and image.is_file() and seeded.is_file(),
                missing or f"{image.name} + seeded {seeded.name}",
            )

        checks.run("ocr/markdown", ocr_markdown)

        def ocr_index():
            payload = call(
                port,
                "POST",
                "/ocr/commit",
                {
                    "capture_id": draft.get("id", ""),
                    "markdown": draft.get("markdown", ""),
                    "confidence": 0.99,
                },
            )
            files = call(port, "GET", "/files")["files"]
            tagged = [
                f
                for f in files
                if isinstance(f.get("meta"), dict) and f["meta"].get("source") == "ocr"
            ]
            events = stream_chat(
                port,
                {"message": "What was the total at ACME HARDWARE STORE?", "mode": "documents"},
            )
            sources = events.get("sources", [[]])[0]
            cited = any(f"{draft.get('id', '')}" in str(source.get("file", "")) for source in sources)
            return (
                payload["chunks"] >= 1 and bool(tagged) and cited,
                f"{payload['chunks']} chunks, tagged={len(tagged)}, cited={cited}",
            )

        checks.run("ocr/index", ocr_index)

        checks.run("sessions/persist", persisted)

        def exported():
            payload = call(port, "GET", f"/sessions/{session['id']}/export")
            return (payload["markdown"].startswith("# "), payload["markdown"][:48])

        checks.run("sessions/export", exported)

        def stats():
            payload = call(port, "GET", "/system/stats")
            return (payload["ram_total_gb"] > 0, f"engine rss={payload['app_ram_mb']} MB")

        checks.run("system/stats", stats)

        def settings():
            payload = call(port, "POST", "/settings", {"patch": {"top_k": 6}})
            return (payload["config"]["top_k"] == 6, "top_k=6")

        checks.run("settings/save", settings)

        def models():
            payload = call(port, "GET", "/models")
            return (payload["models"] == [], payload["models_dir"])

        checks.run("models/scan", models)

        def root_switch():
            target = TMP / "root-two"
            payload = call(
                port, "POST", "/settings/root", {"path": str(target), "copy_data": True}
            )
            return (
                (target / "workspace.db").exists() and payload["copied"],
                f"copied {payload['copied']} to {payload['storage_root']}",
            )

        checks.run("settings/root", root_switch)

        def ocr_offline():
            attempts = NETLOG.read_text(encoding="utf-8").strip() if NETLOG.exists() else ""
            return (not attempts, attempts or "OCR dialled out nowhere")

        # Last on purpose: proves the OCR path never attempted a download.
        checks.run("ocr/offline", ocr_offline)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    for name, ok, detail in checks.rows:
        print(f"{'PASS' if ok else 'FAIL'}  {name:18} {str(detail)[:150]}")
    print(f"\n{len(checks.rows) - len(checks.failed)}/{len(checks.rows)} checks passed")
    return 0 if not checks.failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
