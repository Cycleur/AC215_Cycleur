"""
The pipeline's training step. Unlike the data steps it is a Python component: Vertex runs the function below in a plain
python:3.12 container, and the function starts a Vertex AI CustomJob and waits for it. The trainer code is the package
that model-training/package-trainer.sh uploads, so there is no image to push.
"""
from kfp import dsl


# Runs trainer.task as a CustomJob and waits; a failed job fails the pipeline. The tutorial's
# CustomPythonPackageTrainingJob would be rejected, since it needs an output folder in the job's region and our bucket
# is multi-region US.
@dsl.component(base_image="python:3.12", packages_to_install=["google-cloud-aiplatform"])
def model_training(
    project: str = "",
    location: str = "",
    bucket_name: str = "",
    training_id: str = "",
    dry_run: bool = True,
    service_account: str = "",
    accelerator: str = "t4",
):
    print("Model Training Job: full_v2_multitask")

    # A Python component function runs on its own in another container, so the libraries it uses have to be imported inside the function
    import time
    from google.cloud import aiplatform_v1 as v1

    experiment = "dinov2_s-mlp-unfreeze2"
    if accelerator not in ("t4", "l4"):
        raise ValueError("accelerator must be t4 or l4")

    # One GPU per experiment: T4 uses N1, L4 uses G2. CPU dry runs stay unchanged.
    cpu_image = "us-docker.pkg.dev/vertex-ai/training/sklearn-cpu.1-6:latest"
    gpu_image = "us-docker.pkg.dev/vertex-ai/training/pytorch-gpu.2-4.py310:latest"
    machine = v1.MachineSpec(machine_type="n1-standard-4")
    if not dry_run:
        machine = v1.MachineSpec(
            machine_type="g2-standard-4" if accelerator == "l4" else "n1-standard-4",
            accelerator_type=v1.AcceleratorType.NVIDIA_L4 if accelerator == "l4" else v1.AcceleratorType.NVIDIA_TESLA_T4,
            accelerator_count=1,
        )

    # Keep each experiment under its own results/full_v2_multitask/ prefix.
    args = [f"--bucket={bucket_name}", f"--training-id={training_id}", "--dry-run" if dry_run else "--no-dry-run",
            "--backbone=dinov2_s", "--head-type=mlp", "--unfreeze-blocks=2"]

    # One training job = one machine + image + code package + running python -m trainer.task with the args at startup
    spec = v1.WorkerPoolSpec(
        machine_spec=machine,
        replica_count=1,
        python_package_spec=v1.PythonPackageSpec(
            executor_image_uri=cpu_image if dry_run else gpu_image,
            package_uris=[f"gs://{bucket_name}/trainer/greenpath-trainer.tar.gz"],
            python_module="trainer.task",
            args=args,
            # Only resource identifiers go into the job spec; the trainer retrieves the key.
            env=[
                v1.EnvVar(name="GOOGLE_CLOUD_PROJECT", value=project),
                v1.EnvVar(name="WANDB_SECRET_ID", value="wandb-api-key"),
            ],
        ),
    )
    client = v1.JobServiceClient(client_options={"api_endpoint": f"{location}-aiplatform.googleapis.com"})
    job = client.create_custom_job(
        parent=f"projects/{project}/locations/{location}",
        custom_job=v1.CustomJob(display_name=f"greenpath-training-{experiment}",
                                job_spec=v1.CustomJobSpec(worker_pool_specs=[spec], service_account=service_account)),
    )
    print("Custom job:", job.name, "args:", args, flush=True)

    # Wait for training to end: check the state every 30 seconds, print it when it changes (shows up in this step's logs on the pipeline page)
    done = (v1.JobState.JOB_STATE_SUCCEEDED, v1.JobState.JOB_STATE_FAILED, v1.JobState.JOB_STATE_CANCELLED, v1.JobState.JOB_STATE_EXPIRED)
    last = None
    while job.state not in done:
        time.sleep(30)
        job = client.get_custom_job(name=job.name)
        if job.state != last:
            print("State:", job.state.name, flush=True)
            last = job.state
    if job.state != v1.JobState.JOB_STATE_SUCCEEDED:
        raise RuntimeError(f"Training job ended as {job.state.name}: {job.error.message}")
