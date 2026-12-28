#!/bin/bash
# Bulk building (bulk.py, batch_score.py) on Cloud Run jobs or Spot VMs next to the GPU. From src/region-builder:
#   sh bulk-run.sh setup                        build the two images and create or update the three jobs
#   sh bulk-run.sh plan REGION STATE [MAX]      e.g. plan state_ri rhode-island
#   sh bulk-run.sh crop REGION [TASKS]          default 12, at most one task per chunk; run again to finish failed chunks
#   sh bulk-run.sh finish REGION
#   sh bulk-run.sh score REGION                 one GPU; packs in, scores/<model>.parquet out
#   sh bulk-run.sh spot-crop REGION [VMS]       crop on Spot VMs (Google Cloud Batch), 16 tasks a VM; default 7 VMs
#   sh bulk-run.sh spot-score REGION            score on one Spot GPU VM
# .env needs GOOGLE_CLOUD_PROJECT and GREENPATH_BULK_BUCKET, a bucket in LOCATION that the account below can write.
# The images have their own tags, so the jobs and the service that are live keep theirs.

set -e
export $(grep -E '^(GOOGLE_CLOUD_PROJECT|GREENPATH_BULK_BUCKET)=' "$(pwd)/../../.env")
PROJECT=$GOOGLE_CLOUD_PROJECT
BUCKET=${GREENPATH_BULK_BUCKET:?add GREENPATH_BULK_BUCKET to .env}
LOCATION=us-east4
ACCOUNT="greenpath-region-builder@$PROJECT.iam.gserviceaccount.com"
REPO="us-central1-docker.pkg.dev/$PROJECT/greenpath"
CROP_IMAGE="$REPO/greenpath-region-builder:bulk"
SCORE_IMAGE="$REPO/greenpath-model-service:batch"
MODEL_IMAGE="$REPO/greenpath-model-service:${MODEL_TAG:-v4}"     # the live service's image: the batch one adds two files to it
ENV="GREENPATH_BUCKET=$BUCKET,GOOGLE_CLOUD_PROJECT=$PROJECT"

run() {          # run JOB TASKS ARG...
    local job=$1 tasks=$2
    shift 2
    echo ">> $job, $tasks task(s): $*"
    gcloud run jobs execute "$job" --project "$PROJECT" --region "$LOCATION" --tasks "$tasks" --args="$(IFS=,; echo "$*")" --wait
}

build() {        # build FOLDER IMAGE
    gcloud builds submit "$1" --project "$PROJECT" --tag "$2"
}

# Spot VMs cost a fraction of Cloud Run but can be taken back at any time. Batch then starts the task again: cropping
# skips the chunks already done and scoring carries on from its saved parts.
spot() {         # spot NAME, with IMAGE COMMANDS VARIABLES TASKS PER_VM CPU MEMORY MACHINE DISK GPU set
    local job
    job="$(echo "$1" | tr _ -)-$(date +%m%d-%H%M%S)"
    echo ">> $job on $MACHINE (Spot), $TASKS task(s)"
    gcloud batch jobs submit "$job" --project "$PROJECT" --location "$LOCATION" --config - <<EOF
{
  "taskGroups": [{
    "taskCount": $TASKS, "parallelism": $TASKS, "taskCountPerNode": $PER_VM,
    "taskSpec": {
      "runnables": [{"container": {"imageUri": "$IMAGE", "commands": $COMMANDS}}],
      "environment": {"variables": {"GREENPATH_BUCKET": "$BUCKET", "GOOGLE_CLOUD_PROJECT": "$PROJECT", $VARIABLES}},
      "computeResource": {"cpuMilli": $CPU, "memoryMib": $MEMORY},
      "maxRetryCount": 10,
      "maxRunDuration": "43200s"
    }
  }],
  "allocationPolicy": {
    "instances": [{"installGpuDrivers": $GPU, "policy": {"machineType": "$MACHINE", "provisioningModel": "SPOT",
                   "bootDisk": {"type": "pd-balanced", "sizeGb": $DISK}}}],
    "serviceAccount": {"email": "$ACCOUNT"}
  },
  "logsPolicy": {"destination": "CLOUD_LOGGING"}
}
EOF
}

case "$1" in
setup)
    CONTEXT=$(mktemp -d)
    trap 'rm -rf "$CONTEXT"' EXIT
    mkdir -p "$CONTEXT/crop/region-builder" "$CONTEXT/crop/data-collector" "$CONTEXT/crop/routing-graph" "$CONTEXT/score"
    rsync -a --exclude tmp --exclude .venv --exclude __pycache__ ./ "$CONTEXT/crop/region-builder/"
    cp -R ../data-collector/cli.py ../data-collector/configs "$CONTEXT/crop/data-collector/"
    cp ../routing-graph/build_graph.py ../routing-graph/attributes.py ../routing-graph/tiles.py "$CONTEXT/crop/routing-graph/"
    cp Dockerfile "$CONTEXT/crop/Dockerfile"
    build "$CONTEXT/crop" "$CROP_IMAGE"
    cp ../model-service/scorer.py ../model-service/batch_score.py "$CONTEXT/score/"
    printf 'FROM %s\nCOPY --chown=app:app scorer.py batch_score.py ./\n' "$MODEL_IMAGE" > "$CONTEXT/score/Dockerfile"
    build "$CONTEXT/score" "$SCORE_IMAGE"

    COMMON="--project=$PROJECT --region=$LOCATION --service-account=$ACCOUNT"
    gcloud run jobs deploy greenpath-bulk-plan --image="$CROP_IMAGE" $COMMON --set-env-vars="$ENV" --args=bulk.py,--help \
        --cpu=4 --memory=16Gi --task-timeout=2h --max-retries=1
    gcloud run jobs deploy greenpath-bulk-crop --image="$CROP_IMAGE" $COMMON --set-env-vars="$ENV" --args=bulk.py,--help \
        --cpu=1 --memory=4Gi --task-timeout=6h --max-retries=2
    gcloud run jobs deploy greenpath-bulk-score --image="$SCORE_IMAGE" $COMMON --args=python,batch_score.py,--help \
        --set-env-vars="$ENV,DATASETS=none,IMAGE_FORMAT=webp,TORCH_THREADS=8" --cpu=8 --memory=32Gi \
        --gpu=1 --gpu-type=nvidia-l4 --no-gpu-zonal-redundancy --task-timeout=1h --max-retries=5
    ;;
plan)
    [ $# -ge 3 ] || { echo "Usage: sh bulk-run.sh plan REGION STATE [MAX_CELLS]"; exit 1; }
    run greenpath-bulk-plan 1 bulk.py plan --region "$2" --state "$3" ${4:+--max-cells "$4"}
    ;;
crop)
    run greenpath-bulk-crop "${3:-12}" bulk.py crop --region "$2"
    ;;
finish)
    run greenpath-bulk-plan 1 bulk.py finish --region "$2"
    ;;
score)
    # also the fallback when spot-score gets no VM. A region longer than the task timeout carries on in the next retry.
    run greenpath-bulk-score 1 python batch_score.py "$2"
    ;;
spot-crop)
    [ $# -ge 2 ] || { echo "Usage: sh bulk-run.sh spot-crop REGION [VMS]"; exit 1; }
    # Batch runs at most 20 tasks on one VM, so a bigger machine type would sit partly idle
    # GDAL sizes its cache from the whole VM's memory, not the task's share: hold it to what a 4 GiB job got
    PER_VM=16 TASKS=$((${3:-7} * 16)) CPU=1000 MEMORY=3800 MACHINE=n2-standard-16 DISK=30 GPU=false
    IMAGE=$CROP_IMAGE COMMANDS="[\"bulk.py\", \"crop\", \"--region\", \"$2\"]" VARIABLES='"GDAL_CACHEMAX": "200"'
    spot "crop-$2"
    ;;
spot-score)
    [ $# -ge 2 ] || { echo "Usage: sh bulk-run.sh spot-score REGION"; exit 1; }
    PER_VM=1 TASKS=1 CPU=8000 MEMORY=30000 MACHINE=g2-standard-8 DISK=100 GPU=true
    # Batch replaces a GPU container's entrypoint with its own, so the image's Python environment is not switched on
    IMAGE=$SCORE_IMAGE COMMANDS="[\"/.venv/bin/python\", \"batch_score.py\", \"$2\"]"
    VARIABLES='"DATASETS": "none", "IMAGE_FORMAT": "webp", "TORCH_THREADS": "8"'
    spot "score-$2"
    ;;
*)
    sed -n '2,13p' "$0"
    exit 1
    ;;
esac
