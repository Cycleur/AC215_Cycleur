"""Selected-model workflow: local compilation and mocked Vertex requests."""
import argparse
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from itertools import product
from pathlib import Path
from unittest.mock import Mock, patch

import yaml
from google.cloud import aiplatform_v1 as v1

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {"GOOGLE_CLOUD_PROJECT": "offline", "GREENPATH_BUCKET": "offline", "DRY_RUN": "false"}):
    import cli
from model import model_training


class WorkflowTests(unittest.TestCase):
    def test_cli_and_single_training_task(self):
        for accelerator in ("t4", "l4"):
            args = argparse.Namespace(**{name: name == "model_training" for name in cli.PIPELINES}, accelerator=accelerator)
            with patch.object(cli, "run") as run, redirect_stdout(io.StringIO()):
                cli.main(args)
            run.assert_called_once_with("model_training", ["training"], accelerator=accelerator)
            with tempfile.TemporaryDirectory() as tmp, patch.object(cli.aip, "init"), \
                 patch.object(cli.aip, "PipelineJob"), redirect_stdout(io.StringIO()):
                previous = Path.cwd()
                try:
                    os.chdir(tmp)
                    cli.run("model_training", ["training"], accelerator=accelerator)
                    spec = yaml.safe_load(Path("model_training.yaml").read_text())
                finally:
                    os.chdir(previous)
            tasks = spec["root"]["dag"]["tasks"]
            self.assertEqual(len(tasks), 1)
            params = tasks["model-training"]["inputs"]["parameters"]
            self.assertEqual(params["training_id"]["runtimeValue"]["constant"], cli.MODEL_TRAINING_ID)
            self.assertEqual(params["accelerator"]["runtimeValue"]["constant"], accelerator)
            self.assertTrue({"backbone", "head_type", "unfreeze_blocks"}.isdisjoint(params))

    def test_cpu_and_gpu_requests_always_select_dino_mlp(self):
        for dry, accelerator in product((True, False), ("t4", "l4")):
            client = Mock()
            client.create_custom_job.return_value = Mock(state=v1.JobState.JOB_STATE_SUCCEEDED)
            with patch.object(v1, "JobServiceClient", return_value=client), redirect_stdout(io.StringIO()):
                model_training.python_func(project="offline", location="us-central1", bucket_name="offline",
                                           training_id="full_v2", dry_run=dry, accelerator=accelerator)
            job = client.create_custom_job.call_args.kwargs["custom_job"]
            pool = job.job_spec.worker_pool_specs[0]
            self.assertEqual(pool.python_package_spec.package_uris, ["gs://offline/trainer/greenpath-trainer.tar.gz"])
            self.assertEqual(list(pool.python_package_spec.args), ["--bucket=offline", "--training-id=full_v2",
                             "--dry-run" if dry else "--no-dry-run", "--backbone=dinov2_s", "--head-type=mlp", "--unfreeze-blocks=2"])
            self.assertEqual(pool.machine_spec.accelerator_count, 0 if dry else 1)
            self.assertEqual(pool.machine_spec.machine_type, "g2-standard-4" if not dry and accelerator == "l4" else "n1-standard-4")
            self.assertIn("sklearn-cpu" if dry else "pytorch-gpu", pool.python_package_spec.executor_image_uri)
            self.assertEqual(job.display_name, "greenpath-training-dinov2_s-mlp-unfreeze2")

    def test_invalid_accelerator_rejected(self):
        with patch.object(cli.aip, "PipelineJob") as job, self.assertRaises(ValueError):
            cli.run("model_training", ["training"], accelerator="bad")
        job.assert_not_called()


if __name__ == "__main__":
    unittest.main()
