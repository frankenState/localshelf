"""Photo / scan -> text -> Markdown, fully offline.

The OCR weights are PP-OCRv6 *small* detection and recognition ONNX models
(plus the tiny v4 angle classifier) shipped inside the ``rapidocr`` wheel and
vendored into ``backend/assets/ocr``. They are seeded into
``<STORAGE_ROOT>/ocr_cache/rapidocr`` on first use, exactly like the embedder
weights, so no download ever happens at runtime and no cache appears on C:.

``rapidocr`` is imported lazily: the server starts without touching OpenCV or
onnxruntime sessions, and the first OCR call pays the ~2 s model load.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config_manager import config

OCR_ENGINE_LABEL = "rapidocr 3.10.0 / PP-OCRv6 small"
OCR_DIRNAME = "rapidocr"
OCR_FILES = (
    "PP-OCRv6_det_small.onnx",
    "PP-OCRv6_rec_small.onnx",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
)
# The smallest model (the angle classifier) is ~0.6 MB; a truncated copy is not.
OCR_MIN_BYTES = 500 * 1024
OCR_SOURCE = {
    "engine": "rapidocr 3.10.0",
    "upstream": "RapidAI/RapidOCR v3.10.0 (onnx/PP-OCRv6, onnx/PP-OCRv4 cls)",
    "license": "apache-2.0",
    "sha256": {
        "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
        "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
        "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    },
}
IMAGE_KINDS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
CAPTURE_ID = re.compile(r"^[0-9a-f]{40}$")
# PP-OCRv6 small recognises Latin and Chinese scripts with one shared model.
SUPPORTED_LANGUAGES = ("en", "latin", "ch")
DEFAULT_MAX_DIMENSION = 1600

LINE_ITEMS_PROMPT = (
    "You convert OCR text taken from a receipt or invoice into one Markdown "
    "table with exactly the columns | Item | Qty | Price |. Use only values "
    "that appear in the text, never invent prices or names, and output the table "
    "alone. If the text has no itemised prices, output the single word NONE."
)


class OcrUnavailable(RuntimeError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _config_bool(key: str, default: bool = True) -> bool:
    value = config.config.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(value)


def bundled_ocr_dir() -> Path:
    """Directory of the ONNX weights shipped with the installer."""
    override = os.environ.get("LOCALSHELF_OCR_DIR")
    if override:
        return Path(override)
    root = Path(sys._MEIPASS) if hasattr(sys, "_MEIPASS") else Path(__file__).resolve().parent
    return root / "assets" / "ocr"


def ocr_complete(path: Path | None) -> bool:
    """A copy is usable only when every model file is present and not truncated."""
    if not path:
        return False
    try:
        if not path.is_dir():
            return False
        for name in OCR_FILES:
            model = path / name
            if not model.is_file() or model.stat().st_size < OCR_MIN_BYTES:
                return False
        return True
    except OSError:
        return False


def ensure_ocr_model(target: Path | None = None) -> Path | None:
    """Seed ``<STORAGE_ROOT>/ocr_cache/rapidocr`` from the bundled weights."""
    target = Path(target) if target else config.ocr_cache_dir / OCR_DIRNAME
    if ocr_complete(target):
        return target

    source = bundled_ocr_dir()
    if not ocr_complete(source):
        return None

    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.parent / f".{target.name}.seeding"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        for name in OCR_FILES:
            shutil.copy2(source / name, staging / name)
        (staging / "bundled.json").write_text(
            json.dumps({**OCR_SOURCE, "seeded_at": _now()}, indent=2),
            encoding="utf-8",
        )
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        staging.replace(target)
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
    return target


def _yaml_string(value: str) -> str:
    """A double-quoted scalar is valid YAML for any filename."""
    return json.dumps(str(value), ensure_ascii=False)


def _prepare_image(path: Path):
    """Load, orient, flatten transparency and scale to the OCR working size."""
    from PIL import Image, ImageOps

    with Image.open(path) as raw:
        image = ImageOps.exif_transpose(raw)
        if image.mode in {"RGBA", "LA", "P"}:
            image = image.convert("RGBA")
            canvas = Image.new("RGB", image.size, "white")
            canvas.paste(image, mask=image.getchannel("A"))
            image = canvas
        else:
            image = image.convert("RGB")

        target = int(config.config.get("ocr_max_dimension") or DEFAULT_MAX_DIMENSION)
        target = max(400, min(target, 4000))
        long_edge = max(image.size)
        if long_edge > target:
            image = image.resize(
                (max(1, round(image.width * target / long_edge)), max(1, round(image.height * target / long_edge))),
                Image.LANCZOS,
            )
        elif long_edge < 400:
            # Tiny screenshots and stamps need pixels before the detector can see
            # the text at all; upscaling is cheap next to a failed read.
            image = image.resize(
                (image.width * 2, image.height * 2),
                Image.LANCZOS,
            )
        return image.copy()


def _thumbnail(image, width: int = 168) -> str:
    from PIL import Image

    height = max(1, round(image.height * width / max(1, image.width)))
    small = image.resize((width, height), Image.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, format="JPEG", quality=72)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def render_markdown(
    *,
    source_name: str,
    title: str,
    text: str,
    confidence: float,
    structured: str | None = None,
) -> str:
    """The file that actually gets indexed: front-matter, title, verbatim text."""
    stamp = _now()
    lines = [
        "---",
        f"source: {_yaml_string(source_name)}",
        f"captured: {_yaml_string(stamp)}",
        f"ocr: {_yaml_string(OCR_ENGINE_LABEL)}",
        f"confidence: {confidence:.3f}",
        "---",
        "",
        f"# {title}",
        "",
        "## Extracted text",
        "",
        text,
    ]
    if structured:
        lines += ["", "## Line items", "", structured]
    return "\n".join(lines).rstrip() + "\n"


class OcrEngine:
    def __init__(self) -> None:
        self._reader = None
        self._error: str | None = None

    # --------------------------------------------------------------------- setup
    def reset(self) -> None:
        """Drop the loaded session (storage root changed, or models replaced)."""
        self._reader = None
        self._error = None

    def status(self) -> dict[str, Any]:
        """Cheap readiness report; deliberately does not load the models."""
        bundled = bundled_ocr_dir()
        seeded = config.ocr_cache_dir / OCR_DIRNAME
        return {
            "enabled": _config_bool("ocr_enabled"),
            "available": ocr_complete(seeded) or ocr_complete(bundled),
            "bundled": ocr_complete(bundled),
            "seeded": ocr_complete(seeded),
            "bundled_dir": str(bundled),
            "cache_dir": str(seeded),
            "engine": OCR_ENGINE_LABEL,
            "license": OCR_SOURCE["license"],
            "languages": list(SUPPORTED_LANGUAGES),
            "extensions": sorted(IMAGE_KINDS),
            "max_dimension": int(config.config.get("ocr_max_dimension") or DEFAULT_MAX_DIMENSION),
            "min_confidence": float(config.config.get("ocr_min_confidence") or 0.0),
            "has_model": bool(llm_loaded()),
        }

    def reader(self):
        if self._reader is not None:
            return self._reader
        if self._error:
            raise OcrUnavailable(self._error)
        try:
            from rapidocr import RapidOCR
        except Exception as exc:  # pragma: no cover - depends on the install
            self._error = (
                "The OCR engine (rapidocr) is not installed in this build. "
                "Reinstall LocalShelf or run 'pip install rapidocr==3.10.0' in the "
                f"engine environment. Details: {exc}"
            )
            raise OcrUnavailable(self._error) from exc

        model_dir = ensure_ocr_model()
        if model_dir is None:
            self._error = (
                f"No OCR weights at '{bundled_ocr_dir()}' and no usable copy at "
                f"'{config.ocr_cache_dir / OCR_DIRNAME}'. LocalShelf ships these "
                "models inside the app, so this usually means the installation is incomplete."
            )
            raise OcrUnavailable(self._error)

        language = str(config.config.get("ocr_language") or "en").strip().lower()
        params: dict[str, Any] = {
            # Explicit local paths are the whole point: rapidocr only reaches the
            # network when model_path is unset, and here it never is.
            "Det.model_path": str(model_dir / "PP-OCRv6_det_small.onnx"),
            "Cls.model_path": str(model_dir / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
            "Rec.model_path": str(model_dir / "PP-OCRv6_rec_small.onnx"),
            "Global.log_level": "error",
        }
        if language in SUPPORTED_LANGUAGES:
            params["Rec.lang_type"] = language
        try:
            self._reader = RapidOCR(params=params)
        except Exception as exc:
            self._error = f"The OCR models could not be loaded from '{model_dir}'. Details: {exc}"
            raise OcrUnavailable(self._error) from exc
        return self._reader

    # ------------------------------------------------------------------ recognise
    def recognize(self, path: Path) -> dict[str, Any]:
        """Run OCR on an image file and return text, per-line boxes and timing."""
        image = _prepare_image(path)
        width, height = image.size
        started = time.perf_counter()
        result = self.reader()(_to_array(image))
        elapsed_ms = int((time.perf_counter() - started) * 1000)

        texts = list(getattr(result, "txts", None) or [])
        scores = list(getattr(result, "scores", None) or [])
        boxes = getattr(result, "boxes", None)
        minimum = float(config.config.get("ocr_min_confidence") or 0.0)

        lines: list[dict[str, Any]] = []
        for index, text in enumerate(texts):
            score = float(scores[index]) if index < len(scores) else 1.0
            if score < minimum:
                continue
            box = None
            if boxes is not None and index < len(boxes):
                box = [[round(float(value), 1) for value in point] for point in boxes[index]]
            lines.append({"text": str(text).strip(), "confidence": round(score, 3), "box": box})

        if not lines and texts:  # never lose everything to the threshold
            lines = [
                {
                    "text": str(text).strip(),
                    "confidence": round(float(scores[index]) if index < len(scores) else 1.0, 3),
                    "box": None,
                }
                for index, text in enumerate(texts)
            ]

        lines = [line for line in lines if line["text"]]
        confidence = round(sum(line["confidence"] for line in lines) / len(lines), 3) if lines else 0.0
        return {
            "lines": lines,
            "text": "\n".join(line["text"] for line in lines),
            "confidence": confidence,
            "width": width,
            "height": height,
            "elapsed_ms": elapsed_ms,
            "thumbnail": _thumbnail(image),
        }

    # -------------------------------------------------------------------- capture
    def extract(self, data: bytes, filename: str) -> dict[str, Any]:
        """Save the original, OCR it, and return an editable Markdown draft."""
        if not data:
            raise ValueError("The uploaded image is empty.")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError(
                f"That image is {len(data) / 1024**2:.1f} MB; the limit is "
                f"{MAX_UPLOAD_BYTES // 1024**2} MB."
            )
        suffix = Path(filename).suffix.lower() or ".png"
        if suffix not in IMAGE_KINDS:
            raise ValueError(f"Unsupported image type '{suffix}'.")

        capture_id = hashlib.sha1(data).hexdigest()
        directory = config.captures_dir
        directory.mkdir(parents=True, exist_ok=True)
        image_path = directory / f"{capture_id}{suffix}"
        if not image_path.is_file():
            image_path.write_bytes(data)

        recognized = self.recognize(image_path)
        text = recognized["text"].strip()
        if not text:
            raise ValueError(
                "No text was found in this image. Try a sharper photo, more light, "
                "or crop to the printed area."
            )

        title = _title_for(text, Path(filename).stem or "Capture")
        structured, structured_note = self._line_items(text)
        markdown = render_markdown(
            source_name=Path(filename).name,
            title=title,
            text=text,
            confidence=recognized["confidence"],
            structured=structured,
        )
        warnings: list[str] = []
        if recognized["confidence"] < float(config.config.get("ocr_min_confidence") or 0):
            warnings.append("Low confidence — check the text before adding it.")
        if structured_note:
            warnings.append(structured_note)

        return {
            "capture_id": capture_id,
            "image": str(image_path),
            "image_name": image_path.name,
            "source_name": Path(filename).name,
            "markdown": markdown,
            "text": text,
            "confidence": recognized["confidence"],
            "lines": len(recognized["lines"]),
            "width": recognized["width"],
            "height": recognized["height"],
            "elapsed_ms": recognized["elapsed_ms"],
            "thumbnail": recognized["thumbnail"],
            "structured": bool(structured),
            "warnings": warnings,
        }

    def _line_items(self, text: str) -> tuple[str | None, str | None]:
        """Optional one-shot structuring; the raw text never depends on it."""
        if not _config_bool("ocr_structure_with_llm", True):
            return None, None
        if not llm_loaded():
            return None, None
        from llm_client import llm

        try:
            reply = llm.complete(
                [
                    {"role": "system", "content": LINE_ITEMS_PROMPT},
                    {"role": "user", "content": text[:4000]},
                ],
                max_tokens=320,
            )
        except Exception as exc:  # noqa: BLE001 - structuring is a bonus, never a blocker
            return None, f"Line items were skipped ({type(exc).__name__}); the raw text is complete."
        reply = (reply or "").strip()
        if not reply or reply.upper().startswith("NONE") or "|" not in reply:
            return None, None
        return reply, None

    # ------------------------------------------------------------------ storage
    def capture_path(self, capture_id: str) -> Path | None:
        if not CAPTURE_ID.match(capture_id or ""):
            raise ValueError("That capture id is not valid.")
        directory = config.captures_dir
        for suffix in IMAGE_KINDS:
            candidate = directory / f"{capture_id}{suffix}"
            if candidate.is_file():
                return candidate
        return None

    def write_markdown(self, capture_id: str, markdown: str) -> Path:
        if not CAPTURE_ID.match(capture_id or ""):
            raise ValueError("That capture id is not valid.")
        body = markdown.replace("\r\n", "\n").strip()
        if not body:
            raise ValueError("The Markdown is empty; nothing was added to the shelf.")
        directory = config.captures_dir
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{capture_id}.md"
        target.write_text(body + "\n", encoding="utf-8")
        return target


def llm_loaded() -> bool:
    """True only for a real local model, not the deterministic mock engine."""
    from llm_client import llm

    return bool(llm.status.get("loaded"))


def _to_array(image):
    import numpy as np

    return np.asarray(image)


def _title_for(text: str, fallback: str) -> str:
    for raw in text.splitlines():
        candidate = " ".join(raw.split()).strip(" -–—:·|")
        if len(candidate) >= 3:
            return candidate[:72]
    return fallback[:72]


ocr = OcrEngine()
