#!/bin/bash
# With no arguments, as on Cloud Run, start the model service on $PORT (8080 by default).
# With arguments, run them instead, e.g. sh docker-shell.sh bash.

echo "Container is running!!!"

source /.venv/bin/activate

if [[ $# -eq 0 ]];
then
    exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8080}"
else
    exec "$@"
fi
