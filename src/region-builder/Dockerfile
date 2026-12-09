# Same base as data-collector (it reuses that code). Built from src/ (see docker-shell.sh), so it can copy
# data-collector and routing-graph files too; Dockerfile.dockerignore keeps the rest of src/ out of the build.
FROM python:3.12-slim-bookworm

ARG DEBIAN_PACKAGES="build-essential osmium-tool"
ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv
ENV MPLCONFIGDIR=/tmp/matplotlib

RUN set -ex; \
    apt-get update && \
    apt-get install -y --no-install-recommends $DEBIAN_PACKAGES && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir uv && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /src/region-builder /.venv && chown -R app:app /src /.venv

USER app
WORKDIR /src/region-builder

# Libraries first (cached), then the code
COPY --chown=app:app region-builder/pyproject.toml region-builder/uv.lock ./
RUN uv sync --frozen
COPY --chown=app:app data-collector/cli.py /src/data-collector/cli.py
COPY --chown=app:app data-collector/configs /src/data-collector/configs
COPY --chown=app:app routing-graph/build_graph.py routing-graph/attributes.py routing-graph/tiles.py /src/routing-graph/
COPY --chown=app:app region-builder/ ./

ENTRYPOINT ["/bin/bash", "docker-entrypoint.sh"]
