#!/bin/bash
# With no arguments, open a shell to run python cli.py by hand. With arguments, run them with uv run python,
# e.g. "cli.py --pipeline", and exit when done.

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
    uv run python $args
fi
