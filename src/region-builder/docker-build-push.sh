#!/bin/bash
# Builds the region builder's image in Cloud Build and pushes it to Artifact Registry, for the Cloud Run jobs (cloud-run.sh).
# Run it from src/region-builder after changing the code, then `sh cloud-run.sh setup` so the jobs use the new image.
# Built in the cloud because the jobs run on amd64 machines (a Mac builds arm64). Only what the Dockerfile copies is
# uploaded: this folder, and data-collector's cli.py and configs and three routing-graph files, in a temporary folder
# laid out like src/.

set -e

# Only take the project name line from .env (don't read tokens)
export $(grep '^GOOGLE_CLOUD_PROJECT=' "$(pwd)/../../.env")
IMAGE_URI="us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/greenpath/greenpath-region-builder:latest"

CONTEXT=$(mktemp -d)
trap 'rm -rf "$CONTEXT"' EXIT
mkdir -p "$CONTEXT/region-builder" "$CONTEXT/data-collector" "$CONTEXT/routing-graph"
rsync -a --exclude tmp --exclude .venv --exclude __pycache__ ./ "$CONTEXT/region-builder/"
cp -R ../data-collector/cli.py ../data-collector/configs "$CONTEXT/data-collector/"
cp ../routing-graph/build_graph.py ../routing-graph/attributes.py ../routing-graph/tiles.py "$CONTEXT/routing-graph/"
cp Dockerfile "$CONTEXT/Dockerfile"            # Cloud Build takes the Dockerfile at the top of the folder

gcloud builds submit "$CONTEXT" --project "$GOOGLE_CLOUD_PROJECT" --region us-central1 --tag "$IMAGE_URI"
echo "Pushed $IMAGE_URI. Next: sh cloud-run.sh setup"
