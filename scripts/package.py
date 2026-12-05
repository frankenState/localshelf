"""Package LocalShelf: choose a version, rebuild the engine, build the installer.

    PACKAGE.cmd
    PACKAGE.sh
    python scripts/package.py                    # asks, recommends the next patch
    python scripts/package.py --yes              # accept the recommendation
    python scripts/package.py --version 1.2.0    # explicit
    python scripts/package.py --skip-engine      # reuse backend/dist

src-tauri/tauri.conf.json is the single source of truth for the version. The
same string is written to src-tauri/Cargo.toml and to APP_VERSION in
backend/config_manager.py, so the window title, the installer and the engine's
/version endpoint always agree.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TAURI_CONF = ROOT / "src-tauri" / "tauri.conf.json"
CARGO_TOML = ROOT / "src-tauri" / "Cargo.toml"
CONFIG_MANAGER = ROOT / "backend" / "config_manager.py"
SIDECAR = ROOT / "backend" / "build_sidecar.ps1"
BUNDLE_DIR = ROOT / "src-tauri" / "target" / "release" / "bundle" / "nsis"

VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def read_version() -> str:
    data = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    return str(data["version"])


def recommend(current: str) -> str:
    major, minor, patch = (int(part) for part in current.split("."))
    return f"{major}.{minor}.{patch + 1}"


def choose_version(current: str, flag: str | None, assume_yes: bool) -> str | None:
    recommended = recommend(current)
    print(f"Current version:     {current}")
    print(f"Recommended next:    {recommended}")

    if flag:
        chosen = flag.strip()
    elif assume_yes or not sys.stdin.isatty():
        chosen = recommended
        print(f"Using {chosen}.")
    else:
        while True:
            try:
                reply = input(f"Version [{recommended}]: ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return None
            if not reply:
                chosen = recommended
                break
            if VERSION_RE.match(reply):
                chosen = reply
                break
            print("Use N.N.N - three numbers, e.g. 1.2.3.")

    if not VERSION_RE.match(chosen):
        print(f"Not a valid version: {chosen} (want N.N.N)")
        return None
    return chosen


def write_version(version: str) -> bool:
    """Stamp the version into the three files that report it."""
    conf_text = TAURI_CONF.read_text(encoding="utf-8")
    conf_new, conf_hits = re.subn(
        r'("version"\s*:\s*)"[^"]+"', rf'\g<1>"{version}"', conf_text, count=1
    )
    if conf_hits != 1:
        print(f"Could not find a version field in {TAURI_CONF}.")
        return False

    cargo_text = CARGO_TOML.read_text(encoding="utf-8")
    cargo_new, cargo_hits = re.subn(
        r'(?m)^(version\s*=\s*)"[^"]+"', rf'\g<1>"{version}"', cargo_text, count=1
    )
    if cargo_hits != 1:
        print(f"Could not find the package version in {CARGO_TOML}.")
        return False

    manager_text = CONFIG_MANAGER.read_text(encoding="utf-8")
    manager_new, manager_hits = re.subn(
        r'(?m)^(APP_VERSION\s*=\s*)"[^"]+"', rf'\g<1>"{version}"', manager_text, count=1
    )
    if manager_hits != 1:
        print(f"Could not find APP_VERSION in {CONFIG_MANAGER}.")
        return False

    TAURI_CONF.write_text(conf_new, encoding="utf-8")
    CARGO_TOML.write_text(cargo_new, encoding="utf-8")
    CONFIG_MANAGER.write_text(manager_new, encoding="utf-8")

    stamped = json.loads(TAURI_CONF.read_text(encoding="utf-8"))["version"]
    if stamped != version:
        print("Version stamp did not stick; aborting.")
        return False
    print(f"Version {version} written to tauri.conf.json, Cargo.toml and config_manager.py.")
    return True


def ensure_tauri_cli(assume_yes: bool) -> bool:
    try:
        found = subprocess.run(
            ["cargo", "tauri", "--version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if found.returncode == 0:
            return True
    except OSError:
        pass

    if shutil.which("cargo") is None:
        print("cargo is not installed. Install the Rust toolchain from https://rustup.rs and run this again.")
        return False

    print("The Tauri CLI is not installed (this replaces the old npm package).")
    print("It is a one-time `cargo install tauri-cli --locked --version ^2`, a few minutes of compiling.")
    if not (assume_yes or _ask("Install it now?")):
        print("Install it with:\n  cargo install tauri-cli --locked --version ^2")
        return False
    if subprocess.run(["cargo", "install", "tauri-cli", "--locked", "--version", "^2"]).returncode != 0:
        print("cargo install tauri-cli failed; see the output above.")
        return False
    return True


def _ask(question: str) -> bool:
    # Never install anything unattended; --yes is the explicit opt-in.
    if not sys.stdin.isatty():
        return False
    try:
        reply = input(f"{question} [Y/n] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return reply in ("", "y", "yes")


def build_engine(assume_yes: bool) -> bool:
    if os.name != "nt":
        print("Skipping the engine bundle: backend/build_sidecar.ps1 targets Windows only.")
        return True
    print("Rebuilding the Python engine bundle (PyInstaller, ~2.5 min) ...")
    command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SIDECAR)]
    if not assume_yes or shutil.which("powershell") is None:
        pass
    if subprocess.run(command, cwd=str(ROOT)).returncode != 0:
        print("Engine build failed; see the output above.")
        return False
    return True


def build_installer(version: str) -> bool:
    print("Building the installer (cargo tauri build) ...")
    if subprocess.run(["cargo", "tauri", "build"], cwd=str(ROOT)).returncode != 0:
        print("cargo tauri build failed; see the output above.")
        return False

    expected = BUNDLE_DIR / f"LocalShelf_{version}_x64-setup.exe"
    if expected.exists():
        print(f"\nInstaller: {expected}")
    else:
        installers = sorted(BUNDLE_DIR.glob("*.exe")) if BUNDLE_DIR.exists() else []
        if installers:
            print(f"\nInstaller: {installers[-1]}")
        else:
            print(f"\nBuild finished but no installer was found in {BUNDLE_DIR}.")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="PACKAGE", description="Version, build the engine and the installer.")
    parser.add_argument("--version", help="explicit N.N.N instead of the prompt")
    parser.add_argument("--yes", "-y", action="store_true", help="accept the recommended version and installs")
    parser.add_argument("--skip-engine", action="store_true", help="reuse backend/dist instead of rebuilding it")
    args = parser.parse_args(argv)

    if not TAURI_CONF.exists():
        print(f"{TAURI_CONF} is missing - run this from the project.")
        return 1

    current = read_version()
    chosen = choose_version(current, args.version, args.yes)
    if chosen is None:
        return 1

    if not write_version(chosen):
        return 1

    if not ensure_tauri_cli(args.yes):
        return 1

    if args.skip_engine:
        print("Reusing the existing engine bundle (--skip-engine).")
    elif not build_engine(args.yes):
        return 1

    if not build_installer(chosen):
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
