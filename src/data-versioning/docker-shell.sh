#!/bin/bash
# Build the image and open a shell with DVC installed: sh docker-shell.sh
# Unlike the tutorial it mounts the whole repo, because DVC needs the .git in the root, and uses your gcloud login (ADC,
# mounted read-only) instead of a service account key. The bucket is not mounted, so no fuse or --privileged.
# Run git commit, tag and push on the host; the container only runs python cli.py and dvc.

set -e

export IMAGE_NAME="greenpath-data-versioning"
export REPO_DIR=$(cd ../.. && pwd)          # repo root
export ENV_FILE=$REPO_DIR/.env               # not in git

# Build the image (host architecture)
docker build -t $IMAGE_NAME -f Dockerfile .

# The repo is mounted at /app and the shell starts in src/data-versioning, so downloads and the .dvc file land in this
# folder on the host. gcsfs and DVC find the read-only gcloud login on their own.
docker run --rm --name $IMAGE_NAME -ti \
-v "$REPO_DIR":/app \
-w /app/src/data-versioning \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
$IMAGE_NAME
