#!/bin/bash
# Build the image and run it locally.
#   sh docker-shell.sh                                  # a shell in the container
#   sh docker-shell.sh cli.py --config ... --areas ...  # run one command, then exit
#
# Nothing secret goes into the image. Your gcloud login (ADC) is mounted read-only, so the container uses
# your own account and permissions. .env is passed with --env-file rather than sourced, since a | in the
# Mapillary token would break bash. On Vertex the job's service account and Secret Manager take over.

set -e

export IMAGE_NAME="greenpath-data-collector"
export BASE_DIR=$(pwd)
export ENV_FILE=$(pwd)/../../.env                   # repo-root .env, not in git: GREENPATH_BUCKET, MAPILLARY_TOKEN, GOOGLE_CLOUD_PROJECT
export OSM_DIR=$(pwd)/../../../persistent-folder/osm # cache of state-wide OSM extracts (a few hundred MB each), kept outside the repo

# Native architecture, so this is fast on Apple silicon too.
docker build -t $IMAGE_NAME -f Dockerfile .

# The code dir is mounted at /app, so edits to cli.py need no rebuild and QC figures land in qc/ here.
docker run --rm --name $IMAGE_NAME -ti \
-v "$BASE_DIR":/app \
-v "$OSM_DIR":/app/tmp \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
$IMAGE_NAME "$@"
