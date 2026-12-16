from setuptools import find_packages, setup

# Vertex AI installs these when the machine starts, then runs python -m trainer.task. The CPU image (sklearn-cpu) has no
# torch, so it starts a few minutes slower than the pytorch-gpu image.
REQUIRED_PACKAGES = ["torch", "timm", "gcsfs", "pandas", "pyarrow", "wandb", "pillow", "google-cloud-secret-manager"]

setup(
    name="greenpath-trainer",
    version="0.0.5",
    install_requires=REQUIRED_PACKAGES,
    packages=find_packages(),
    description="GreenPath full_v2_multitask Trainer Application",
)
