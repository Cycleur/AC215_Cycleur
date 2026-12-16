"""
GreenPath workflow on Vertex AI Pipelines: chains collect, label, process and train into one pipeline.
It only defines the steps (STEPS) and which ones each flag runs (PIPELINES), then compiles and submits; no data work.
Run in the container from docker-shell.sh:
  python cli.py --pipeline          collect, label, process, train
  python cli.py --data_pipeline     collect, label, process (no training, check the training table first)
  python cli.py --data_collector | --data_labeler | --data_processor | --model_training    just that one step
For --model_training, run package-trainer.sh in model-training first to upload the trainer code.
"""
import os
import argparse
import random
import string
from kfp import dsl
from kfp import compiler
import google.cloud.aiplatform as aip
from model import model_training as model_training_job   # the training step is defined in model.py (same as the tutorial)

# Project, region and bucket all come from .env (docker-shell.sh passes them in with --env-file)
GCP_PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
GCP_REGION = os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1")
GCS_BUCKET_NAME = os.environ["GREENPATH_BUCKET"]
BUCKET_URI = f"gs://{GCS_BUCKET_NAME}"
PIPELINE_ROOT = f"{BUCKET_URI}/pipeline_root/root"       # where Vertex keeps the intermediate records of each run

# The pipeline runs as this service account (created in setup step 5) and is submitted with your own gcloud login.
# Every step gets GOOGLE_CLOUD_PROJECT explicitly. Vertex runs the containers in a Google-internal tenant project, and
# without it the steps would look up Secret Manager and call Gemini in that project instead of ours.
GCS_SERVICE_ACCOUNT = f"greenpath-ml-workflow@{GCP_PROJECT}.iam.gserviceaccount.com"

# Data step images, pushed to Artifact Registry by each service's docker-build-push.sh (setup step 3)
DATA_COLLECTOR_IMAGE = f"us-central1-docker.pkg.dev/{GCP_PROJECT}/greenpath/greenpath-data-collector:latest"
DATA_LABELER_IMAGE = f"us-central1-docker.pkg.dev/{GCP_PROJECT}/greenpath/greenpath-data-labeler:latest"
DATA_PROCESSOR_IMAGE = f"us-central1-docker.pkg.dev/{GCP_PROJECT}/greenpath/greenpath-data-processor:latest"

CONFIG = "configs/test_collector.yaml"         # data-collector config listing the areas for this run
AREAS = ["city_wa_laconner_edge"]              # for the real run switch to the real config file and dataset, AREAS = ["all"]. if AREAS doesn't cover the areas in the CONFIG yaml, data_processing will fail with n/29
DATASET = "Yue_20261108_test_collector"        #collector creates it, labeler writes labels/, processor reads it, collection also gets it via --dataset, rename only here
TRAINING_ID = "Yue_20261108_test_collector"    #processor writes dataset.parquet, exclusions.parquet, meta.json, an existing folder under training/ is never overwritten, to rerun processing use a new name

# Training-only runs read this training set (full_v2 = the set behind ce6b1994; full_v3 = full_v2 areas + 2026-12-06 street-view areas)
MODEL_TRAINING_ID = "full_v3"

# Training: True = dry run (CPU, 96+48 cells, 2 epochs, just proves it runs); False = real training (needs GPU and T4 quota)
# Results go to gs://<bucket>/results/full_v2_multitask/<experiment>/{dry|final}/<run_id>/
DRY_RUN = os.environ.get("DRY_RUN", "false").lower() != "false"
ACCELERATOR = os.environ.get("ACCELERATOR", "t4")


def generate_uuid(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


# Each step is defined once here.

# Collect step. command=[] keeps the image's ENTRYPOINT (docker-entrypoint.sh) and passes args to it, so the container runs
#   uv run python cli.py --config ... --dataset ... --areas ... --bucket ...
@dsl.container_component
def data_collector():
    return dsl.ContainerSpec(
        image=DATA_COLLECTOR_IMAGE,
        command=[],
        args=["cli.py", "--config", CONFIG, "--dataset", DATASET, "--areas", *AREAS, "--bucket", GCS_BUCKET_NAME],
    )


# Label step: scores the images collected in datasets/<DATASET>/
@dsl.container_component
def data_labeler():
    return dsl.ContainerSpec(
        image=DATA_LABELER_IMAGE,
        command=[],
        args=["cli.py", "--dataset", DATASET, "--areas", *AREAS, "--bucket", GCS_BUCKET_NAME],
    )


# Process step: reads the labels in datasets/<DATASET>/ and writes training/<TRAINING_ID>/
@dsl.container_component
def data_processor():
    return dsl.ContainerSpec(
        image=DATA_PROCESSOR_IMAGE,
        command=[],
        args=["cli.py", "--prepare", "--bucket", GCS_BUCKET_NAME, "--dataset-id", DATASET,
              "--training-id", TRAINING_ID, "--output-dir", f"{BUCKET_URI}/training/{TRAINING_ID}"],
    )


# The training step is a Python component in model.py; STEPS below fills in this run's values.


# Each step is wrapped in a lambda because KFP tasks can only be built inside a @dsl.pipeline function.
STEPS = {
    # Collect: reads the OSM map of a whole state, so give it a bigger machine
    "collector": lambda: data_collector().set_display_name("Data Collector").set_cpu_limit("4").set_memory_limit("16G"),
    "labeler": lambda: data_labeler().set_display_name("Data Labeler"),
    "processor": lambda: data_processor().set_display_name("Data Processor"),
    "training": lambda accelerator=ACCELERATOR: model_training_job(
        project=GCP_PROJECT,
        location=GCP_REGION,
        bucket_name=GCS_BUCKET_NAME,
        training_id=MODEL_TRAINING_ID,
        dry_run=DRY_RUN,
        service_account=GCS_SERVICE_ACCOUNT,
        accelerator=accelerator,
    ).set_display_name("DINOv2-S + MLP (2 unfrozen blocks)"),
}


# Chain a list of steps into a pipeline, compile it and submit it to Vertex.

def run(name, steps, accelerator=ACCELERATOR):
    if accelerator not in ("t4", "l4"):
        raise ValueError("accelerator must be t4 or l4")
    print(f"{name}: {' -> '.join(steps)}")

    # Each step waits for the previous one with .after
    @dsl.pipeline(name=name.replace("_", "-"))
    def ml_pipeline():
        prev = None
        for step in steps:
            task = STEPS[step](accelerator) if step == "training" else STEPS[step]()
            task = task.set_env_variable("GOOGLE_CLOUD_PROJECT", GCP_PROJECT)
            if prev is not None:
                task.after(prev)
            prev = task

    # Compile to the YAML spec Vertex runs, e.g. pipeline.yaml or data_collector.yaml
    compiler.Compiler().compile(ml_pipeline, package_path=f"{name}.yaml")

    aip.init(project=GCP_PROJECT, location=GCP_REGION, staging_bucket=BUCKET_URI)

    job_id = generate_uuid()
    DISPLAY_NAME = f"greenpath-{name.replace('_', '-')}-{job_id}"
    job = aip.PipelineJob(
        display_name=DISPLAY_NAME,
        template_path=f"{name}.yaml",
        pipeline_root=PIPELINE_ROOT, #intermediate records of each run go to gs://<bucket>/pipeline_root/root
        enable_caching=False,        #with True (cache on), if Vertex sees a step has the same inputs as last time it skips it and reuses the last result. now False turns it off so every run really reruns
    )

    job.run(service_account=GCS_SERVICE_ACCOUNT)


# Each flag runs a list of steps. Add a line here and the --<name> flag appears automatically.
PIPELINES = {
    "pipeline": ["collector", "labeler", "processor", "training"],
    "data_pipeline": ["collector", "labeler", "processor"],
    "data_collector": ["collector"],
    "data_labeler": ["labeler"],
    "data_processor": ["processor"],
    "model_training": ["training"],
}


def main(args=None):
    print("CLI Arguments:", args)

    for name, steps in PIPELINES.items():
        if getattr(args, name):
            run(name, steps, accelerator=args.accelerator)


if __name__ == "__main__":
    # python cli.py --help shows these flags (generated from PIPELINES)
    parser = argparse.ArgumentParser(description="GreenPath Workflow CLI")
    parser.add_argument("--accelerator", choices=("t4", "l4"), default=ACCELERATOR)

    for name, steps in PIPELINES.items():
        parser.add_argument(f"--{name}", action="store_true", help=" -> ".join(steps))

    args = parser.parse_args()

    main(args)
