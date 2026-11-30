#!/bin/bash
# No args: keep a shell open (run python cli.py ... yourself). With args: run them, e.g. "cli.py --region ... --score"
source /.venv/bin/activate
if [[ -z "$*" ]]; then
    exec /bin/bash
else
    exec python "$@"
fi
