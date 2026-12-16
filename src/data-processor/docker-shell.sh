#!/bin/bash
# Build the image and run it locally.
#   sh docker-shell.sh                                  # a shell in the container
#   sh docker-shell.sh cli.py --prepare ...             # run one command, then exit
#
# Nothing secret goes into the image. Your gcloud login (ADC) is mounted read-only, so bucket access uses your
# own account, and .env is passed with --env-file. On Vertex, gcsfs picks up the job's service account instead.

set -e

export IMAGE_NAME="greenpath-data-processor"
export BASE_DIR=$(pwd)
export ENV_FILE=$(pwd)/../../.env          # repo-root .env, not in git: GREENPATH_BUCKET, GOOGLE_CLOUD_PROJECT

docker build -t $IMAGE_NAME -f Dockerfile .

# The code dir is mounted at /app, so edits to cli.py need no rebuild and local results land in outputs/ here.
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
$IMAGE_NAME "$@"
