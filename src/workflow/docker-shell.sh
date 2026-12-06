#!/bin/bash
# For local use: build the pipeline tool image, open a shell in the container, and run python cli.py --pipeline etc. there
#
# Identity (not in the image, only given to the container at run time):
#   - Submitting the pipeline uses your Google account: the gcloud login credentials (ADC) are mounted read-only. You are an Owner of the group project,
#     so you can submit Vertex pipelines and also let them run as the greenpath-ml-workflow service account. No service account key file needed.
#   - GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION, GREENPATH_BUCKET from .env: passed into the container with `--env-file`.
#   - In the cloud the pipeline runs as the greenpath-ml-workflow service account; the collect step gets the Mapillary token from Secret Manager itself, not needed here.

# Stop if any step fails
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

# Start the container: code folder mounted at /app (the compiled yaml shows up here too); gcloud credentials mounted read-only
docker run --rm --name "$IMAGE_NAME" -ti \
-v "$BASE_DIR":/app \
-v "$GCLOUD_DIR":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
"$IMAGE_NAME" "$@"
