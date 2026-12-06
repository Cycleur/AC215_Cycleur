#!/bin/bash
# The region builder on Cloud Run jobs: the same steps as cli.py, in the cloud, for regions too big for a laptop.
# From src/region-builder on your Mac (gcloud logged in), after `sh docker-build-push.sh` and the one-time setup in README.md:
#   sh cloud-run.sh setup                                       create or update the two jobs (again after a new image)
#   sh cloud-run.sh all REGION WEST SOUTH EAST NORTH [TASKS]    prepare, crop on TASKS tasks at once (default 16), finish
#   sh cloud-run.sh state REGION NETWORK [TASKS]                the same for a whole state: every cell under the roads of
#                                                               NETWORK (made by network-build), e.g. state_ma us_ma 32
#   sh cloud-run.sh crop REGION [TASKS]                         after a failure: only the chunks still missing
#   sh cloud-run.sh finish REGION                               join the chunks, then score
#   sh cloud-run.sh score REGION                                only the scores again (e.g. after a new model)
#   sh cloud-run.sh webp REGION [TASKS]                         WebP copies of the tiles on TASKS tasks (default 10), then
#                                                               one task lists them in cells.parquet (again after finish)
#   sh cloud-run.sh webp-training TRAINING_ID [TASKS]           WebP copies of a training set's tiles, which training reads
# Two jobs, because memory is set per job: prepare reads a whole state's roads (16 GiB); a crop task needs 4 GiB.
# Each step waits until it has ended; if one fails the script stops, and the same command can be run again.

set -e

# Only take these two lines from .env (don't read tokens)
export $(grep -E '^(GOOGLE_CLOUD_PROJECT|GREENPATH_BUCKET)=' "$(pwd)/../../.env")
PROJECT=$GOOGLE_CLOUD_PROJECT
LOCATION=us-central1
IMAGE="us-central1-docker.pkg.dev/$PROJECT/greenpath/greenpath-region-builder:latest"
ACCOUNT="greenpath-region-builder@$PROJECT.iam.gserviceaccount.com"
BIG_JOB=greenpath-region-builder        # 1 task, 16 GiB: prepare, finish, score
CROP_JOB=greenpath-region-crop          # many tasks, 4 GiB each: crop

# run JOB TASKS ARG...: one execution of the job with these arguments for the image (python ARG...)
run() {
    local job=$1 tasks=$2
    shift 2
    echo ">> $job, $tasks task(s): $*"
    gcloud run jobs execute "$job" --project "$PROJECT" --region "$LOCATION" --tasks "$tasks" --args="$(IFS=,; echo "$*")" --wait
}

# crop REGION [TASKS]: no more tasks than the region has chunks (prepare writes the count in region.json)
crop() {
    local chunks=$(gcloud storage cat "gs://$GREENPATH_BUCKET/regions/$1/region.json" | grep -o '"chunks": [0-9]*' | grep -o '[0-9]*$')
    [ -n "$chunks" ] || { echo "No region.json for $1: run prepare (or all) first"; exit 1; }
    local wanted=${2:-16}
    run $CROP_JOB $(( wanted < chunks ? wanted : chunks )) cli.py crop --region "$1"
}

case "$1" in
setup)
    MODEL_URL=$(gcloud run services describe greenpath-model-service --project "$PROJECT" --region us-east4 --format 'value(status.url)')
    ENV="GREENPATH_BUCKET=$GREENPATH_BUCKET,GOOGLE_CLOUD_PROJECT=$PROJECT,MODEL_SERVICE_URL=$MODEL_URL"
    COMMON="--image=$IMAGE --project=$PROJECT --region=$LOCATION --service-account=$ACCOUNT --set-env-vars=$ENV --args=cli.py,--help"
    gcloud run jobs deploy $BIG_JOB $COMMON --cpu=4 --memory=16Gi --task-timeout=2h --max-retries=1
    gcloud run jobs deploy $CROP_JOB $COMMON --cpu=2 --memory=4Gi --task-timeout=6h --max-retries=2
    ;;
all)
    [ $# -ge 6 ] || { echo "Usage: sh cloud-run.sh all REGION WEST SOUTH EAST NORTH [TASKS]"; exit 1; }
    run $BIG_JOB 1 cli.py prepare --region "$2" --bbox "$3" "$4" "$5" "$6"
    crop "$2" "$7"
    run $BIG_JOB 1 cli.py finish --region "$2"
    ;;
state)
    [ $# -ge 3 ] || { echo "Usage: sh cloud-run.sh state REGION NETWORK [TASKS]"; exit 1; }
    run $BIG_JOB 1 cli.py prepare --region "$2" --network "$3"
    crop "$2" "$4"
    run $BIG_JOB 1 cli.py finish --region "$2"
    ;;
crop)
    crop "$2" "$3"
    ;;
finish|score)
    run $BIG_JOB 1 cli.py "$1" --region "$2"
    ;;
webp)
    [ -n "$2" ] || { echo "Usage: sh cloud-run.sh webp REGION [TASKS]"; exit 1; }
    run $CROP_JOB "${3:-10}" cli.py webp --region "$2"
    run $BIG_JOB 1 cli.py webp --region "$2"
    ;;
webp-training)
    [ -n "$2" ] || { echo "Usage: sh cloud-run.sh webp-training TRAINING_ID [TASKS]"; exit 1; }
    run $CROP_JOB "${3:-10}" cli.py webp --training-id "$2"
    ;;
*)
    sed -n '2,15p' "$0"
    exit 1
    ;;
esac
