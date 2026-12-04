"""Refresh the ONNX weights vendored in ``backend/assets/embedder``.

The app ships these files so the first index works with no network, so they are
pinned to a revision and fetched here rather than at runtime.

    backend/.venv/Scripts/python backend/fetch_embedder.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

from huggingface_hub import snapshot_download

from rag_engine import EMBEDDER_FILES, EMBEDDER_SOURCE

TARGET = Path(__file__).resolve().parent / "assets" / "embedder"


def main() -> int:
    TARGET.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=EMBEDDER_SOURCE["repo"],
        revision=EMBEDDER_SOURCE["revision"],
        local_dir=str(TARGET),
        allow_patterns=[
            *EMBEDDER_FILES,
            "tokenizer_config.json",
            "special_tokens_map.json",
            "preprocessor_config.json",
        ],
    )
    # huggingface_hub leaves download bookkeeping behind; it is not needed.
    shutil.rmtree(TARGET / ".cache", ignore_errors=True)
    for name in EMBEDDER_FILES:
        assert (TARGET / name).is_file(), f"missing {name}"
    total = sum(p.stat().st_size for p in TARGET.iterdir() if p.is_file())
    print(f"{TARGET} ({total / 1024**2:.0f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
