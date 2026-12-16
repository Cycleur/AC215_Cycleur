# Image for the data collector. It holds code and dependencies only; credentials and .env are supplied at run time.

FROM python:3.12-slim-bookworm

# osmium-tool makes clip_pbf in cli.py much faster; the clip still works without it.
ARG DEBIAN_PACKAGES="build-essential git curl wget unzip gzip osmium-tool"

# Unbuffered output so logs show up live on Vertex.
ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv

# System packages and uv, plus a non-root user to run as.
RUN set -ex; \
    for i in $(seq 1 8); do mkdir -p "/usr/share/man/man${i}"; done && \
    apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends $DEBIAN_PACKAGES && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir --upgrade pip && \
    pip install uv && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app && \
    chown app:app /app && \
    mkdir -p /.venv && \
    chown app:app /.venv

USER app
WORKDIR /app

# Install dependencies before copying the code, so code-only changes reuse the cached layer.
COPY --chown=app:app pyproject.toml uv.lock* ./
RUN uv sync --frozen

COPY --chown=app:app . ./

# The mounted gcloud credentials occupy ~/.config, so give matplotlib a writable cache elsewhere.
ENV MPLCONFIGDIR=/tmp/matplotlib

ENTRYPOINT ["/bin/bash","docker-entrypoint.sh"]
