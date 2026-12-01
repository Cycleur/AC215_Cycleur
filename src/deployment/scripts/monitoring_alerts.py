"""Create or update the alert policies in monitoring/alerts/, which email ALERT_EMAIL (from .env, never in git).

Run by scripts/monitoring.sh from the monitoring/ folder. Uses the Monitoring API directly: the gcloud commands for
channels and policies are only in its alpha/beta components."""
import glob
import json
import os
import subprocess
import urllib.request

project = os.environ["GOOGLE_CLOUD_PROJECT"]
email = os.environ["ALERT_EMAIL"]
token = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True).strip()
API = "https://monitoring.googleapis.com/v3"


def call(method, path, body=None):
    request = urllib.request.Request(f"{API}/{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read() or b"{}")


# One email channel for all alerts, reused when it already exists
channels = call("GET", f"projects/{project}/notificationChannels").get("notificationChannels", [])
channel = next((c for c in channels if c["type"] == "email" and c.get("labels", {}).get("email_address") == email), None)
if channel is None:
    channel = call("POST", f"projects/{project}/notificationChannels",
                   {"type": "email", "displayName": "Cycleur alerts", "labels": {"email_address": email}})
    print("Created the email channel 'Cycleur alerts'")

# Each policy file, matched by its display name: replaced when it exists, created when it does not
existing = {p["displayName"]: p for p in call("GET", f"projects/{project}/alertPolicies").get("alertPolicies", [])}
for path in sorted(glob.glob("alerts/*.json")):
    policy = json.load(open(path))
    policy["notificationChannels"] = [channel["name"]]
    old = existing.get(policy["displayName"])
    if old:
        call("PATCH", old["name"], policy)
        print(f"Updated alert '{policy['displayName']}'")
    else:
        call("POST", f"projects/{project}/alertPolicies", policy)
        print(f"Created alert '{policy['displayName']}'")
