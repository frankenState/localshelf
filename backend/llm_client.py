"""Local inference: llama-cpp-python (GGUF), Ollama REST fallback, or mock mode."""

from __future__ import annotations

import gc
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Iterator

import psutil

from config_manager import config


class LlmError(RuntimeError):
    pass


def _ram_mb() -> float:
    return psutil.Process().memory_info().rss / (1024 * 1024)


def estimate_model_ram(path: Path) -> float:
    """Q4_K_M needs roughly the weights plus KV cache headroom."""
    size_mb = path.stat().st_size / (1024 * 1024)
    return round(size_mb * 1.18 + 420, 0)


class LlmClient:
    def __init__(self) -> None:
        self._llm = None
        self._model_path: str = ""
        self._engine = "none"
        # Re-entrant: load() holds the lock and calls unload(), which takes it
        # again. A plain Lock deadlocked every /models/load request.
        self._lock = threading.RLock()
        self._mock = False

    # ------------------------------------------------------------------ lifecycle
    def set_mock(self, enabled: bool) -> None:
        self._mock = enabled
        if enabled:
            self.unload()
            self._engine = "mock"

    @property
    def status(self) -> dict[str, Any]:
        path = self._model_path or config.config.get("model_path") or ""
        name = Path(path).name if path else "No model loaded"
        return {
            "engine": "mock" if self._mock else self._engine,
            "model": name,
            "model_path": path,
            "loaded": self._llm is not None,
            "rss_mb": round(_ram_mb(), 0),
            "ollama_available": self._ollama_available(),
        }

    @staticmethod
    def _ollama_available() -> bool:
        try:
            import urllib.request

            url = config.config.get("ollama_url", "http://127.0.0.1:11434") + "/api/tags"
            with urllib.request.urlopen(url, timeout=0.6) as response:
                return response.status == 200
        except Exception:
            return False

    def load(self, model_path: str, n_ctx: int | None = None) -> dict[str, Any]:
        path = Path(model_path)
        if not path.exists():
            raise FileNotFoundError(model_path)
        if path.suffix.lower() != ".gguf":
            raise ValueError("Only .gguf model files can be loaded.")
        with self._lock:
            self.unload()
            try:
                from llama_cpp import Llama
            except Exception as exc:  # pragma: no cover - depends on wheel
                raise LlmError(
                    "llama-cpp-python is not installed in this build. Install the "
                    f"CPU wheel (see requirements-llm.txt) or run Ollama instead. ({exc})"
                ) from exc
            self._llm = Llama(
                model_path=str(path),
                n_ctx=int(n_ctx or config.config["n_ctx"]),
                n_threads=int(config.config["n_threads"]),
                n_batch=256,
                n_gpu_layers=0,
                use_mlock=False,
                verbose=False,
            )
            self._model_path = str(path)
            self._engine = "llama_cpp"
            config.update({"model_path": str(path)})
        return self.status

    def unload(self) -> dict[str, Any]:
        with self._lock:
            if self._llm is not None:
                try:
                    self._llm.close()
                except Exception:
                    pass
                self._llm = None
            gc.collect()
        return self.status

    # -------------------------------------------------------------------- streams
    def stream(
        self,
        messages: list[dict[str, str]],
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> Iterator[str]:
        temperature = float(
            config.config["temperature"] if temperature is None else temperature
        )
        max_tokens = int(config.config["max_tokens"] if max_tokens is None else max_tokens)

        if self._mock:
            yield from self._mock_stream(messages)
            return

        if self._llm is not None:
            for part in self._llm.create_chat_completion(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=True,
            ):
                delta = part["choices"][0].get("delta", {}).get("content")
                if delta:
                    yield delta
            return

        if self._ollama_available():
            yield from self._ollama_stream(messages, temperature, max_tokens)
            return

        known = config.config.get("model_path") or ""
        if known:
            raise LlmError(
                f"The model '{Path(known).name}' is not loaded. Open Models & Hardware "
                "and press Load, start Ollama, or launch the engine with --mock-llm "
                "for a demo."
            )
        raise LlmError(
            "No inference engine is ready. Open Models & Hardware, import a .gguf "
            "model and press Load, start Ollama, or launch the engine with "
            "--mock-llm for a demo."
        )

    def complete(self, messages: list[dict[str, str]], max_tokens: int = 256) -> str:
        return "".join(self.stream(messages, temperature=0.0, max_tokens=max_tokens))

    # ----------------------------------------------------------------------- ollama
    def _ollama_stream(
        self, messages: list[dict[str, str]], temperature: float, max_tokens: int
    ) -> Iterator[str]:
        import urllib.request

        base = config.config.get("ollama_url", "http://127.0.0.1:11434")
        model = config.config.get("ollama_model") or "qwen2.5:3b-instruct-q4_K_M"
        body = json.dumps(
            {
                "model": model,
                "messages": messages,
                "stream": True,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            base.rstrip("/") + "/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        self._engine = "ollama"
        with urllib.request.urlopen(request, timeout=300) as response:
            for line in response:
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except ValueError:
                    continue
                piece = payload.get("message", {}).get("content")
                if piece:
                    yield piece
                if payload.get("done"):
                    break

    # ------------------------------------------------------------------------- mock
    def _mock_stream(self, messages: list[dict[str, str]]) -> Iterator[str]:
        """Deterministic stream so the SSE pipeline is testable without a model."""
        system = " ".join(m.get("content", "") for m in messages if m["role"] == "system")
        user = next(
            (m["content"] for m in reversed(messages) if m["role"] == "user"), ""
        )

        if "DuckDB" in system:
            match = re.search(r"TABLE (\w+)", system)
            table = match.group(1) if match else None
            if table:
                reply = (
                    "```sql\n"
                    f'SELECT * FROM "{table}" LIMIT 5;\n'
                    "```\n"
                    f"The preview above returns the first rows of `{table}`. "
                    "(engine: mock)"
                )
            else:  # pragma: no cover - only when no tables exist
                reply = "No queryable tables are indexed yet. (engine: mock)"
        else:
            cited = len(re.findall(r"^\s*\[(\d+)\]", system, re.MULTILINE))
            reply = (
                f"Mock engine reply for: \"{user[:120]}\". "
                f"{cited} context block(s) were retrieved for this turn. "
                "Import a .gguf model in Models & Hardware for real answers."
            )

        for token in re.findall(r"\S+\s*", reply):
            time.sleep(0.012)
            yield token


llm = LlmClient()
