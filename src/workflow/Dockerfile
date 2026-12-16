# Local image for defining, compiling and submitting the Vertex pipeline; it is not a pipeline step itself.
# No gcloud or key inside: identity comes from the mounted gcloud login (ADC).

FROM python:3.12-slim-bookworm

ARG DEBIAN_PACKAGES="build-essential git curl wget unzip gzip"

# Unbuffered output, so logs show up live
ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

# uv installs the packages into /.venv
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv

# System packages and uv, plus a non-root app user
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

# Dependencies first, so code changes reuse the cached layer
COPY --chown=app:app pyproject.toml uv.lock* ./
RUN uv sync --frozen

# Then the code, minus what .dockerignore lists
COPY --chown=app:app . ./

ENTRYPOINT ["/bin/bash","docker-entrypoint.sh"]
