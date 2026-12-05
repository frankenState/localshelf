# LocalShelf in a container: the Python engine plus the static UI.
#
# Python 3.13, not 3.14: onnxruntime and fastembed publish wheels for 3.13 but
# not yet for 3.14, and the image must not compile anything.
#
#   docker compose up --build      → http://127.0.0.1:1420
#
# Data (config.json, workspace.db, tables.duckdb, models, caches) lives in the
# /data volume, never in the image.

FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOCALSHELF_ROOT=/data \
    HF_HUB_OFFLINE=1

# opencv-python-headless still needs glib; libgomp is onnxruntime's OpenMP.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend backend
COPY frontend frontend
COPY scripts scripts

RUN useradd --create-home --uid 10001 shelf \
    && mkdir -p /data \
    && chown -R shelf:shelf /data /app
USER shelf

EXPOSE 8765 1420

# --system: dependencies are installed for the system interpreter, not a venv.
# --bind 0.0.0.0: reachable through the published ports on the host.
CMD ["python", "scripts/localshelf.py", "--mode", "local", "--system", \
     "--bind", "0.0.0.0", "--port", "1420", "--engine-port", "8765"]
