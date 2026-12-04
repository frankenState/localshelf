"""Vendor the OCR weights in ``backend/assets/ocr`` from the installed wheel.

Unlike ``fetch_embedder.py`` this needs no network at all: ``rapidocr`` already
ships its three ONNX models inside the wheel, so the files are copied out and
verified against the pinned SHA256 digests rather than downloaded.

    backend/.venv/Scripts/python backend/fetch_ocr.py
"""

from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

from ocr_engine import OCR_FILES, OCR_SOURCE

TARGET = Path(__file__).resolve().parent / "assets" / "ocr"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    try:
        import rapidocr
    except ImportError:
        print(
            "rapidocr is not installed in this interpreter. Run:\n"
            "  backend/.venv/Scripts/python -m pip install rapidocr==3.10.0",
            file=sys.stderr,
        )
        return 1

    models = Path(rapidocr.__file__).resolve().parent / "models"
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in OCR_FILES:
        source = models / name
        if not source.is_file():
            print(f"missing {source} — reinstall rapidocr==3.10.0", file=sys.stderr)
            return 1
        expected = OCR_SOURCE["sha256"][name]
        actual = sha256(source)
        if actual != expected:
            print(f"checksum mismatch for {name}: {actual} != {expected}", file=sys.stderr)
            return 1
        shutil.copy2(source, TARGET / name)

    for name in OCR_FILES:
        assert (TARGET / name).is_file(), f"missing {name}"
    total = sum((TARGET / name).stat().st_size for name in OCR_FILES)
    print(f"{TARGET} ({total / 1024**2:.0f} MiB, {len(OCR_FILES)} models)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
