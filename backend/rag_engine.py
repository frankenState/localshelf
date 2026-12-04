"""Unstructured pipeline: PyMuPDF/Markdown -> overlapping chunks -> embeddings.

Embeddings are stored as float32 BLOBs in SQLite and searched with a NumPy
cosine matmul, which avoids loadable SQLite extensions (a packaging hazard)
and keeps the dependency set small enough for a 16 GB CPU-only machine.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from config_manager import config, get_conn

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
EMBEDDER_DIRNAME = "bge-small-en-v1.5"
EMBEDDER_FILES = (
    "config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "model_optimized.onnx",
)
EMBEDDER_MIN_BYTES = 10 * 1024 * 1024
EMBEDDER_SOURCE = {
    "repo": "qdrant/bge-small-en-v1.5-onnx-q",
    "revision": "aa8f8b060edb00e03bfdd08813a2949946c8ba55",
    "upstream": "BAAI/bge-small-en-v1.5",
    "license": "mit",
    "dim": 384,
}
DOC_KINDS = {".pdf", ".md", ".markdown", ".txt"}


class EmbeddingUnavailable(RuntimeError):
    pass


@dataclass
class Chunk:
    id: str
    file_id: str
    file_name: str
    page: int | None
    text: str
    score: float


def configure_paths() -> None:
    """Route every ONNX/HF artefact inside the storage root.

    Called before ``fastembed`` is imported for the first time. The ``*_OFFLINE``
    switches are belt-and-braces: the weights ship with the app, so any attempt
    to reach the Hub would be a bug and should fail loudly instead of hanging.
    """
    cache = config.cache_dir
    cache.mkdir(parents=True, exist_ok=True)
    os.environ["FASTEMBED_CACHE_PATH"] = str(cache)
    os.environ["HF_HOME"] = str(cache / "hf")
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    os.environ.setdefault("ORT_DISABLE_ALL_OPTIMIZATIONS", "0")


def bundled_embedder_dir() -> Path:
    """Directory of the ONNX weights shipped with the installer.

    Frozen builds keep them next to the PyInstaller bundle (``sys._MEIPASS``);
    source checkouts read ``backend/assets/embedder``.
    """
    override = os.environ.get("LOCALSHELF_EMBEDDER_DIR")
    if override:
        return Path(override)
    root = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent
    return root / "assets" / "embedder"


def embedder_complete(path: Path | None) -> bool:
    """A copy is usable only when every file is present and the model is real."""
    if not path:
        return False
    try:
        if not path.is_dir():
            return False
        if any(not (path / name).is_file() for name in EMBEDDER_FILES):
            return False
        return (path / "model_optimized.onnx").stat().st_size >= EMBEDDER_MIN_BYTES
    except OSError:
        return False


def ensure_embedding_model(target: Path | None = None) -> Path | None:
    """Seed ``<STORAGE_ROOT>/embedding_cache`` from the bundled weights.

    Returns the directory fastembed should load from, or ``None`` when the
    install has no weights and no usable copy. Copying into the storage root
    (rather than loading from ``Program Files``) keeps the "no hidden C: cache"
    promise and lets the user move the root to another drive later.
    """
    target = Path(target) if target else config.cache_dir / EMBEDDER_DIRNAME
    if embedder_complete(target):
        return target

    source = bundled_embedder_dir()
    if not embedder_complete(source):
        return None

    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.seeding"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        for name in EMBEDDER_FILES:
            shutil.copy2(source / name, staging / name)
        (staging / "bundled.json").write_text(
            json.dumps({**EMBEDDER_SOURCE, "seeded_at": _now()}, indent=2),
            encoding="utf-8",
        )
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.replace(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return target


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class RagEngine:
    def __init__(self) -> None:
        self._model = None
        self._model_error: str | None = None
        self._matrix: np.ndarray | None = None
        self._matrix_ids: list[tuple[str, str, str, int | None, str]] = []

    # ------------------------------------------------------------------ embedder
    def model(self):
        if self._model is not None:
            return self._model
        if self._model_error:
            raise EmbeddingUnavailable(self._model_error)
        configure_paths()
        try:
            model_dir = ensure_embedding_model()
            if model_dir is None:
                raise FileNotFoundError(
                    f"no weights at '{bundled_embedder_dir()}' and no usable copy at "
                    f"'{config.cache_dir / EMBEDDER_DIRNAME}'"
                )
            from fastembed import TextEmbedding

            # specific_model_path + local_files_only means fastembed never
            # consults the Hub: indexing works on a machine with no network.
            self._model = TextEmbedding(
                model_name=EMBEDDING_MODEL,
                cache_dir=str(config.cache_dir),
                specific_model_path=str(model_dir),
                local_files_only=True,
            )
        except Exception as exc:  # missing bundle, corrupt copy, ...
            self._model_error = (
                "The bundled embedding model (bge-small-en-v1.5) could not be loaded "
                f"from '{config.cache_dir / EMBEDDER_DIRNAME}'. LocalShelf ships these "
                "weights inside the app, so this usually means the installation is "
                f"incomplete. Details: {exc}"
            )
            raise EmbeddingUnavailable(self._model_error) from exc
        return self._model

    def reset(self) -> None:
        """Forget the weights and the cached matrix (storage root changed)."""
        self._matrix = None
        self._model = None
        self._model_error = None

    def embed(self, texts: list[str]) -> np.ndarray:
        vectors = list(self.model().embed(texts))
        return np.asarray(vectors, dtype=np.float32)

    # ------------------------------------------------------------------ extract
    @staticmethod
    def extract_pages(path: Path) -> list[tuple[int | None, str]]:
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            import fitz  # PyMuPDF

            pages: list[tuple[int | None, str]] = []
            with fitz.open(path) as doc:
                for index, page in enumerate(doc):
                    text = page.get_text("text").strip()
                    if text:
                        pages.append((index + 1, text))
            return pages
        text = path.read_text(encoding="utf-8", errors="replace")
        return [(None, text)]

    @staticmethod
    def chunk_text(text: str, size: int, overlap: int) -> list[str]:
        size = max(200, int(size))
        overlap = max(0, min(int(overlap), size // 2))
        normalised = " ".join(text.split())
        if len(normalised) <= size:
            return [normalised] if normalised else []
        chunks: list[str] = []
        start = 0
        step = size - overlap
        while start < len(normalised):
            piece = normalised[start : start + size].strip()
            if piece:
                chunks.append(piece)
            if start + size >= len(normalised):
                break
            start += step
        return chunks

    # -------------------------------------------------------------------- ingest
    def ingest(self, raw_path: str) -> dict[str, Any]:
        path = Path(raw_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(raw_path)
        suffix = path.suffix.lower()
        if suffix not in DOC_KINDS:
            raise ValueError(f"Unsupported document type: {suffix}")

        files = self._find_file(path)
        file_id = files["id"] if files else uuid.uuid4().hex
        conn = get_conn()
        try:
            conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
            pages = self.extract_pages(path)
            pieces: list[tuple[int | None, str]] = []
            for page, text in pages:
                for chunk in self.chunk_text(
                    text, config.config["chunk_size"], config.config["chunk_overlap"]
                ):
                    pieces.append((page, chunk))
            if not pieces:
                raise ValueError("No extractable text found in this file.")

            vectors = self.embed([p[1] for p in pieces])
            conn.executemany(
                "INSERT INTO chunks (id, file_id, page, ord, text, embedding) VALUES (?,?,?,?,?,?)",
                [
                    (
                        uuid.uuid4().hex,
                        file_id,
                        page,
                        order,
                        text,
                        vectors[order].astype(np.float32).tobytes(),
                    )
                    for order, (page, text) in enumerate(pieces)
                ],
            )
            conn.execute(
                """INSERT INTO files (id, path, name, kind, size, status, chunks, error, meta_json, added_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET
                     path=excluded.path, name=excluded.name, size=excluded.size,
                     status=excluded.status, chunks=excluded.chunks, error=NULL,
                     meta_json=excluded.meta_json""",
                (
                    file_id,
                    str(path),
                    path.name,
                    "document",
                    path.stat().st_size,
                    "indexed",
                    len(pieces),
                    None,
                    None,
                    _now(),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        self._matrix = None
        return {
            "id": file_id,
            "name": path.name,
            "kind": "document",
            "chunks": len(pieces),
            "pages": len(pages),
        }

    @staticmethod
    def _find_file(path: Path) -> sqlite3.Row | None:
        conn = get_conn()
        try:
            return conn.execute(
                "SELECT * FROM files WHERE path = ?", (str(path),)
            ).fetchone()
        finally:
            conn.close()

    def remove(self, file_id: str) -> None:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM chunks WHERE file_id = ?", (file_id,))
            conn.execute("DELETE FROM files WHERE id = ?", (file_id,))
            conn.commit()
        finally:
            conn.close()
        self._matrix = None

    # -------------------------------------------------------------------- search
    def _load_matrix(self) -> None:
        if self._matrix is not None:
            return
        conn = get_conn()
        try:
            rows = conn.execute(
                """SELECT c.id, c.file_id, c.page, c.ord, c.text, c.embedding, f.name, f.path
                   FROM chunks c JOIN files f ON f.id = c.file_id"""
            ).fetchall()
        finally:
            conn.close()
        if not rows:
            self._matrix = np.zeros((0, 0), dtype=np.float32)
            self._matrix_ids = []
            return
        self._matrix = np.vstack(
            [np.frombuffer(row["embedding"], dtype=np.float32) for row in rows]
        )
        self._matrix_ids = [
            (row["id"], row["file_id"], row["name"], row["page"], row["text"])
            for row in rows
        ]

    def search(self, query: str, top_k: int = 4) -> list[Chunk]:
        self._load_matrix()
        if self._matrix is None or self._matrix.size == 0:
            return []
        query_vec = self.embed([query])[0]
        matrix = self._matrix
        norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query_vec) or 1.0)
        scores = (matrix @ query_vec) / np.maximum(norms, 1e-9)
        order = np.argsort(-scores)[: max(1, int(top_k))]
        results: list[Chunk] = []
        for index in order:
            chunk_id, file_id, name, page, text = self._matrix_ids[int(index)]
            results.append(
                Chunk(chunk_id, file_id, name, page, text, float(scores[int(index)]))
            )
        return results

    def stats(self) -> dict[str, Any]:
        conn = get_conn()
        try:
            chunks = conn.execute("SELECT COUNT(*) AS n FROM chunks").fetchone()["n"]
            docs = conn.execute(
                "SELECT COUNT(*) AS n FROM files WHERE kind = 'document'"
            ).fetchone()["n"]
        finally:
            conn.close()
        return {"chunks": chunks, "documents": docs}


rag = RagEngine()


def iter_doc_candidates(paths: Iterable[str]) -> list[str]:
    return [p for p in paths if Path(p).suffix.lower() in DOC_KINDS]
