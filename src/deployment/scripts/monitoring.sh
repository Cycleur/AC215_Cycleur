#!/usr/bin/env bash
# Create or update the app's monitoring from monitoring/: log-based metrics, the frontend uptime check, the
# "Cycleur System Health" dashboard and the email alerts. Safe to run again.
#   ./scripts/monitoring.sh
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/../monitoring"
project="${GOOGLE_CLOUD_PROJECT:?set it in .env}"
region="${GCP_REGION:-us-central1}"

# Log-based metrics are created once and updated when their file changes. They only count from creation on.
for file in metrics/*.json; do
    name="$(basename "${file}" .json)"
    if gcloud logging metrics describe "${name}" --project "${project}" >/dev/null 2>&1; then
        gcloud logging metrics update "${name}" --config-from-file "${file}" --project "${project}" --format none
    else
        gcloud logging metrics create "${name}" --config-from-file "${file}" --project "${project}" --format none
    fi
done

# Uptime check on the frontend's home page, every 5 minutes from several regions
if ! gcloud monitoring uptime list-configs --project "${project}" --format 'value(displayName)' | grep -qx "Cycleur Frontend Uptime"; then
    url="$(gcloud run services describe greenpath-frontend --region "${region}" --project "${project}" --format 'value(status.url)')"
    gcloud monitoring uptime create "Cycleur Frontend Uptime" --project "${project}" --resource-type uptime-url \
        --resource-labels "host=${url#https://},project_id=${project}" --path / --protocol https --period 5
fi

# The dashboard is replaced as a whole, so the console never drifts from dashboard.json
existing="$(gcloud monitoring dashboards list --project "${project}" --filter 'displayName="Cycleur System Health"' --format 'value(name)' | head -n 1)"
if [[ -z "${existing}" ]]; then
    gcloud monitoring dashboards create --project "${project}" --config-from-file dashboard.json --format none
else
    config="$(mktemp)"
    trap 'rm -f "${config}"' EXIT
    etag="$(gcloud monitoring dashboards describe "${existing}" --format 'value(etag)')"
    python3 -c 'import json, sys; d = json.load(open("dashboard.json")); d["etag"] = sys.argv[1]; json.dump(d, open(sys.argv[2], "w"))' \
        "${etag}" "${config}"
    gcloud monitoring dashboards update "${existing}" --config-from-file "${config}" --format none
fi

# Alerts from monitoring/alerts/, emailed to ALERT_EMAIL from .env
if [[ -n "${ALERT_EMAIL:-}" ]]; then
    python3 ../scripts/monitoring_alerts.py
else
    echo "ALERT_EMAIL is not set in .env: alerts skipped"
fi
echo "Monitoring is up to date: https://console.cloud.google.com/monitoring/dashboards?project=${project}"
