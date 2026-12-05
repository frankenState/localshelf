"""Storage-root bootstrap, config persistence and SQLite schema.

The app must be able to live entirely on a user-chosen drive, so the only file
that is *not* in the storage root is a tiny bootstrap pointer kept next to the
app's own OS-level data (``%LOCALAPPDATA%\\LocalShelf\\bootstrap.json``).
Everything else (config, databases, models, ONNX cache) lives under the root.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

APP_NAME = "LocalShelf"
DEFAULT_ROOT = Path("C:/LocalShelf")
APP_VERSION = "1.0.0"

DATA_ENTRIES = (
    "config.json",
    "workspace.db",
    "tables.duckdb",
    "models",
    "embedding_cache",
    "captures",
    "ocr_cache",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "storage_root": str(DEFAULT_ROOT),
    "model_path": "",
    "engine": "auto",  # auto | llama_cpp | ollama | mock
    "ollama_url": "http://127.0.0.1:11434",
    "n_ctx": 4096,
    "n_threads": 4,
    "temperature": 0.2,
    "top_k": 4,
    "max_tokens": 768,
    "chunk_size": 1200,
    "chunk_overlap": 200,
    "ocr_enabled": True,
    "ocr_language": "en",  # en | latin | ch (PP-OCRv6 small covers all three)
    "ocr_max_dimension": 1600,  # long edge fed to the detector, in pixels
    "ocr_min_confidence": 0.45,  # lines below this are dropped from the draft
    "ocr_structure_with_llm": True,  # optional Line items table, only with a model
    "system_prompt": (
        "You are LocalShelf, a fully offline assistant. Answer only from the "
        "provided context. If the context does not contain the answer, say so "
        "plainly instead of guessing. Cite sources as [1], [2] matching the "
        "numbered context blocks."
    ),
    "theme": "dark",
}


def bootstrap_dir() -> Path:
    override = os.environ.get("LOCALSHELF_BOOTSTRAP_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_NAME


class ConfigManager:
    def __init__(self) -> None:
        self.root: Path = DEFAULT_ROOT
        self.config: dict[str, Any] = dict(DEFAULT_CONFIG)
        self.fallback_used = False

    # ---------------------------------------------------------------- bootstrap
    @property
    def bootstrap_file(self) -> Path:
        return bootstrap_dir() / "bootstrap.json"

    def _read_pointer(self) -> Path | None:
        try:
            data = json.loads(self.bootstrap_file.read_text(encoding="utf-8"))
            value = data.get("storage_root")
            return Path(value) if value else None
        except (OSError, ValueError):
            return None

    def _write_pointer(self, root: Path) -> None:
        self.bootstrap_file.parent.mkdir(parents=True, exist_ok=True)
        self.bootstrap_file.write_text(
            json.dumps({"storage_root": str(root)}, indent=2), encoding="utf-8"
        )

    @staticmethod
    def is_writable(root: Path) -> tuple[bool, str]:
        try:
            root.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=root, prefix=".ls-write-", delete=True):
                pass
            return True, ""
        except OSError as exc:
            return False, str(exc)

    def _fallback_root(self) -> Path:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME / "data"

    def ensure(self) -> dict[str, Any]:
        """Resolve the active root, create the directory layout, load config."""
        pointer = self._read_pointer()
        candidates: list[Path] = []
        # An explicit root wins over the pointer. That is how the container keeps
        # its data in the mounted /data volume instead of a Windows-style path.
        env_root = os.environ.get("LOCALSHELF_ROOT")
        if env_root:
            candidates.append(Path(env_root))
        if pointer:
            candidates.append(pointer)
        candidates.append(DEFAULT_ROOT)
        candidates.append(self._fallback_root())

        chosen: Path | None = None
        for candidate in candidates:
            ok, _ = self.is_writable(candidate)
            if ok:
                chosen = candidate
                break
        if chosen is None:
            raise RuntimeError("No writable storage root is available.")

        self.fallback_used = bool(pointer is None and chosen != DEFAULT_ROOT)
        self.root = chosen
        # LOCALSHELF_ROOT is a per-run override (a container volume, a smoke run,
        # a test). Persisting it would send the next normal launch - and the
        # user's data - to that folder, so an override never rewrites the
        # bootstrap pointer.
        if pointer != chosen and not env_root:
            self._write_pointer(chosen)

        for name in ("models", "embedding_cache", "captures"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

        config_path = self.root / "config.json"
        stored: dict[str, Any] = {}
        if config_path.exists():
            try:
                stored = json.loads(config_path.read_text(encoding="utf-8"))
            except ValueError:
                stored = {}
        self.config = {**DEFAULT_CONFIG, **stored, "storage_root": str(self.root)}
        self.save()
        self.init_db()
        return self.config

    # ------------------------------------------------------------------- config
    def save(self) -> None:
        self.config["storage_root"] = str(self.root)
        (self.root / "config.json").write_text(
            json.dumps(self.config, indent=2), encoding="utf-8"
        )

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        for key, value in patch.items():
            if key == "storage_root":
                continue
            if key in DEFAULT_CONFIG:
                self.config[key] = value
        self.save()
        return self.config

    # -------------------------------------------------------------------- paths
    @property
    def db_path(self) -> Path:
        return self.root / "workspace.db"

    @property
    def duck_path(self) -> Path:
        return self.root / "tables.duckdb"

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def cache_dir(self) -> Path:
        return self.root / "embedding_cache"

    @property
    def ocr_cache_dir(self) -> Path:
        return self.root / "ocr_cache"

    @property
    def captures_dir(self) -> Path:
        """Original scans plus the Markdown drafts written from them."""
        return self.root / "captures"

    # ------------------------------------------------------------------ storage
    def migrate_root(self, new_root: str, copy: bool = True) -> dict[str, Any]:
        """Point the app at a new storage root, carrying existing data across."""
        target = Path(new_root).expanduser()
        if not str(target).strip():
            raise ValueError("Storage root path is empty.")
        ok, error = self.is_writable(target)
        if not ok:
            raise PermissionError(f"'{target}' is not writable: {error}")

        target = target.resolve()
        source = self.root.resolve()
        moved: list[str] = []
        if copy and target != source:
            for name in DATA_ENTRIES:
                src = source / name
                if not src.exists():
                    continue
                dst = target / name
                if src.is_dir():
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                else:
                    shutil.copy2(src, dst)
                moved.append(name)
            for name in ("models", "embedding_cache", "captures"):
                (target / name).mkdir(exist_ok=True)

        self.root = target
        self._write_pointer(target)
        config_path = target / "config.json"
        stored: dict[str, Any] = {}
        if config_path.exists():
            try:
                stored = json.loads(config_path.read_text(encoding="utf-8"))
            except ValueError:
                stored = {}
        self.config = {**DEFAULT_CONFIG, **stored, **{
            k: v for k, v in self.config.items() if k != "storage_root"
        }, "storage_root": str(target)}
        self.save()
        self.init_db()
        return {"storage_root": str(target), "copied": moved, "source": str(source)}

    # --------------------------------------------------------------------- db
    def init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY,
                    path TEXT NOT NULL,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    size INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    chunks INTEGER NOT NULL DEFAULT 0,
                    error TEXT,
                    meta_json TEXT,
                    added_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    file_id TEXT NOT NULL,
                    page INTEGER,
                    ord INTEGER NOT NULL,
                    text TEXT NOT NULL,
                    embedding BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_file ON chunks(file_id);
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    meta_json TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
                """
            )
            conn.commit()
        finally:
            conn.close()


config = ConfigManager()


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(config.db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn
