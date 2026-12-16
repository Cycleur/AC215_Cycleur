#!/bin/bash
# Build the workflow image and open a shell in it, to run python cli.py --pipeline and the like.
# Submitting uses your gcloud login (ADC), mounted read-only. As a project Owner you can submit Vertex pipelines that run
# as the greenpath-ml-workflow service account, so no key file is needed. Project, region and bucket come from .env.
# In the cloud the collect step reads the Mapillary token from Secret Manager itself.

set -e

export IMAGE_NAME="greenpath-workflow"
BASE_DIR=$(cd "$(dirname "$0")" && pwd)
ENV_FILE="$(cd "$BASE_DIR/../.." && pwd)/.env"  # repo root, independent of the caller's directory
GCLOUD_DIR="${CLOUDSDK_CONFIG:-$HOME/.config/gcloud}"

if [ ! -f "$ENV_FILE" ]; then
    echo "Missing environment file: $ENV_FILE" >&2
    exit 1
fi

cd "$BASE_DIR"
# Windows Docker needs native host paths. Keep Linux container paths such as
# /app unchanged by Git Bash's automatic argument conversion.
case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
        GCLOUD_DIR="${CLOUDSDK_CONFIG:-${APPDATA:?APPDATA is required on Windows}/gcloud}"
        BASE_DIR=$(cygpath -m "$BASE_DIR")
        ENV_FILE=$(cygpath -m "$ENV_FILE")
        GCLOUD_DIR=$(cygpath -m "$GCLOUD_DIR")
        export MSYS_NO_PATHCONV=1
        export MSYS2_ARG_CONV_EXCL='*'
        ;;
esac

# Build the image (host architecture)
docker build -t "$IMAGE_NAME" -f Dockerfile .

# Mount the code at /app, so compiled YAML lands in this folder, and the gcloud login read-only
docker run --rm --name "$IMAGE_NAME" -ti \
-v "$BASE_DIR":/app \
-v "$GCLOUD_DIR":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
"$IMAGE_NAME" "$@"
