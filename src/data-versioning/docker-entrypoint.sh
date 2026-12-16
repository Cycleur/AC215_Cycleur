#!/bin/bash
# Opens a shell with the venv active. Where the tutorial mounts the bucket with gcsfuse here, we run python cli.py in
# the shell to download instead.

echo "Container is running!!!"
echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"
echo "Bucket: $GREENPATH_BUCKET"

source /.venv/bin/activate

exec /bin/bash
