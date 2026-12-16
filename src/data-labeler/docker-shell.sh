#!/bin/bash
# Build the image and run it locally.
#   sh docker-shell.sh                                     # a shell in the container
#   sh docker-shell.sh cli.py --dataset ... --areas ...    # run one command, then exit
#
# Nothing secret goes into the image. Your gcloud login (ADC) is mounted read-only, so the bucket and Gemini
# calls use your own account; no service account key or Gemini API key is needed. .env is passed with
# --env-file. On Vertex the job's service account takes over and the pipeline sets GOOGLE_CLOUD_PROJECT.

set -e

export IMAGE_NAME="greenpath-data-labeler"
export BASE_DIR=$(pwd)
export ENV_FILE=$(pwd)/../../.env          # repo-root .env, not in git: GREENPATH_BUCKET, GOOGLE_CLOUD_PROJECT, GOOGLE_CLOUD_LOCATION

# Native architecture, so this is fast on Apple silicon too.
docker build -t $IMAGE_NAME -f Dockerfile .

# The code dir is mounted at /app, so edits to cli.py or prompts/ need no rebuild and QC figures land in qc/ here.
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
$IMAGE_NAME "$@"
