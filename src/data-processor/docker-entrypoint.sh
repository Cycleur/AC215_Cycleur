#!/bin/bash
# Container entrypoint. With no arguments it opens a shell; otherwise it runs the given cli.py command
# and exits, which is how Vertex pipeline steps use it.

echo "Container is running!!!"
echo "Architecture: $(uname -m)"
echo "Python version: $(python --version)"
echo "UV version: $(uv --version)"

args="$@"
echo $args

source /.venv/bin/activate

if [[ -z ${args} ]];
then
    exec /bin/bash
else
    # e.g. "cli.py --prepare --output-dir gs://.../training/<new id>"
    uv run python $args
fi
