# Bundled OCR weights

LocalShelf reads photos of printed text (receipts, invoices, labels, screenshots)
without any network access. These three ONNX files are the entire OCR stack and
are seeded into `<storage root>\ocr_cache\rapidocr` on first use, so the app never
downloads a model and never writes a cache to `C:`.

| File | Task | Size | SHA256 |
| --- | --- | --- | --- |
| `PP-OCRv6_det_small.onnx` | text detection | 9.5 MB | `090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f` |
| `PP-OCRv6_rec_small.onnx` | text recognition | 20.3 MB | `6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884` |
| `ch_ppocr_mobile_v2.0_cls_mobile.onnx` | 180° orientation classifier | 0.6 MB | `e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c` |

- **Engine:** `rapidocr` 3.10.0 (pure-Python wrapper, Apache-2.0), inference through
  `onnxruntime` on CPU.
- **Upstream:** `RapidAI/RapidOCR` release `v3.10.0`, paths `onnx/PP-OCRv6/det`,
  `onnx/PP-OCRv6/rec` and `onnx/PP-OCRv4/cls`.
- **Licence:** Apache-2.0 for both the engine and the converted models.
- **Languages:** one shared PP-OCRv6 small recogniser covers Latin and Chinese
  scripts (`en`, `latin`, `ch`). There is no separate English-only checkpoint.
- **Refresh:** `backend/.venv/Scripts/python backend/fetch_ocr.py` copies the files
  out of the installed wheel and verifies every digest above. No download.

The files are loaded with explicit `Det/Cls/Rec.model_path` values (see
`backend/ocr_engine.py`), because `rapidocr` only reaches for the network when a
model path is missing.
