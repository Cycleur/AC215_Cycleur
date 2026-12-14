"""Cycleur console: who uses the app, who has an account, what they ask, and how the cluster is doing.

Read only, and outside the serving path: it runs on your own computer (console.sh) and reads Firestore, Firebase Auth,
Cloud Logging and the GKE control plane with your gcloud login. It never calls the API or the pods that serve riders,
and it makes only reads (GET, list, query), so it cannot change a record or slow a ride.

Standard library only, so it runs in the deployment image without installing anything.
"""
import base64
import datetime as dt
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PROJECT = os.environ.get("FIREBASE_PROJECT_ID") or "organic-victory-508017-v9"  # the same default as api/ride_store.py
DATABASE = os.environ.get("FIRESTORE_DATABASE_ID") or "(default)"
NAMESPACE = "greenpath"
PORT = int(os.environ.get("CONSOLE_PORT", "8095"))
ONLINE_MIN = 15          # "using it now": something happened in the last 15 minutes
TRAFFIC_MIN = 60         # request numbers cover the last hour
CACHE_S = 30             # several tabs or quick clicks share one read
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
FIRESTORE = f"https://firestore.googleapis.com/v1/projects/{PROJECT}/databases/{DATABASE}/documents"
EVENTS = ("route_completed", "route_failed", "request_failed", "advisor_turn", "advisor_failed")

_token = {"value": None, "until": 0.0}
_cache = {"at": 0.0, "data": None}
_lock = threading.Lock()


# ---- Google APIs, read only -------------------------------------------------------------------------------------

def token():
    if time.time() > _token["until"]:
        _token["value"] = subprocess.check_output(["gcloud", "auth", "print-access-token"], text=True, timeout=30).strip()
        _token["until"] = time.time() + 30 * 60
    return _token["value"]


def call(url, body=None):
    headers = {"Authorization": "Bearer " + token(), "x-goog-user-project": PROJECT, "Content-Type": "application/json"}
    request = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, headers)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{error.code} from {urllib.parse.urlsplit(url).hostname}: {error.read().decode()[:200]}") from None


def value(v):
    """One Firestore REST value as plain Python."""
    if "stringValue" in v: return v["stringValue"]
    if "integerValue" in v: return int(v["integerValue"])
    if "doubleValue" in v: return v["doubleValue"]
    if "booleanValue" in v: return v["booleanValue"]
    if "timestampValue" in v: return v["timestampValue"]
    if "bytesValue" in v: return base64.b64decode(v["bytesValue"])
    if "mapValue" in v: return {k: value(x) for k, x in v["mapValue"].get("fields", {}).items()}
    if "arrayValue" in v: return [value(x) for x in v["arrayValue"].get("values", [])]
    return None


def query(collection, fields, all_descendants=False):
    """Every document of a collection (or of every collection with that name), only the named fields."""
    body = {"structuredQuery": {"from": [{"collectionId": collection, "allDescendants": all_descendants}],
                                "select": {"fields": [{"fieldPath": f} for f in fields]}, "limit": 20000}}
    rows = []
    for item in call(FIRESTORE + ":runQuery", body):
        doc = item.get("document")
        if doc:
            path = doc["name"].split("/documents/", 1)[1].split("/")
            rows.append({"path": path, "created": doc.get("createTime"), "updated": doc.get("updateTime"),
                         **{k: value(x) for k, x in doc.get("fields", {}).items()}})
    return rows


def accounts():
    """Firebase Auth accounts. Only the fields shown are kept: password hashes and salts are dropped right here."""
    kept, page = [], None
    while True:
        url = f"https://identitytoolkit.googleapis.com/v1/projects/{PROJECT}/accounts:batchGet?maxResults=1000"
        out = call(url + (f"&nextPageToken={urllib.parse.quote(page)}" if page else ""))
        for u in out.get("users", []):
            providers = sorted(p.get("providerId", "") for p in u.get("providerUserInfo", []))
            kept.append({"uid": u["localId"], "email": u.get("email"), "name": u.get("displayName"),
                         "providers": providers, "guest": not providers,
                         "created": ms(u.get("createdAt")), "last_login": ms(u.get("lastLoginAt")),
                         "last_refresh": u.get("lastRefreshAt"), "disabled": u.get("disabled", False)})
        page = out.get("nextPageToken")
        if not page or not out.get("users"):
            return kept


def answer(uid, ride_id, turn_id):
    path = f"users/{uid}/rides/{ride_id}/messages/advisor-{turn_id}-answer"
    try:
        doc = call(f"{FIRESTORE}/{path}")
    except RuntimeError as error:
        if str(error).startswith("404"):
            return {"text": None}
        raise
    fields = {k: value(x) for k, x in doc.get("fields", {}).items()}
    data = json.loads(zlib.decompressobj().decompress(fields["payload"], 8_000_001))
    return {"text": data.get("text"), "seconds": data.get("seconds"),
            "sources": [s.get("title") or s.get("name") or s.get("url") for s in data.get("sources", []) if isinstance(s, dict)]}


def logs(minutes):
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
    events = " OR ".join(f'"{e}"' for e in EVENTS)
    where = (f'((resource.type="k8s_container" resource.labels.namespace_name="{NAMESPACE}" '
             f'resource.labels.container_name="api-service") OR '
             f'(resource.type="cloud_run_revision" resource.labels.service_name="greenpath-api-service")) '
             f'jsonPayload.service="api-service" jsonPayload.event=({events}) timestamp>="{since}"')
    entries, page = [], None
    for _ in range(5):  # at most 5000 lines: enough for an hour of a class demo
        body = {"resourceNames": [f"projects/{PROJECT}"], "filter": where, "pageSize": 1000, "orderBy": "timestamp desc"}
        if page:
            body["pageToken"] = page
        out = call("https://logging.googleapis.com/v2/entries:list", body)
        entries += out.get("entries", [])
        page = out.get("nextPageToken")
        if not page:
            break
    return entries


KUBE_HOST = Path("/root/kubeconfig-host")  # console.sh mounts .local/kubeconfig here, read only


def fresh_kubeconfig():
    """deploy-k8s.sh rewrites .local/kubeconfig when the cluster is made again (new address, new certificate):
    take the new one instead of asking a cluster that is gone. kubectl reads a writable copy, so it can keep its cache."""
    target = Path(os.environ.get("KUBECONFIG", ""))
    if not (KUBE_HOST.is_file() and target.name):
        return
    fresh = KUBE_HOST.read_bytes()
    if not target.is_file() or target.read_bytes() != fresh:
        part = target.with_suffix(".new")
        part.write_bytes(fresh)
        os.replace(part, target)


def kubectl(*args):
    fresh_kubeconfig()
    out = subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=40)
    if out.returncode:
        raise RuntimeError((out.stderr or out.stdout).strip().splitlines()[-1][:200] if (out.stderr or out.stdout) else "kubectl failed")
    return out.stdout


# ---- Shaping --------------------------------------------------------------------------------------------------

def ms(text):
    return dt.datetime.fromtimestamp(int(text) / 1000, dt.timezone.utc).isoformat() if text else None


def epoch(stamp):
    if stamp is None:
        return 0.0
    if isinstance(stamp, (int, float)):
        return stamp / 1000 if stamp > 1e11 else float(stamp)
    return dt.datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def iso(seconds):
    return dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat() if seconds else None


def pct(values, p):
    values = sorted(values)
    return round(values[min(len(values) - 1, int(p / 100 * len(values)))]) if values else None


def people_and_questions():
    with ThreadPoolExecutor(4) as pool:
        f_accounts = pool.submit(accounts)
        f_users = pool.submit(query, "users", ["email", "name", "provider", "is_anonymous", "created_at", "updated_at", "deleted"])
        f_rides = pool.submit(query, "rides", ["text", "at", "deleted"], True)
        f_turns = pool.submit(query, "advisor_turns", ["message", "status", "version_id"], True)
        auth, users, rides, turns = f_accounts.result(), f_users.result(), f_rides.result(), f_turns.result()

    profile = {u["path"][1]: u for u in users}
    known = {a["uid"]: a for a in auth}

    def who(uid):
        a, p = known.get(uid, {}), profile.get(uid, {})
        email, name = a.get("email") or p.get("email"), a.get("name") or p.get("name")
        guest = a["guest"] if a else bool(p.get("is_anonymous", True))
        return {"uid": uid, "email": email, "name": name, "guest": guest and not email}

    seen = {}  # uid -> (last time, what)
    def saw(uid, when, what):
        t = epoch(when)
        if t and t > seen.get(uid, (0, ""))[0]:
            seen[uid] = (t, what)

    for a in auth:
        saw(a["uid"], a["last_refresh"], "打开了 app")
        saw(a["uid"], a["last_login"], "登录")
    for u in users:
        saw(u["path"][1], u.get("updated_at"), "打开了 app")
    wishes = []
    for r in rides:
        uid = r["path"][1]
        if r.get("deleted"):
            continue
        saw(uid, r["updated"], "规划或保存路线")
        if r.get("text"):
            wishes.append({**who(uid), "ride_id": r["path"][3], "text": r["text"], "at": iso(epoch(r.get("at"))) or r["updated"]})
    questions = []
    for t in turns:
        uid, ride_id, turn_id = t["path"][1], t["path"][3], t["path"][5]
        saw(uid, t["updated"], "问了顾问")
        questions.append({**who(uid), "ride_id": ride_id, "turn_id": turn_id, "text": t.get("message") or "",
                          "status": t.get("status"), "at": t["created"], "updated": t["updated"]})

    now = time.time()
    online = sorted(({**who(uid), "last_seen": iso(t), "what": what} for uid, (t, what) in seen.items()
                     if now - t <= ONLINE_MIN * 60), key=lambda x: x["last_seen"], reverse=True)
    asked = {}
    for q in questions:
        asked[q["uid"]] = asked.get(q["uid"], 0) + 1
    rows = sorted(({**who(a["uid"]), "providers": a["providers"], "created": a["created"], "last_login": a["last_login"],
                    "last_seen": iso(seen.get(a["uid"], (0,))[0]), "questions": asked.get(a["uid"], 0),
                    "disabled": a["disabled"]} for a in auth), key=lambda x: x["created"] or "", reverse=True)
    return {
        "online": online,
        "hour": sum(now - t <= 3600 for t, _ in seen.values()),
        "today": sum(now - t <= 86400 for t, _ in seen.values()),
        "accounts": rows,
        "questions": sorted(questions, key=lambda q: q["at"] or "", reverse=True),
        "wishes": sorted(wishes, key=lambda w: w["at"] or "", reverse=True),
        "reads": len(users) + len(rides) + len(turns),
    }


def traffic():
    by, recent = {}, []
    kinds = {"/route/stream": "规划路线", "/route/plan": "规划路线", "/route": "规划路线", "/route/refine": "微调路线",
             "/route/prescore": "预热打分"}
    for e in logs(TRAFFIC_MIN):
        j, where = e.get("jsonPayload", {}), "GKE" if e["resource"]["type"] == "k8s_container" else "Cloud Run"
        ev, pth = j.get("event"), j.get("http_path") or ""
        kind = "顾问回答" if ev in ("advisor_turn", "advisor_failed") else kinds.get(pth, pth or ev)
        labels = e["resource"].get("labels", {})
        recent.append({"at": e.get("timestamp"), "where": where, "kind": kind, "path": pth,
                       "ms": j.get("latency_ms"), "ok": ev in ("route_completed", "advisor_turn"),
                       "status": j.get("status_code"), "error": j.get("error_type"),
                       "pod": labels.get("pod_name") or labels.get("revision_name") or ""})
        s = by.setdefault(where, {"routes": [], "route_failed": 0, "advisor": [], "advisor_failed": 0, "failed": {}})
        event, path = j.get("event"), j.get("http_path") or ""
        if event == "route_completed" and path in ("/route/stream", "/route/plan", "/route/refine", "/route"):
            s["routes"].append(j.get("latency_ms") or 0)
        elif event == "route_failed":
            s["route_failed"] += 1
        elif event == "advisor_turn":
            s["advisor"].append(j.get("latency_ms") or 0)
        elif event == "advisor_failed":
            s["advisor_failed"] += 1
        if event in ("route_failed", "request_failed") and path:
            key = f"{path} {j.get('status_code', '')}".strip()
            s["failed"][key] = s["failed"].get(key, 0) + 1
    return recent, {where: {"routes": len(s["routes"]), "route_p50_ms": pct(s["routes"], 50), "route_p95_ms": pct(s["routes"], 95),
                    "route_failed": s["route_failed"], "advisor": len(s["advisor"]),
                    "advisor_p50_ms": pct(s["advisor"], 50), "advisor_p95_ms": pct(s["advisor"], 95),
                    "advisor_failed": s["advisor_failed"],
                    "failed": sorted(s["failed"].items(), key=lambda kv: -kv[1])[:6]} for where, s in by.items()}


def cpu(text):
    return int(text[:-1]) if text.endswith("m") else int(float(text) * 1000)


def mem(text):
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}
    return next((float(text[:-2]) * f for u, f in units.items() if text.endswith(u)), 0.0)


def cluster():
    nodes = json.loads(kubectl("get", "nodes", "-o", "json"))["items"]
    pods = json.loads(kubectl("-n", NAMESPACE, "get", "pods", "-o", "json"))["items"]
    usage = {}
    try:
        for line in kubectl("-n", NAMESPACE, "top", "pods", "--no-headers").splitlines():
            name, c, m = line.split()[:3]
            usage[name] = (cpu(c), mem(m))
    except Exception:
        pass  # metrics-server is optional: the counts still show
    apps = {}
    for p in pods:
        app = p["metadata"].get("labels", {}).get("app") or p["metadata"]["name"].rsplit("-", 2)[0]
        a = apps.setdefault(app, {"name": app, "ready": 0, "total": 0, "restarts": 0, "cpu_m": 0, "mem_max_mi": 0, "pending": 0})
        statuses = p.get("status", {}).get("containerStatuses", [])
        a["total"] += 1
        a["ready"] += bool(statuses) and all(s.get("ready") for s in statuses)
        a["restarts"] += sum(s.get("restartCount", 0) for s in statuses)
        a["pending"] += p.get("status", {}).get("phase") == "Pending"
        c, m = usage.get(p["metadata"]["name"], (0, 0.0))
        a["cpu_m"] += c
        a["mem_max_mi"] = max(a["mem_max_mi"], round(m))
    ready = sum(any(c["type"] == "Ready" and c["status"] == "True" for c in n["status"].get("conditions", [])) for n in nodes)
    return {"nodes_ready": ready, "nodes": len(nodes), "apps": sorted(apps.values(), key=lambda a: a["name"]),
            "metrics": bool(usage)}


def collect():
    data, errors = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(), "online_minutes": ONLINE_MIN,
                    "traffic_minutes": TRAFFIC_MIN}, {}
    with ThreadPoolExecutor(3) as pool:
        jobs = {"people": pool.submit(people_and_questions), "traffic": pool.submit(traffic), "cluster": pool.submit(cluster)}
        for name, job in jobs.items():
            try:
                data[name] = job.result()
                if name == "traffic":
                    data["recent"], data["traffic"] = data["traffic"]
            except Exception as error:  # one source down must not hide the others
                errors[name] = f"{type(error).__name__}: {error}"[:300]
    data["errors"] = errors
    return data


# ---- Server: localhost only (console.sh publishes the port on 127.0.0.1) -------------------------------------------

PAGE = Path(__file__).parent / "index.html"


class Handler(BaseHTTPRequestHandler):
    def send(self, code, body, kind):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(body)

    def json(self, code, value):
        self.send(code, json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        args = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/":
            return self.send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        if url.path == "/data":
            with _lock:
                if args.get("fresh") or _cache["data"] is None or time.time() - _cache["at"] > CACHE_S:
                    _cache["data"], _cache["at"] = collect(), time.time()
                return self.json(200, _cache["data"])
        if url.path == "/answer":
            ids = [args.get(k, "") for k in ("uid", "ride", "turn")]
            if not all(ID.fullmatch(i) for i in ids):
                return self.json(400, {"error": "bad id"})
            try:
                return self.json(200, answer(*ids))
            except Exception as error:
                return self.json(502, {"error": str(error)[:300]})
        self.json(404, {"error": "not found"})

    def log_message(self, *args):
        pass  # nothing about riders goes to the terminal


if __name__ == "__main__":
    print(f"Cycleur console on http://localhost:{PORT} (read only)", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
