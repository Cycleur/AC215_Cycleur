"""Run the regression cases and compare two runs (snapshots), from src/api-service:

  # locally, through the same code path as POST /route/plan + /route/stream (precomputed scores; the preference comes
  # from cases.json instead of Gemini, and no cell goes to the Model Service)
  REGIONS_ROOT=<folder with regions/> python -m regression.run local --region city_ma_greater_boston --out before.json

  # against a running app, through the frontend's /api proxy (the deployed site, or docker compose); the Firebase ID token
  # of a signed-in user is read from GREENPATH_ID_TOKEN and never printed. One request at a time.
  python -m regression.run http --url https://<frontend> --region city_ma_greater_boston --out prod-before.json

  # what changed between two runs: routes, lengths, matches and where the time went. With --regions-root, every route of
  # both runs is also re-measured with one fixed yardstick (regression/yardstick.py) and compared at equal detour budgets
  python -m regression.run compare before.json after.json --regions-root <folder with regions/>

Routes are compared by their geometry (a hash of the coordinates), so local and HTTP runs can be compared too.
"""
import argparse
import hashlib
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def geometry_hash(coordinates) -> str:
    rounded = [[round(float(x), 5), round(float(y), 5)] for x, y in coordinates]
    return hashlib.sha1(json.dumps(rounded).encode()).hexdigest()[:12]


def encode_line(coords) -> str:
    """(lon, lat) points as Google's encoded polyline at 5 decimals (about 1 m), so that snapshots with long routes stay
    under git's 1 MB limit (about a quarter of the size of a list of numbers)."""
    out, last = [], (0, 0)
    for x, y in coords:
        point = (round(float(y) * 1e5), round(float(x) * 1e5))         # lat, lon
        for value, before in zip(point, last):
            d = value - before
            d = ~(d << 1) if d < 0 else d << 1
            while d >= 0x20:
                out.append(chr((0x20 | (d & 0x1F)) + 63))
                d >>= 5
            out.append(chr(d + 63))
        last = point
    return "".join(out)


def decode_line(text: str) -> list[list[float]]:
    coords, i, values = [], 0, [0, 0]
    while i < len(text):
        for k in (0, 1):
            shift = result = 0
            while True:
                b = ord(text[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            values[k] += ~(result >> 1) if result & 1 else result >> 1
        coords.append([values[1] / 1e5, values[0] / 1e5])
    return coords


def route_coords(route: dict) -> list | None:
    """The (lon, lat) points of a snapshot route: "line" (encoded), or "coords" in older snapshots; None without them."""
    if "line" in route:
        return decode_line(route["line"])
    return route.get("coords")


def summary(response: dict) -> dict:
    """The parts of a RouteResponse that a change to the search or the data can move."""
    routes = [{"kind": r["kind"], "distance_m": r["distance_m"], "detour": r["detour"], "match": r["match"],
               "alternative": r.get("alternative", False), "geometry": geometry_hash(r["geometry"]["coordinates"]),
               "line": encode_line(r["geometry"]["coordinates"])}
              for r in response["routes"]]
    over = [r["kind"] for r in routes[1:] if r["detour"] > response["max_detour"] + 1e-4]
    return {"routes": routes, "recommended": response["recommended"], "improved": response["improved"],
            "max_detour": response["max_detour"], "candidates": len(response["candidates"]),
            "cells_scored": response["cells_scored"], "cells_without_score": response["cells_without_score"],
            "timings_ms": response["timings_ms"], "over_limit": over}


def _git() -> str:
    """The commit the code comes from, with -dirty when tracked files have changes."""
    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    try:
        commit = git("rev-parse", "--short", "HEAD")
        return commit + ("-dirty" if commit and git("status", "--porcelain", "--untracked-files=no") else "")
    except OSError:
        return ""


def _header(mode: str, label: str, extra: dict) -> dict:
    return {"label": label, "mode": mode, "git": _git(), "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "machine": platform.platform(), **extra}


def _body(case, prefs) -> dict:
    (o_lat, o_lon), (d_lat, d_lon) = case.origin, case.destination
    return {"origin": {"lat": o_lat, "lon": o_lon}, "destination": {"lat": d_lat, "lon": d_lon}, "region_id": case.region,
            "score_source": "precomputed", "max_detour": case.max_detour, "max_extra_m": case.max_extra_m,
            "text": prefs[case.preference]["text"]}


def _print_line(row: dict) -> None:
    if row["status"] != "ok":
        print(f"  {row['key']:48s} error {row.get('error_status')}: {row.get('detail', '')[:70]}", flush=True)
        return
    t = row["timings_ms"]
    print(f"  {row['key']:48s} {len(row['routes']) - 1} options  total {row['total_ms'] / 1000:6.1f} s  (plan {row['plan_ms'] / 1000:.1f}, "
          f"prepare {t.get('prepare', 0) / 1000:.1f}, scores {t.get('parse_and_predict', 0) / 1000:.1f}, search {t.get('search', 0) / 1000:.1f})"
          + (f"  OVER LIMIT: {row['over_limit']}" if row["over_limit"] else ""), flush=True)


# ---------- local ----------

class SignInExpired(RuntimeError):
    pass


def run_local(cases, add) -> None:
    """Run every case; add(row) records each result as soon as it is known."""
    from api import model_client, preference_parser, routing
    from api.routing import RoutePlanRequest, RouteRequest
    from api.schemas import AgentResult, DimensionWeight, Preference, TileScore
    from regression.cases import PREFERENCES

    current = {}

    def parsed(text, ask=None):       # the case's preference instead of a Gemini call
        p = PREFERENCES[current["preference"]]
        weights = [DimensionWeight(dimension=d, reason="regression case", weight=w) for d, w in p["weights"].items()]
        return AgentResult(preference=Preference(weights=weights, must_have=p.get("must_have", [])), attempts=[], used_fallback=False)

    def no_model(tiles, on_batch=None):   # cells without a precomputed score stay unscored, as when the Model Service is down
        current["model_cells"] += len(tiles)
        rows = [TileScore(h3_index=t.h3_index, scores=None, status="not_downloaded") for t in tiles]
        if on_batch:
            on_batch(rows)
        return rows

    preference_parser.get_preference, model_client.predict = parsed, no_model
    for case in cases:
        current.update(preference=case.preference, model_cells=0)
        body = _body(case, PREFERENCES)
        row = {"key": case.key, "name": case.name, "region": case.region, "preference": case.preference}
        started = time.perf_counter()
        try:
            routing.plan(RoutePlanRequest(**{k: v for k, v in body.items() if k != "text"}))
            row["plan_ms"] = round((time.perf_counter() - started) * 1000, 1)
            started = time.perf_counter()
            response = routing.plan_route(RouteRequest(**body)).model_dump()
            row.update(status="ok", stream_ms=round((time.perf_counter() - started) * 1000, 1), **summary(response))
            row["total_ms"] = round(row["plan_ms"] + row["stream_ms"], 1)
            row["model_cells"] = current["model_cells"]
        except Exception as exc:          # the HTTP error the API would answer with (routers/route.py)
            from api.routers.route import _EXPECTED, error_status
            status = error_status(exc) if isinstance(exc, _EXPECTED) else 500
            row.update(status="error", error_status=status, detail=f"{type(exc).__name__}: {exc}")
            if getattr(exc, "code", None):
                row["error_code"] = exc.code
        add(row)


# ---------- http ----------

def run_http(cases, url: str, prefix: str, token: str | None, add) -> None:
    """Run every case against a running app, one request at a time; add(row) records each result as soon as it is known."""
    import httpx
    from regression.cases import PREFERENCES

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(timeout=httpx.Timeout(900, connect=30), headers=headers) as client:
        for case in cases:
            body = _body(case, PREFERENCES)
            row = {"key": case.key, "name": case.name, "region": case.region, "preference": case.preference}
            started = time.perf_counter()
            r = client.post(f"{url}{prefix}/route/plan", json={k: v for k, v in body.items() if k != "text"})
            row["plan_ms"] = round((time.perf_counter() - started) * 1000, 1)
            if r.status_code in (401, 403):
                detail = r.json().get("detail", "") if r.headers.get("content-type", "").startswith("application/json") else ""
                raise SignInExpired(f"{r.status_code} from {url} ({detail or 'no detail'}): reload the site, copy the ID token again "
                                    "(it lasts one hour)")
            if r.status_code != 200:
                answer = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
                row.update(status="error", error_status=r.status_code, detail=str(answer.get("detail", r.text))[:300])
                if answer.get("code"):
                    row["error_code"] = answer["code"]
                add(row)
                continue
            started = time.perf_counter()
            with client.stream("POST", f"{url}{prefix}/route/stream", json=body) as resp:
                if resp.status_code != 200:
                    resp.read()
                    row.update(status="error", error_status=resp.status_code, detail=resp.text[:300])
                else:
                    for line in resp.iter_lines():
                        if not line.strip():
                            continue
                        event = json.loads(line)
                        if event["type"] == "result":
                            row.update(status="ok", **summary(event))
                        elif event["type"] == "error":
                            row.update(status="error", error_status=event["status"], detail=event["detail"])
            row["stream_ms"] = round((time.perf_counter() - started) * 1000, 1)
            row["total_ms"] = round(row["plan_ms"] + row["stream_ms"], 1)
            add(row)


# ---------- compare ----------

def _median(values):
    return statistics.median(values) if values else float("nan")


def compare(a: dict, b: dict, fixed=None) -> str:
    """A Markdown report of what changed from run a to run b. fixed(row) -> the fixed-yardstick match of each route of a
    row (regression/yardstick.py), or None to leave out the comparison at equal detour budgets."""
    rows_a, rows_b = {r["key"]: r for r in a["results"]}, {r["key"]: r for r in b["results"]}
    lines = [f"**{a.get('label') or 'A'}** ({a['mode']}, {a.get('git', '')}) → **{b.get('label') or 'B'}** ({b['mode']}, {b.get('git', '')})", "",
             "| case | routes | options | max detour | longest option | best match | total s | search s |",
             "|---|---|---|---|---|---|---|---|"]
    changed, ratios, broken = 0, [], []
    for key in [k for k in rows_a if k in rows_b]:
        x, y = rows_a[key], rows_b[key]
        name = key.split("/", 1)[1]
        if x["status"] != "ok" or y["status"] != "ok":
            state = lambda r: "ok" if r["status"] == "ok" else " ".join(str(x) for x in ("error", r.get("error_status"), r.get("error_code")) if x)
            lines.append(f"| {name} | {state(x)} → {state(y)} | | | | | | |")
            changed += state(x) != state(y)
            continue
        same = {r["kind"]: r["geometry"] for r in x["routes"]} == {r["kind"]: r["geometry"] for r in y["routes"]}
        changed += not same
        broken += [f"{name}: {k}" for k in y["over_limit"]]
        longest = lambda r: max((o["detour"] for o in r["routes"][1:]), default=0)
        best = lambda r: max(o["match"] for o in r["routes"])
        ta, tb = x["total_ms"] / 1000, y["total_ms"] / 1000
        ratios.append(ta / tb if tb else float("nan"))
        lines.append(f"| {name} | {'same' if same else '**changed**'} | {len(x['routes']) - 1} → {len(y['routes']) - 1} "
                     f"| {x['max_detour']:+.0%} | {longest(x):+.0%} → {longest(y):+.0%} | {best(x):.3f} → {best(y):.3f} "
                     f"| {ta:.1f} → {tb:.1f} | {x['timings_ms'].get('search', 0) / 1000:.1f} → {y['timings_ms'].get('search', 0) / 1000:.1f} |")
    only = sorted(set(rows_a) ^ set(rows_b))
    lines += ["", f"- Cases compared: {len(set(rows_a) & set(rows_b))}; with other routes or another outcome: {changed}"
              + (f"; only in one run: {', '.join(only)}" if only else ""),
              f"- Median speed-up of the whole request (plan + stream): {_median(ratios):.2f}x",
              f"- Options over the detour limit in {b.get('label') or 'B'}: {', '.join(broken) if broken else 'none'}"]
    if fixed is not None:
        lines += ["", *_fit_report(rows_a, rows_b, fixed)]
    return "\n".join(lines)


def _fit_report(rows_a: dict, rows_b: dict, fixed) -> list[str]:
    """How well the routes fit the preference, by one fixed yardstick, at equal detour budgets."""
    from regression.yardstick import TIERS, best_within

    head = " | ".join(f"best ≤ {t:+.0%}" for t in TIERS)
    lines = ["**Fit to the preference at equal detour** (one fixed yardstick for both runs: the best route at most this much "
             "longer than the shortest; Δ > 0 means the second run found better-fitting routes)", "",
             f"| case | preference | {head} |", "|---|---|" + "---|" * len(TIERS)]
    deltas, missing = {t: [] for t in TIERS}, []
    for key in [k for k in rows_a if k in rows_b]:
        x, y = rows_a[key], rows_b[key]
        if x["status"] != "ok" or y["status"] != "ok":
            continue
        mx, my = fixed(x), fixed(y)
        if mx is None or my is None:
            missing.append(key.split("/", 1)[1])
            continue
        cells = []
        for t in TIERS:
            bx, by = best_within(x, mx, t), best_within(y, my, t)
            deltas[t].append((by - bx, key.split("/", 1)[1]))
            cells.append(f"{bx:.3f} → {by:.3f}" + (f" (**{by - bx:+.3f}**)" if abs(by - bx) > 0.005 else ""))
        lines.append(f"| {key.split('/', 1)[1]} | {x['preference']} | " + " | ".join(cells) + " |")
    lines.append("")
    for t in TIERS:
        d = deltas[t]
        if not d:
            continue
        better, worse = sum(v > 0.005 for v, _ in d), sum(v < -0.005 for v, _ in d)
        low = min(d)
        lines.append(f"- Within {t:+.0%}: mean Δ {np.mean([v for v, _ in d]):+.3f}; better in {better}, worse in {worse}, "
                     f"about the same in {len(d) - better - worse} of {len(d)}"
                     + (f"; largest drop {low[0]:+.3f} ({low[1]})" if low[0] < -0.005 else ""))
    if missing:
        lines.append(f"- Not re-measured (snapshot without route geometry, made before this check existed): {', '.join(missing)}")
    return lines


# ---------- command line ----------

def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("local", "http"):
        p = sub.add_parser(name)
        p.add_argument("--region", help="only the cases of this region")
        p.add_argument("--case", action="append", help="only this case (repeatable)")
        p.add_argument("--out", required=True, help="the snapshot file to write")
        p.add_argument("--label", default="", help="a name for this run in comparisons")
        p.add_argument("--resume", action="store_true", help="keep the results already in --out and run only the other cases")
    sub.choices["local"].add_argument("--regions-root", help="sets REGIONS_ROOT (default: the variable, else the bucket)")
    sub.choices["local"].add_argument("--networks-root", help="sets NETWORKS_ROOT: the state road networks, in tiles, which "
                                                              "every region is routed on (default: the variable; none when "
                                                              "the regions are local, so give it with --regions-root)")
    sub.choices["http"].add_argument("--url", required=True, help="the frontend (or the API with --prefix '')")
    sub.choices["http"].add_argument("--prefix", default="/api", help="path before /route/... (the frontend proxies under /api)")
    sub.choices["http"].add_argument("--token-env", default="GREENPATH_ID_TOKEN", help="variable holding the Firebase ID token")
    p = sub.add_parser("compare")
    p.add_argument("before")
    p.add_argument("after")
    p.add_argument("--regions-root", help="re-measure every route with one fixed yardstick (needs the regions' scores)")
    args = parser.parse_args(argv)

    if args.command == "compare":
        fixed = None
        if args.regions_root:
            os.environ["REGIONS_ROOT"] = str(Path(args.regions_root).resolve())
            sys.path.insert(0, str(ROOT))
            from regression.yardstick import fixed_matches as fixed
        print(compare(*(json.loads(Path(f).read_text()) for f in (args.before, args.after)), fixed=fixed))
        return
    if args.command == "local" and args.regions_root:
        os.environ["REGIONS_ROOT"] = str(Path(args.regions_root).resolve())
    if args.command == "local" and args.networks_root:
        os.environ["NETWORKS_ROOT"] = str(Path(args.networks_root).resolve())
    sys.path.insert(0, str(ROOT))
    from regression.cases import load_cases           # imports api: REGIONS_ROOT must be set by now

    cases = load_cases(args.region, args.case)
    if not cases:
        sys.exit("no cases match")
    # where the regions were read from, without the local path (snapshots go into git)
    where = lambda name: "a local folder" if os.getenv(name) else "the bucket"
    extra = ({"regions_root": where("REGIONS_ROOT"), "networks": where("NETWORKS_ROOT") if os.getenv("NETWORKS_ROOT") or not os.getenv("REGIONS_ROOT") else "none"}
             if args.command == "local" else {"url": args.url})
    header, results = _header(args.command, args.label, extra), []
    expected = {c.key: c.expect_status for c in load_cases()}
    codes = {c.key: c.expect_code for c in load_cases()}
    if args.resume and Path(args.out).exists():           # an interrupted run: keep what it measured
        old = json.loads(Path(args.out).read_text())
        header = {k: v for k, v in old.items() if k not in ("unexpected", "results")}
        results = [r for r in old["results"] if r["status"] == "ok" or (r.get("error_status") == expected.get(r["key"])
                                                                         and r.get("error_code") == (codes.get(r["key"]) or r.get("error_code")))]
        cases = [c for c in cases if c.key not in {r["key"] for r in results}]
    print(f"{len(cases)} cases to run, {args.command}" + (f" ({len(results)} kept from {args.out})" if results else ""), flush=True)

    def unexpected():
        return [r["key"] for r in results if (r["status"] == "ok") != (expected[r["key"]] is None)
                or (expected[r["key"]] and r.get("error_status") != expected[r["key"]])
                or (codes[r["key"]] and r.get("error_code") != codes[r["key"]])]

    def add(row):               # the file is rewritten after every case, so an interrupted run keeps what it measured
        results.append(row)
        _print_line(row)
        Path(args.out).write_text(json.dumps({**header, "unexpected": unexpected(), "results": results}, separators=(",", ":")))  # compact: snapshots stay under the 1 MB limit for git

    if args.command == "http" and not os.getenv(args.token_env):
        sys.exit(f"{args.token_env} is empty: copy the ID token from the signed-in site and export it first")
    try:
        if args.command == "local":
            run_local(cases, add)
        else:
            run_http(cases, args.url.rstrip("/"), args.prefix, os.getenv(args.token_env), add)
    except SignInExpired as exc:
        sys.exit(f"{exc}. The {len(results)} cases measured so far are in {args.out}; run the same command with --resume "
                 "to measure the rest.")
    wrong = unexpected()
    print(f"wrote {args.out}" + (f"; NOT AS EXPECTED: {', '.join(wrong)}" if wrong else "; every case as expected"))


if __name__ == "__main__":
    main()
