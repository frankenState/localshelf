"""LocalShelf launcher - the whole run path, Python only.

    START.cmd                     menu: Local / Docker / Auto
    START.sh
    python scripts/localshelf.py --mode local
    python scripts/localshelf.py --ui-only          # static UI for `cargo tauri dev`

Local mode starts the FastAPI engine from backend/ with its stdin held open (the
same contract the Tauri shell uses), waits for the port line it prints, then
serves frontend/ over HTTP on 127.0.0.1:1420. Docker mode runs the same app in a
container against a named volume. Auto picks whichever is ready.

Nothing here imports a third-party package, so it runs on a bare Python.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
REQUIREMENTS = BACKEND / "requirements.txt"
COMPOSE_FILE = ROOT / "compose.yaml"
DOCKER_IMAGE = "localshelf:dev"

VENV_PYTHONS = (
    BACKEND / ".venv" / "Scripts" / "python.exe",
    BACKEND / ".venv" / "bin" / "python",
)

# Runs inside the engine interpreter: importlib.metadata reads the installed
# distribution versions without importing fastembed / onnxruntime (~0.2 s).
DEP_PROBE = """
import json, sys
from importlib.metadata import PackageNotFoundError, version

out = {}
for name in sys.argv[1:]:
    try:
        out[name] = version(name)
    except PackageNotFoundError:
        out[name] = None
    except Exception:
        out[name] = None
print(json.dumps(out))
"""

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".webmanifest": "application/manifest+json",
}


# --------------------------------------------------------------------- helpers
def venv_python() -> Path | None:
    for candidate in VENV_PYTHONS:
        if candidate.exists():
            return candidate
    return None


def parse_requirements() -> list[tuple[str, str]]:
    pins: list[tuple[str, str]] = []
    if not REQUIREMENTS.exists():
        return pins
    for raw in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "==" not in line or line.startswith("-"):
            continue
        name, version = line.split("==", 1)
        name = re.sub(r"\[.*\]$", "", name).strip()
        pins.append((name, version.strip()))
    return pins


def installed_versions(interpreter: Path, names: list[str]) -> dict[str, str | None]:
    try:
        completed = subprocess.run(
            [str(interpreter), "-c", DEP_PROBE, *names],
            capture_output=True,
            text=True,
            timeout=90,
            env={**os.environ, "PYTHONUTF8": "1"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if completed.returncode != 0 or not completed.stdout.strip():
        return {}
    try:
        return json.loads(completed.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {}


def missing_packages(interpreter: Path) -> list[str]:
    pins = parse_requirements()
    found = installed_versions(interpreter, [name for name, _ in pins])
    problems: list[str] = []
    for name, want in pins:
        have = found.get(name)
        if have is None:
            problems.append(f"{name} {want} - not installed")
        elif have != want:
            problems.append(f"{name} {want} - installed {have}")
    return problems


def report_missing(problems: list[str]) -> None:
    print("The engine environment does not match backend/requirements.txt:")
    for line in problems:
        print(f"  - {line}")


def ask(question: str, default: bool = True) -> bool:
    if not sys.stdin.isatty():
        return default
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        reply = input(f"{question} {suffix} ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not reply:
        return default
    return reply in ("y", "yes")


def venv_help() -> None:
    print("Create it once with:")
    print("  python -m venv backend/.venv")
    print("  backend/.venv/Scripts/pip install -r backend/requirements.txt")
    print("(on Linux/macOS: backend/.venv/bin/pip install -r backend/requirements.txt)")


def create_venv() -> Path | None:
    target = BACKEND / ".venv"
    print(f"Creating {target} ...")
    completed = subprocess.run([sys.executable, "-m", "venv", str(target)], cwd=str(ROOT))
    if completed.returncode != 0:
        print("python -m venv failed (is the venv module installed?).")
        return None
    return venv_python()


def install_requirements(interpreter: Path) -> bool:
    print("Installing backend/requirements.txt - this needs network once and may take a few minutes.")
    completed = subprocess.run(
        [str(interpreter), "-m", "pip", "install", "-r", str(REQUIREMENTS)],
        cwd=str(ROOT),
    )
    if completed.returncode != 0:
        print("pip install failed.")
        return False
    return True


def resolve_interpreter(args: argparse.Namespace) -> Path | None:
    """Return an interpreter with the engine dependencies, or None."""
    if args.system:
        interpreter = Path(sys.executable)
        problems = missing_packages(interpreter)
        if problems:
            report_missing(problems)
            print("Install them with:\n  python -m pip install -r backend/requirements.txt")
            return None
        return interpreter

    interpreter = venv_python()
    if interpreter is None:
        print("No engine environment yet: backend/.venv is missing.")
        if not (args.yes or ask(f"Create it now with `{sys.executable} -m venv backend/.venv`?")):
            venv_help()
            return None
        interpreter = create_venv()
        if interpreter is None:
            return None

    problems = missing_packages(interpreter)
    if problems:
        report_missing(problems)
        if not (args.yes or ask("Install them now from backend/requirements.txt?")):
            print(f"Install them once with:\n  {interpreter} -m pip install -r backend/requirements.txt")
            return None
        if not install_requirements(interpreter):
            return None
        problems = missing_packages(interpreter)
        if problems:
            report_missing(problems)
            return None
    return interpreter


def port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.4)
        return probe.connect_ex((host, port)) == 0


def stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    try:
        if process.stdin:
            process.stdin.close()
    except OSError:
        pass
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass


# ---------------------------------------------------------------------- engine
def _pump_stdout(process: subprocess.Popen[bytes], ready: threading.Event, holder: dict) -> None:
    stream = process.stdout
    if stream is None:
        return
    for raw in stream:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            info = json.loads(line)
        except ValueError:
            print(f"[engine] {line}")
            continue
        if isinstance(info, dict) and info.get("port") and not ready.is_set():
            holder["info"] = info
            ready.set()


def start_engine(
    interpreter: Path, host: str, port: int, mock: bool
) -> tuple[subprocess.Popen[bytes], dict]:
    args = [str(interpreter), "server.py", "--port", str(port), "--host", host]
    if mock:
        args.append("--mock-llm")

    process = subprocess.Popen(
        args,
        cwd=str(BACKEND),
        stdin=subprocess.PIPE,  # held open: closing it is the engine's exit signal
        stdout=subprocess.PIPE,
        env={**os.environ, "PYTHONUTF8": "1"},
    )

    ready = threading.Event()
    holder: dict = {}
    threading.Thread(target=_pump_stdout, args=(process, ready, holder), daemon=True).start()

    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if ready.wait(0.2):
            return process, holder["info"]
        if process.poll() is not None:
            break

    timed_out = process.poll() is None
    stop_process(process)
    if timed_out:
        raise RuntimeError("The engine did not report a port within 60 s.")
    raise RuntimeError(f"The engine exited before it was ready (code {process.returncode}). See the lines above.")


# -------------------------------------------------------------------------- UI
class UiHandler(SimpleHTTPRequestHandler):
    """Static frontend/ with the MIME types a browser cares about and no caching."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, **MIME}

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, fmt: str, *args) -> None:
        pass


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    handler = partial(UiHandler, directory=str(FRONTEND))
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def run_ui_only(args: argparse.Namespace) -> int:
    """Serve frontend/ and nothing else - Tauri's beforeDevCommand path."""
    host = "127.0.0.1" if args.bind in ("0.0.0.0", "::") else args.bind
    if port_in_use(host, args.port):
        print(f"UI port {args.port} is already in use - is LocalShelf already running?")
        return 1
    try:
        server = make_server(args.bind, args.port)
    except OSError as exc:
        print(f"Could not serve the UI on {args.bind}:{args.port} - {exc}")
        return 1
    print(f"LocalShelf UI on http://{host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


# ---------------------------------------------------------------------- local
def run_local(args: argparse.Namespace) -> int:
    interpreter = resolve_interpreter(args)
    if interpreter is None:
        return 1

    host = args.bind
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host

    if port_in_use(shown, args.port):
        print(f"UI port {args.port} is already in use.")
        print("Close whatever is using it, or pass --port N.")
        return 1
    if port_in_use("127.0.0.1", args.engine_port):
        print(f"Engine port {args.engine_port} is already in use.")
        print(f"If LocalShelf is already running, open http://{shown}:{args.port}")
        return 1

    if args.mock:
        print("Mock engine: deterministic tokens, no .gguf needed.")

    engine: tuple[subprocess.Popen[bytes], dict] | None = None
    server: ThreadingHTTPServer | None = None
    try:
        print("Starting the engine ...")
        engine = start_engine(interpreter, host, args.engine_port, args.mock)

        try:
            server = make_server(host, args.port)
        except OSError as exc:
            print(f"Could not serve the UI on {host}:{args.port} - {exc}")
            return 1
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.3}, daemon=True
        ).start()

        info = engine[1]
        print(f"Engine on http://{shown}:{info['port']}  (root {info.get('root')}, {info.get('engine')})")
        print(f"LocalShelf UI on http://{shown}:{args.port}")
        print("Open that URL in your browser. Ctrl+C stops everything.")

        while True:
            code = engine[0].poll()
            if code is not None:
                print(f"\nEngine exited (code {code}).")
                return code or 0
            time.sleep(0.3)
    except KeyboardInterrupt:
        print("\nStopping ...")
        return 0
    except RuntimeError as exc:
        print(f"\n{exc}")
        return 1
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        if engine is not None:
            stop_process(engine[0])


# --------------------------------------------------------------------- docker
def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        return (
            subprocess.run(
                ["docker", "info", "--format", "{{.ServerVersion}}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def docker_image_exists() -> bool:
    try:
        return (
            subprocess.run(
                ["docker", "image", "inspect", DOCKER_IMAGE],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_docker(args: argparse.Namespace) -> int:
    if shutil.which("docker") is None:
        print("Docker is not installed. Install Docker Desktop, or run locally instead (option 1).")
        return 1
    if not docker_available():
        print("Docker is installed but its daemon is not answering.")
        print("Start Docker Desktop, wait for the whale icon to settle, then try again.")
        return 1
    if not COMPOSE_FILE.exists():
        print(f"{COMPOSE_FILE.name} is missing - cannot start the container.")
        return 1

    env = {**os.environ}
    if args.mock:
        env["LOCALSHELF_MOCK"] = "1"

    if args.rebuild or not docker_image_exists():
        print("Building the image - the first run downloads the Python wheels and takes several minutes.")
        if subprocess.run(["docker", "compose", "build"], cwd=str(ROOT), env=env).returncode != 0:
            print("docker compose build failed; see the output above.")
            return 1

    print(f"LocalShelf UI on http://127.0.0.1:{args.port}   (data in the localshelf-data volume)")
    print("Ctrl+C stops the container.")
    code = 1
    try:
        code = subprocess.run(["docker", "compose", "up"], cwd=str(ROOT), env=env).returncode
    except KeyboardInterrupt:
        code = 0
    finally:
        subprocess.run(
            ["docker", "compose", "down", "--remove-orphans"],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return code


# ----------------------------------------------------------------------- auto
def run_auto(args: argparse.Namespace) -> int:
    interpreter = venv_python()
    if interpreter is not None and not missing_packages(interpreter):
        print("Auto: the local Python environment is ready - running locally.")
        return run_local(args)

    if docker_available():
        print("Auto: the local Python environment is not ready - using Docker.")
        return run_docker(args)

    print("Auto: neither a ready Python environment nor a running Docker daemon was found.")
    if sys.stdin.isatty():
        print("Falling back to local setup.")
        return run_local(args)
    print("  - local:  python -m venv backend/.venv && backend/.venv/Scripts/pip install -r backend/requirements.txt")
    print("  - docker: install Docker Desktop and start it")
    return 1


# ----------------------------------------------------------------------- menu
def choose_mode() -> str | None:
    print()
    print("LocalShelf - how do you want to run it?")
    print("  1) Local   this machine's Python (backend/.venv)")
    print("  2) Docker  the same app in a container, data in a named volume")
    print("  3) Auto    local when it is ready, otherwise Docker")
    print()
    while True:
        try:
            choice = input("Choose 1, 2 or 3 [3]: ").strip() or "3"
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if choice in ("1", "2", "3"):
            return {"1": "local", "2": "docker", "3": "auto"}[choice]
        print("Enter 1, 2 or 3.")


def main(argv: list[str] | None = None) -> int:
    # Line-buffered even when stdout is a pipe (background runs, the container),
    # so the URLs appear as soon as they are true rather than at exit.
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError):
        pass

    parser = argparse.ArgumentParser(
        prog="START",
        description="Run LocalShelf locally, in Docker, or let it choose (auto).",
    )
    parser.add_argument("--mode", choices=("local", "docker", "auto"))
    parser.add_argument("--mock", action="store_true", help="deterministic tokens, no .gguf")
    parser.add_argument("--ui-only", action="store_true", help="serve frontend/ only (Tauri beforeDevCommand)")
    parser.add_argument("--system", action="store_true", help="use the current interpreter instead of backend/.venv (container)")
    parser.add_argument("--bind", default="127.0.0.1", help="interface to serve on (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=1420, help="UI port (default 1420)")
    parser.add_argument("--engine-port", type=int, default=8765, help="engine port (default 8765)")
    parser.add_argument("--rebuild", action="store_true", help="force a docker image rebuild")
    parser.add_argument("--yes", "-y", action="store_true", help="accept setup prompts")
    args = parser.parse_args(argv)

    if os.environ.get("LOCALSHELF_MOCK", "").strip().lower() in ("1", "true", "yes"):
        args.mock = True

    def _interrupt(signum, frame):  # noqa: ANN001 - signal handler
        raise KeyboardInterrupt

    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), _interrupt)
            except (OSError, ValueError):
                pass

    if args.ui_only:
        return run_ui_only(args)

    mode = args.mode
    if mode is None:
        if sys.stdin.isatty():
            mode = choose_mode()
        if mode is None:
            mode = "auto"

    if mode == "local":
        return run_local(args)
    if mode == "docker":
        return run_docker(args)
    return run_auto(args)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
