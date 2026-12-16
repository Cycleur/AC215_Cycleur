# Model service image for Cloud Run, with the code, the DINOv2 base weights and our trained weights in artifacts/.
# No keys or .env inside: the bucket is read with the service account on Cloud Run and the mounted gcloud login locally.

FROM python:3.12-slim-bookworm

# Unbuffered output, so logs show up live on Cloud Run
ENV DEBIAN_FRONTEND=noninteractive
ENV LANG=C.UTF-8
ENV PYTHONUNBUFFERED=1

# uv installs into /.venv; the DINOv2 weights go to the Hugging Face cache in /hf
ENV UV_LINK_MODE=copy
ENV UV_PROJECT_ENVIRONMENT=/.venv
ENV HF_HOME=/hf

# uv and a non-root app user. Only prebuilt wheels are needed, so no apt packages.
RUN set -ex; \
    pip install --no-cache-dir uv && \
    useradd -ms /bin/bash app -d /home/app -u 1000 && \
    mkdir -p /app /.venv /hf && \
    chown app:app /app /.venv /hf

USER app
WORKDIR /app

# Dependencies first, so this layer stays cached. --no-cache keeps uv's 1 GB download cache out of the image, which
# makes Cloud Run cold starts faster.
COPY --chown=app:app pyproject.toml uv.lock ./
RUN uv sync --frozen --no-cache

# Bake the DINOv2 weights (about 90 MB) into the image, so startup never depends on Hugging Face.
# The model name comes from network.py, so that file is copied first.
COPY --chown=app:app artifacts/network.py artifacts/
RUN /.venv/bin/python -c "import timm; from artifacts import network; timm.create_model(network.SOURCE, pretrained=True)"
ENV HF_HUB_OFFLINE=1

# Then the code and the remaining model files, best_model.pt and config.json
COPY --chown=app:app . ./

ENTRYPOINT ["/bin/bash","docker-entrypoint.sh"]
