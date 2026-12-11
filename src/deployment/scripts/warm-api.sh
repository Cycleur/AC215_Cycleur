#!/usr/bin/env bash
# Warm every API pod before an event, so the first riders do not wait while a pod reads the road network.
# Each pod plans the given rides once (precomputed scores, no ride id, so nothing is saved): the network tiles, the
# joined graph and the scores of that area are then in its memory. The Gateway keeps a rider on one pod by cookie, so
# warming through the public address would reach only a few pods: this reaches each pod directly (kubectl exec, then
# localhost inside the pod). Run it in the deployment container, after scripts/deploy-k8s.sh.
#   ./scripts/warm-api.sh regions                                          the region ids the API serves
#   ./scripts/warm-api.sh <region_id> <lat,lon> <lat,lon> [<lat,lon> <lat,lon> ...]
# Each pair of points is one ride. Pick rides that cross the area riders will use, for example from the venue to two or
# three places a ride away, in different directions (a pod keeps 150 tiles of about 3.5 km). Run it again to check: a
# warm pod plans the same rides in a fraction of the first time.
# Sign-in: the API wants a Firebase ID token. Set ID_TOKEN, or the script signs in as a new guest with the app's public
# web key (NEXT_PUBLIC_FIREBASE_API_KEY in .env, else the frontend Dockerfile's default) and deletes that guest at the end. The token is never printed and
# never goes on a command line.
# STACK=dev by default; PARALLEL=14 pods at a time; WARM_TEXT, the wish Gemini reads (once a ride on each pod).
set -euo pipefail
cd "$(dirname -- "${BASH_SOURCE[0]}")/.."
stack="${STACK:-dev}"
parallel="${PARALLEL:-14}"

usage() {
    echo "usage: $0 regions" >&2
    echo "       $0 <region_id> <lat,lon> <lat,lon> [<lat,lon> <lat,lon> ...]   (each pair is one ride)" >&2
    exit 2
}

# The job each pod runs, as JSON: the region list, or the rides to plan
if [[ $# -eq 1 && "$1" == regions ]]; then
    job='{"regions": true}'
elif [[ $# -ge 3 && $(( ($# - 1) % 2 )) -eq 0 ]]; then
    job="$(WARM_TEXT="${WARM_TEXT:-quiet streets with trees}" python3 - "$@" <<'PY'
import json, os, sys

region, *points = sys.argv[1:]
coords = []
for point in points:
    try:
        lat, lon = (float(part) for part in point.split(","))
    except ValueError:
        sys.exit(f"Not a point: {point!r} (write lat,lon, for example 40.7128,-74.0060)")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        sys.exit(f"Not a point: {point!r} (latitude first, then longitude)")
    coords.append({"lat": lat, "lon": lon})
rides = [coords[i:i + 2] for i in range(0, len(coords), 2)]
print(json.dumps({"region": region, "rides": rides, "text": os.environ["WARM_TEXT"]}))
PY
)"
else
    usage
fi

# What runs inside each pod (its own Python, standard library only); the token comes on stdin
read_pod="$(cat <<'PY'
import json, sys, time, urllib.error, urllib.request

token = sys.stdin.readline().strip()
job = json.loads(sys.argv[1])


def call(path, body=None):
    request = urllib.request.Request(
        "http://localhost:9000" + path, data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=900) as response:
            return response.read().decode()
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")
        try:
            detail = json.loads(detail).get("detail", detail)
        except ValueError:
            pass
        sys.exit(f"HTTP {error.code} on {path}: {str(detail)[:200]}")


if job.get("regions"):
    for region in json.loads(call("/regions"))["regions"]:
        print(region["region_id"], region.get("name") or "", sep="\t")
    sys.exit()

times = []
for origin, destination in job["rides"]:
    started = time.monotonic()
    body = {"origin": origin, "destination": destination, "region_id": job["region"],
            "score_source": "precomputed", "text": job["text"]}
    lines = call("/route/stream", body).splitlines()
    last = json.loads(lines[-1]) if lines else {}
    if last.get("type") != "result":
        sys.exit(f"ride {len(times) + 1}: {last.get('detail') or 'no result'}"[:300])
    times.append(f"{time.monotonic() - started:.1f} s")
print("ok", ", ".join(times))
PY
)"

# The cluster, from its stack; always this context, never whatever kubectl last pointed at
project="${GOOGLE_CLOUD_PROJECT:?set it in .env}"
output() { (cd "$1" && pulumi stack output --stack "${stack}" "$2"); }
cluster="$(output deploy_k8s cluster_name)"
zone="$(output deploy_k8s cluster_location)"
gcloud container clusters get-credentials "${cluster}" --zone "${zone}" --project "${project}"
context="gke_${project}_${zone}_${cluster}"

# A Firebase ID token: ID_TOKEN, or a new guest that is deleted when the script ends
token="${ID_TOKEN:-}"
if [[ -z "${token}" ]]; then
    # the app's public web key: from .env, or else the default the frontend image is built with
    key="${NEXT_PUBLIC_FIREBASE_API_KEY:-$(sed -n 's/^ARG NEXT_PUBLIC_FIREBASE_API_KEY=//p' ../frontend/Dockerfile | head -n 1)}"
    [[ -n "${key}" ]] || { echo "Set ID_TOKEN, or NEXT_PUBLIC_FIREBASE_API_KEY (the app's public web key) in .env" >&2; exit 1; }
    identity="https://identitytoolkit.googleapis.com/v1/accounts"
    token="$(curl -sS -X POST "${identity}:signUp?key=${key}" -H 'Content-Type: application/json' \
        -d '{"returnSecureToken": true}' | python3 -c '
import json, sys
answer = json.load(sys.stdin)
if "idToken" not in answer:
    sys.exit("Guest sign-in failed: " + answer.get("error", {}).get("message", "no token")
             + " (is guest sign-in on in Firebase? Or set ID_TOKEN)")
print(answer["idToken"])')"
    delete_guest() {
        curl -sS -o /dev/null -X POST "${identity}:delete?key=${key}" -H 'Content-Type: application/json' \
            --data @- <<<"{\"idToken\": \"${token}\"}" || true
    }
    trap delete_guest EXIT
fi

# The running API pods, with their nodes
pods="$(kubectl --context "${context}" -n greenpath get pods -l app=api-service --field-selector=status.phase=Running \
    -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.nodeName}{"\n"}{end}')"
[[ -n "${pods}" ]] || { echo "No running api-service pod in ${context}" >&2; exit 1; }
count="$(wc -l <<<"${pods}" | tr -d ' ')"

# run_pod <pod> <node>: one line, the pod, its node, and how long each ride took (or what went wrong)
run_pod() {
    local answer
    if answer="$(kubectl --context "${context}" -n greenpath exec -i "$1" -c api-service -- \
        python3 -c "${read_pod}" "${job}" <<<"${token}" 2>&1)"; then
        printf '%-36s %-44s %s\n' "$1" "$2" "${answer//$'\n'/ | }"
    else
        answer="$(sed '/^command terminated with exit code/d' <<<"${answer}")"    # kubectl's own line
        printf '%-36s %-44s FAILED: %s\n' "$1" "$2" "${answer//$'\n'/ }"
        return 1
    fi
}

if [[ "${job}" == '{"regions": true}' ]]; then
    read -r pod _ <<<"${pods}"
    kubectl --context "${context}" -n greenpath exec -i "${pod}" -c api-service -- \
        python3 -c "${read_pod}" "${job}" <<<"${token}"
    exit
fi

wanted="$(kubectl --context "${context}" -n greenpath get deployment api-service -o jsonpath='{.spec.replicas}')"
[[ "${count}" == "${wanted}" ]] || echo "Note: ${count} of ${wanted} API pods are running; warming those." >&2
echo "Warming ${count} API pods, ${parallel} at a time ..."

# The pods in batches of PARALLEL, each pod in the background (plain waits, so any bash will do)
started=${SECONDS}
failed=0
batch=()
wait_batch() {
    local pid
    for pid in ${batch[@]+"${batch[@]}"}; do
        wait "${pid}" || failed=$((failed + 1))
    done
    batch=()
}
while read -r pod node; do
    run_pod "${pod}" "${node}" &
    batch+=("$!")
    (( ${#batch[@]} < parallel )) || wait_batch
done <<<"${pods}"
wait_batch

echo "Done in $((SECONDS - started)) s: $((count - failed)) of ${count} pods warm."
(( failed == 0 )) || exit 1
