#!/bin/bash
# Build and push the frontend image from the host. Deploy it from src/deployment with `python cli.py --deploy --service frontend`.
set -e

# Read only the project ID from .env; credentials stay in the normal Docker/gcloud login.
# Strip CR from Windows .env files before forming the registry address.
export $(grep '^GOOGLE_CLOUD_PROJECT=' "$(pwd)/../../.env" | tr -d '\r')
export IMAGE_NAME="greenpath-frontend"
export IMAGE_URI="us-central1-docker.pkg.dev/$GOOGLE_CLOUD_PROJECT/greenpath/$IMAGE_NAME"
export IMAGE_TAG="${APP_IMAGE_TAG:-latest}"

# Only public Firebase web settings become build arguments; never source the whole .env.
set --
while IFS='=' read -r key value || [ -n "$key" ]; do
    case "$key" in
        NEXT_PUBLIC_FIREBASE_API_KEY|NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN|NEXT_PUBLIC_FIREBASE_PROJECT_ID|NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET|NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID|NEXT_PUBLIC_FIREBASE_APP_ID|NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID)
            value=$(printf '%s' "$value" | tr -d '\r')
            set -- "$@" --build-arg "$key=$value"
            ;;
    esac
done < "$(pwd)/../../.env"

# Cloud Run uses amd64, including when the developer's computer uses another architecture.
docker build --platform linux/amd64 -t "$IMAGE_URI:$IMAGE_TAG" --push "$@" -f Dockerfile .
echo "Pushed $IMAGE_URI:$IMAGE_TAG"
