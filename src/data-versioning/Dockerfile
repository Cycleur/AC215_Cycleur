# DVC image with git and the code. No keys or .env inside; identity is given to the container at run time.
# Unlike the tutorial there is no gcsfuse: cli.py downloads the files instead of mounting the bucket.

FROM python:3.12-slim-bookworm

# DVC needs git, since it writes the .dvc file and .gitignore
ARG DEBIAN_PACKAGES="build-essential git curl"

ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

# uv installs into /.venv, outside /app, so mounting the repo does not hide it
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

# The mounted repo is not owned by app, and git refuses such repos unless told to trust them
RUN git config --global --add safe.directory '*'

WORKDIR /app

# Dependencies first, so this layer stays cached while only code changes
COPY --chown=app:app pyproject.toml uv.lock* ./
RUN uv sync --frozen

# Then the code; .dockerignore leaves out data and caches
COPY --chown=app:app . ./

ENTRYPOINT ["/bin/bash","docker-entrypoint.sh"]
