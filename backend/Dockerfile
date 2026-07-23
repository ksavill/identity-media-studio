# Build context is the REPO ROOT (see compose.yml). Compose uses target `full` for both
# API and worker so they share one image containing the frontend, local engine stack,
# and the Studio-native RVC runtime.

# ---------- frontend build ----------
FROM node:22-slim AS webbuild
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
# npm install (not ci): Windows-generated lockfiles repeatedly omit Linux-only
# optional deps (npm/cli#4828 family), which makes `npm ci` fail in this stage.
RUN npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- shared python base ----------
# Dependencies install from lockfile FIRST (cached layer), project source last —
# source-only changes rebuild in seconds instead of re-downloading the ML stack.
FROM python:3.12-slim AS pybase
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock backend/alembic.ini ./

# ---------- api ----------
FROM pybase AS api
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/alembic ./alembic
COPY backend/src ./src
RUN uv pip install --python /app/.venv/bin/python --no-deps .
COPY --from=webbuild /web/dist /app/frontend-dist
ENV STUDIO_FRONTEND_DIST=/app/frontend-dist
EXPOSE 8100
CMD ["/bin/sh", "-c", "/app/.venv/bin/alembic upgrade head && exec /app/.venv/bin/uvicorn studio.api.app:app --factory --host 0.0.0.0 --port 8100"]

# ---------- main GPU engine dependency base ----------
# Keep source code out of this stage. The complete image adds the very large, stable
# RVC tree on top of it, then adds frequently-changing application code last. That
# makes normal UI/backend rebuilds export only small layers instead of recopying RVC.
FROM pybase AS enginebase
# demucs pulls diffq, which has no Linux wheel and compiles a C extension.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN uv sync --frozen --no-dev --no-install-project --extra engines
# ctranslate2 (faster-whisper) and onnxruntime-gpu locate CUDA libs from the pip-
# installed nvidia-* packages that ship with the Linux torch 2.6 CUDA build.
ENV LD_LIBRARY_PATH=/app/.venv/lib/python3.12/site-packages/nvidia/cudnn/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cublas/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cuda_runtime/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cuda_nvrtc/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cufft/lib:/app/.venv/lib/python3.12/site-packages/nvidia/curand/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cusolver/lib:/app/.venv/lib/python3.12/site-packages/nvidia/cusparse/lib:/app/.venv/lib/python3.12/site-packages/nvidia/nvjitlink/lib
ENV HF_HOME=/models/hf
ENV STUDIO_RVC_MODEL_DIR=/opt/studio-rvc/models

# ---------- native RVC model bundle ----------
# Code and dependencies are part of Studio's normal locked environment. Only the
# checksum-pinned neural assets are staged under /opt; no external source checkout,
# second virtualenv, or core.py command surface is present in the image.
FROM enginebase AS nativebase
COPY backend/src/studio/rvc_native /tmp/studio-native-src/studio/rvc_native
RUN --mount=type=cache,target=/root/.cache/studio-rvc \
    PYTHONPATH=/tmp/studio-native-src /app/.venv/bin/python -m studio.rvc_native.models \
      --training --root /root/.cache/studio-rvc \
    && mkdir -p /opt/studio-rvc \
    && cp -a /root/.cache/studio-rvc /opt/studio-rvc/models \
    && rm -rf /tmp/studio-native-src \
    && /app/.venv/bin/python -c "import faiss, torch; print(torch.__version__, faiss.__version__)"

# ---------- standalone worker target ----------
FROM nativebase AS worker
COPY backend/alembic ./alembic
COPY backend/src ./src
RUN uv pip install --python /app/.venv/bin/python --no-deps .
EXPOSE 8101
CMD ["/app/.venv/bin/studio-worker"]

# ---------- complete deployment image ----------
# Both Compose services use this image. Docker stores the large engine/RVC layers once;
# the API validates uploads on CPU while only the worker receives GPU access. App source
# and the frontend intentionally stay last so ordinary edits rebuild quickly.
FROM nativebase AS full
COPY backend/alembic ./alembic
COPY backend/src ./src
RUN uv pip install --python /app/.venv/bin/python --no-deps .
COPY --from=webbuild /web/dist /app/frontend-dist
ENV STUDIO_FRONTEND_DIST=/app/frontend-dist
EXPOSE 8100 8101
CMD ["/app/.venv/bin/studio-worker"]
