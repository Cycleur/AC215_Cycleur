#!/bin/sh
# Packs package/ into trainer.tar.gz and uploads it to gs://<bucket>/trainer/greenpath-trainer.tar.gz, where the
# pipeline's training step (workflow/model.py) picks it up. Rerun after changing the training code.
# Run on the host with gcloud logged in: sh package-trainer.sh
set -e
cd "$(dirname "$0")"

# Read only the bucket line from the repo-root .env, never the tokens
GCS_BUCKET_NAME=$(grep -E '^GREENPATH_BUCKET=' ../../.env | cut -d= -f2- | tr -d "\"' ")

rm -f trainer.tar trainer.tar.gz
COPYFILE_DISABLE=1 tar --exclude='__pycache__' --exclude='*.egg-info' --exclude='.DS_Store' -cvf trainer.tar package
gzip trainer.tar
gcloud storage cp trainer.tar.gz "gs://$GCS_BUCKET_NAME/trainer/greenpath-trainer.tar.gz"
