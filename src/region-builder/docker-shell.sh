#!/bin/bash
# Opens the region builder. No args: a shell, then python cli.py ... ; with args: runs them, e.g.
#   sh docker-shell.sh cli.py --region city_ma_cambridge --bbox -71.16 42.35 -71.06 42.40
set -e
export IMAGE_NAME="greenpath-region-builder"
export SRC_DIR=$(cd .. && pwd)                        # src/: the image also uses data-collector and routing-graph code
export ENV_FILE=$SRC_DIR/../.env                      # GREENPATH_BUCKET, GOOGLE_CLOUD_PROJECT
export OSM_DIR=$(pwd)/../../../persistent-folder/osm  # the same local cache of state OSM files as data-collector

docker build -t $IMAGE_NAME -f Dockerfile "$SRC_DIR"
docker run --rm --name $IMAGE_NAME -ti \
-v "$SRC_DIR":/src \
-v "$OSM_DIR":/src/region-builder/tmp \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
$IMAGE_NAME "$@"
