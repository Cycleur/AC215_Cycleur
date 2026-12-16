#!/bin/bash
# Build the image and run the model service locally, as on Cloud Run, to try it before deploying.
#   sh docker-shell.sh          start the service, then open http://localhost:8080/docs; Ctrl+C to stop
#   sh docker-shell.sh bash     open a shell in the container instead
# Run python cli.py --prepare in src/deployment first. The code is not mounted, so this is exactly the image that gets
# deployed. The only difference is identity: the bucket is read with your gcloud login, mounted read-only.

set -e

export IMAGE_NAME="greenpath-model-service"
export ENV_FILE=$(pwd)/../../.env          # repo-root .env, not in git; has GREENPATH_BUCKET

# Datasets whose cells can be scored, comma separated. In the cloud, DATASETS in src/deployment/cli.py sets this.
export DATASETS="${DATASETS:-1026_Full_data}"
# Region tiles to download: webp as in the cloud, or png
export IMAGE_FORMAT="${IMAGE_FORMAT:-webp}"

if [ ! -f artifacts/best_model.pt ]; then
    echo "artifacts/ is empty: run 'python cli.py --prepare' in src/deployment first"
    exit 1
fi

# Builds for this machine's architecture
docker build -t $IMAGE_NAME -f Dockerfile .

# The gcloud login is mounted read-only into the app user's home, where Google's libraries find it
docker run --rm --name $IMAGE_NAME -ti \
-p 8080:8080 \
-v "$HOME/.config/gcloud":/home/app/.config/gcloud:ro \
--env-file "$ENV_FILE" \
-e DATASETS="$DATASETS" \
-e IMAGE_FORMAT="$IMAGE_FORMAT" \
$IMAGE_NAME "$@"
