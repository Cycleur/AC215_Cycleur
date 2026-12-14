#!/bin/bash
# Open the read-only Cycleur console at http://localhost:8095 (on this computer only).
#   ./console/console.sh               start it in the background (stop: docker stop cycleur-console)
#   ./console/console.sh --foreground  keep it in this terminal (Ctrl+C stops it)
# It runs in the deployment image (./docker-shell.sh builds it) with your gcloud login, mounted read-only, and the
# cluster's credentials from .local/kubeconfig, like the deployment shell. No key files, no .env.
# The port is published on 127.0.0.1 only: nobody else on the network can open it.

set -e
cd "$(dirname "$0")/.."   # src/deployment
GCLOUD_CONFIG_DIR="${GCLOUD_CONFIG_DIR:-$HOME/.config/gcloud}"
NAME=cycleur-console
PORT="${CONSOLE_PORT:-8095}"

if ! docker image inspect greenpath-deployment >/dev/null 2>&1; then
    echo "The deployment image is missing: run ./docker-shell.sh once to build it." >&2
    exit 1
fi

kube=()
if [[ -f .local/kubeconfig ]]; then
    kube=(-v "$PWD/.local/kubeconfig":/root/kubeconfig-host:ro)
else
    echo "No .local/kubeconfig (./scripts/deploy-k8s.sh writes it): the cluster panel will say so." >&2
fi

docker rm -f "$NAME" >/dev/null 2>&1 || true
mode=(-d)
[[ "$1" == "--foreground" ]] && mode=()

exec docker run "${mode[@]}" --rm --name "$NAME" \
    -p "127.0.0.1:$PORT:8095" \
    -v "$GCLOUD_CONFIG_DIR":/root/.config/gcloud-host:ro \
    -v "$PWD/console":/console:ro \
    "${kube[@]}" \
    --entrypoint /bin/bash greenpath-deployment -c '
        cp -r /root/.config/gcloud-host /root/.config/gcloud
        if [[ -f /root/kubeconfig-host ]]; then cp /root/kubeconfig-host /root/kubeconfig; export KUBECONFIG=/root/kubeconfig; fi
        exec python3 -u /console/server.py'
