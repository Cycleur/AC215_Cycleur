#!/bin/bash
# Build the image with Cloud Build and push it to Artifact Registry as :gpu, then deploy with
# `python cli.py --deploy --service model` in src/deployment. Rerun after --prepare or any code change.
# The image holds the model but no keys or tokens. It is built in the cloud because CUDA torch makes it several GB;
# only the code and artifacts/, about 15 MB, are uploaded. One-time setup is in data-processor/docker-build-push.sh.

set -e

# Read only the project line from .env, never the tokens
export $(grep '^GOOGLE_CLOUD_PROJECT=' "$(pwd)/../../.env")

export IMAGE_NAME="greenpath-model-service"
export IMAGE_URI="us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/greenpath/$IMAGE_NAME"

if [ ! -f artifacts/best_model.pt ]; then
    echo "artifacts/ is empty: run 'python cli.py --prepare' in src/deployment first"
    exit 1
fi

# Upload this folder minus .gcloudignore, build on amd64 and push. The :gpu tag keeps the old CPU image (:latest)
# deployable with --tag latest.
gcloud builds submit --project "$GOOGLE_CLOUD_PROJECT" --region us-central1 --tag "$IMAGE_URI:gpu" .

echo "Pushed $IMAGE_URI:gpu"
