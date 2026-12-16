#!/bin/bash
# No args: a shell, to run python cli.py ... yourself. With args: runs them, e.g. "cli.py score --region ..."
source /.venv/bin/activate
if [[ -z "$*" ]]; then
    exec /bin/bash
else
    exec python "$@"
fi
