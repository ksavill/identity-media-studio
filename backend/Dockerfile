# Build context is the REPO ROOT (see compose.yml). Compose uses target `full` for both
# API and worker so they share one image containing the frontend, local engine stack,
# and the Studio-native RVC runtime.

# ---------- frontend build ----------
FROM node:22-slim@sha256:6c74791e557ce11fc957704f6d4fe134a7bc8d6f5ca4403205b2966bd488f6b3 AS webbuild
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- shared runtime base ----------
# Runtime tools are shared by the API and worker; installers and compilers are not.
FROM python:3.12-slim@sha256:57cd7c3a7a273101a6485ba99423ee568157882804b1124b4dd04266317710de AS runtimebase
ENV PYTHONDONTWRITEBYTECODE=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
      bubblewrap ffmpeg fonts-dejavu-core postgresql-client \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 studio \
    && useradd --uid 10001 --gid studio --no-create-home --shell /usr/sbin/nologin studio \
    && mkdir -p /data /models \
    && chown studio:studio /data /models
WORKDIR /app

FROM runtimebase AS uvbase
COPY --from=ghcr.io/astral-sh/uv:0.11.33@sha256:77280f2f771df71f90786c314fe1bbc1e023feac652969bbf139c280babf2eb7 /uv /uvx /bin/
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY backend/pyproject.toml backend/uv.lock backend/alembic.ini ./

# ---------- dependency and package builders ----------
FROM uvbase AS apibuilder
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra object-storage --extra backup

# demucs and insightface include extensions that may compile when a matching wheel is
# unavailable. The compiler remains in this disposable builder stage.
FROM uvbase AS enginebuilder
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project \
      --extra engines --extra object-storage --extra backup

# Build the application separately so normal source edits only replace a small wheel,
# never the multi-gigabyte dependency layer.
FROM uvbase AS projectbuilder
COPY backend/src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv build --wheel --out-dir /dist

# ---------- api ----------
FROM runtimebase AS api
COPY --from=apibuilder /app/.venv /app/.venv
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
COPY --from=projectbuilder /dist/studio-*.whl /tmp/
RUN /app/.venv/bin/python -m ensurepip --upgrade \
    && /app/.venv/bin/python -m pip install --no-compile --no-deps /tmp/studio-*.whl \
    && rm -f /tmp/studio-*.whl /app/.venv/bin/pip* \
    && rm -rf /app/.venv/lib/python3.12/site-packages/pip \
      /app/.venv/lib/python3.12/site-packages/pip-*.dist-info
COPY --from=webbuild /web/dist /app/frontend-dist
COPY docs/user /app/docs/user
ENV STUDIO_FRONTEND_DIST=/app/frontend-dist
ENV STUDIO_USER_DOCS_DIR=/app/docs/user
EXPOSE 8100
USER 10001:10001
CMD ["/bin/sh", "-c", "/app/.venv/bin/alembic upgrade head && exec /app/.venv/bin/uvicorn studio.api.app:app --factory --host 0.0.0.0 --port 8100"]

# ---------- main GPU engine dependency base ----------
# Keep source code out of this stage. The complete image adds the very large, stable
# RVC tree on top of it, then adds frequently-changing application code last. That
# makes normal UI/backend rebuilds export only small layers instead of recopying RVC.
FROM runtimebase AS enginebase
COPY --from=enginebuilder /app/.venv /app/.venv
# ctranslate2 (faster-whisper) locates CUDA libraries from the pip-installed nvidia-*
# packages that ship with the Linux torch 2.6 CUDA build.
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

# Install the small application wheel after the stable engine and RVC layers.
FROM nativebase AS appbase
# Numba-backed libraries such as librosa require a writable cache even while being
# imported. Runtime containers are read-only, but both API and worker provide /tmp
# as a bounded writable tmpfs.
ENV NUMBA_CACHE_DIR=/tmp/studio-numba-cache
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
COPY --from=projectbuilder /dist/studio-*.whl /tmp/
RUN /app/.venv/bin/python -m ensurepip --upgrade \
    && /app/.venv/bin/python -m pip install --no-compile --no-deps /tmp/studio-*.whl \
    && rm -f /tmp/studio-*.whl /app/.venv/bin/pip* \
    && rm -rf /app/.venv/lib/python3.12/site-packages/pip \
      /app/.venv/lib/python3.12/site-packages/pip-*.dist-info

# ---------- standalone worker target ----------
FROM appbase AS worker
EXPOSE 8101
USER 10001:10001
CMD ["/app/.venv/bin/studio-worker"]

# ---------- complete deployment image ----------
# Both Compose services use this image. Docker stores the large engine/RVC layers once;
# the API validates uploads on CPU while only the worker receives GPU access. App source
# and the frontend intentionally stay last so ordinary edits rebuild quickly.
FROM appbase AS full
COPY --from=webbuild /web/dist /app/frontend-dist
# In-app Help drawer + MCP resources serve these guides; keep them in the image.
COPY docs/user /app/docs/user
ENV STUDIO_FRONTEND_DIST=/app/frontend-dist
ENV STUDIO_USER_DOCS_DIR=/app/docs/user
EXPOSE 8100 8101
USER 10001:10001
CMD ["/app/.venv/bin/studio-worker"]
