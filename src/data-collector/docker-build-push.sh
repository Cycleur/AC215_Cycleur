#!/bin/bash
# Build the image for linux/amd64 and push it to the project's Artifact Registry.
# Vertex pulls the image by name, so rerun this after code changes you want the pipeline to use.
#
# One-time setup:
#   gcloud artifacts repositories create greenpath --repository-format=docker --location=us-central1   # once per project
#   gcloud auth configure-docker us-central1-docker.pkg.dev                                            # once per person

set -e

# Read only the project id from .env, never the tokens.
export $(grep '^GOOGLE_CLOUD_PROJECT=' "$(pwd)/../../.env")

export IMAGE_NAME="greenpath-data-collector"
export IMAGE_URI="us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/greenpath/$IMAGE_NAME"

# Vertex runs amd64; on Apple silicon this build is emulated and slower than docker-shell.sh.
docker build --platform linux/amd64 -t $IMAGE_URI:latest --push -f Dockerfile .

echo "Pushed $IMAGE_URI:latest"
