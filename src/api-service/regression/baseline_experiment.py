"""What should "good" and "poor" be measured against? Compares baselines on the regression cases (stage 1, issue 7).

A cell's match (its colour, and the cost the search gives its roads) is its scores standardized against a baseline
(route_search.cell_mismatch): today the whole region scored in advance by the current model. That ties live scoring to a
region-wide precomputation: after a new model, the region has no scores for it and the app falls back to the cells of
the request. The baselines compared:

  region         every scored cell of the region (today; 135,788 cells in Greater Boston, rescored after each model)
  request        only the cells of this request (the fallback; nothing scored in advance)
  sample_<n>     n cells drawn at random from the region (a small, fixed set to score once per model)
  model_mix      the model's own predictions on its training places (25 places in 6 states, written by every training run)

For each case it measures, against "region": how far the colours move (mean change of the 0..1 match, share of cells
that change third of the colour scale: poor / middle / good), whether the offered routes change, and how much worse the
routes fit when judged by the region yardstick. For "request" it also measures how one cell's colour changes from one
request to another. From src/api-service:

  python -m regression.baseline_experiment --regions-root <folder> --predictions <folder with predictions*.parquet> \
      --out baseline.json
"""
import argparse
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
REGION = "city_ma_greater_boston"


def thirds(match: np.ndarray) -> np.ndarray:
    return np.minimum((match * 3).astype(int), 2)


def spearman(a: np.ndarray, b: np.ndarray) -> float:
    ok = ~(np.isnan(a) | np.isnan(b))
    if ok.sum() < 3:
        return float("nan")
    ra, rb = (np.argsort(np.argsort(x[ok])) for x in (a, b))
    return float(np.corrcoef(ra, rb)[0, 1])


def shared(graph, a, b) -> float:
    """Share of route a's length on roads that route b also uses."""
    common = np.isin(a.edges, b.edges)
    return float(graph.length[np.array(a.edges)[common]].sum() / a.length_m) if a.length_m else 1.0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--regions-root", required=True)
    parser.add_argument("--predictions", required=True, help="folder with the training run's predictions*.parquet")
    parser.add_argument("--samples", default="500,2000", help="sizes of the random region samples")
    parser.add_argument("--region", default=REGION)
    parser.add_argument("--case", action="append", help="only this case (repeatable)")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    os.environ["REGIONS_ROOT"] = str(Path(args.regions_root).resolve())
    sys.path.insert(0, str(ROOT))

    import pyarrow.parquet as pq

    from api import regions, route_search
    from api.schemas import DIMENSION_NAMES
    from regression.cases import PREFERENCES, build, load_cases, must_have, weights

    cases = [c for c in load_cases(args.region, args.case) if c.expect_status is None]
    region_ref = regions.baseline(args.region)
    rng = np.random.default_rng(0)
    mix = np.vstack([np.array([pq.read_table(f).column(d).to_numpy() for d in DIMENSION_NAMES], float).T
                     for f in sorted(Path(args.predictions).glob("predictions*.parquet"))])
    baselines = {"region": region_ref, "request": None}
    for n in (int(s) for s in args.samples.split(",") if s):
        baselines[f"sample_{n}"] = region_ref[rng.choice(len(region_ref), n, replace=False)]
    baselines["model_mix"] = mix[~np.isnan(mix).any(axis=1)]
    print(f"{len(cases)} cases; baseline sizes: " + ", ".join(f"{k} {'per request' if v is None else len(v)}" for k, v in baselines.items()),
          flush=True)

    rows, per_cell = [], defaultdict(lambda: defaultdict(list))     # per_cell[preference][cell] = matches under "request"
    for case in cases:
        built = build(case)
        graph, prep, X = built.graph, built.prep, built.X
        ids = prep.cell_ids(graph)
        # Colours: every preference
        colours = {}
        for pref in PREFERENCES:
            direction, _ = route_search.split_preference(weights(pref))
            match = {name: 1 - route_search.cell_mismatch(X, direction, must_have(pref), ref) for name, ref in baselines.items()}
            for cell, m in zip(ids, match["request"]):
                if not np.isnan(m):
                    per_cell[pref][cell].append(float(m))
            ok = ~np.isnan(match["region"])
            colours[pref] = {name: {"mean_abs_change": float(np.nanmean(np.abs(m[ok] - match["region"][ok]))),
                                    "third_changed": float(np.mean(thirds(m[ok]) != thirds(match["region"][ok]))),
                                    "spearman": spearman(m, match["region"]),
                                    "mean_match": float(np.nanmean(m))}
                             for name, m in match.items()}
        # Routes: the case's own preference
        results, seconds = {}, {}
        for name, ref in baselines.items():
            started = time.perf_counter()
            results[name] = route_search.search(graph, prep, X, built.weights, built.must_have, ref, add_alternatives=True)
            seconds[name] = round(time.perf_counter() - started, 2)
        yard = results["region"]
        cell_mis = np.full(len(graph.cell_list), np.nan)
        cell_mis[prep.cells] = yard.mismatch
        edge_mis = route_search.edge_mismatch(graph, cell_mis)

        def under_region(c):            # a route's match judged by the region baseline
            return float(1 - (graph.length[c.edges] * edge_mis[c.edges]).sum() / c.length_m)

        best_region = max(under_region(c) for c in yard.options.values()) if yard.options else under_region(yard.shortest)
        rec_region = yard.options.get(yard.recommended, yard.shortest)
        routes = {}
        for name, r in results.items():
            rec = r.options.get(r.recommended, r.shortest)
            best = max(under_region(c) for c in r.options.values()) if r.options else under_region(r.shortest)
            routes[name] = {"options": len(r.options),
                            "same_options": {k: c.edges for k, c in r.options.items()} == {k: c.edges for k, c in yard.options.items()},
                            "recommended_on_region_route": round(shared(graph, rec, rec_region), 3),
                            "best_match_by_region_yardstick": round(best, 4),
                            "loss_vs_region": round(best_region - best, 4),
                            "longest_detour": round(max((c.length_m / prep.base_length - 1 for c in r.options.values()), default=0), 3),
                            "search_s": seconds[name]}
        rows.append({"case": case.name, "preference": case.preference, "cells": len(ids), "base_m": round(prep.base_length),
                     "colours": colours, "routes": routes})
        print(f"  {case.name:30s} {len(ids):5d} cells  "
              + "  ".join(f"{n}: {'=' if v['same_options'] else '≠'} loss {v['loss_vs_region']:+.3f}" for n, v in routes.items() if n != "region"),
              flush=True)

    # How one cell's colour moves between requests when each request is its own baseline
    spread = []
    for pref, cells in per_cell.items():
        for values in cells.values():
            if len(values) >= 2:
                spread.append((max(values) - min(values), len(set(thirds(np.array(values)).tolist())) > 1))
    stability = {"cells_in_two_or_more_requests": len(spread),
                 "median_range": float(np.median([s for s, _ in spread])) if spread else None,
                 "share_changing_third": float(np.mean([c for _, c in spread])) if spread else None}

    names = list(baselines)
    table = {}
    for name in names:
        col = [c for r in rows for c in (r["colours"][p][name] for p in PREFERENCES)]
        rt = [r["routes"][name] for r in rows]
        table[name] = {"cells_in_baseline": None if baselines[name] is None else len(baselines[name]),
                       "colour_mean_abs_change": round(float(np.mean([c["mean_abs_change"] for c in col])), 4),
                       "colour_third_changed": round(float(np.mean([c["third_changed"] for c in col])), 4),
                       "colour_rank_correlation": round(float(np.nanmean([c["spearman"] for c in col])), 4),
                       "mean_match": round(float(np.mean([c["mean_match"] for c in col])), 4),
                       "same_options": round(float(np.mean([x["same_options"] for x in rt])), 3),
                       "recommended_on_region_route": round(float(np.mean([x["recommended_on_region_route"] for x in rt])), 3),
                       "mean_loss_vs_region": round(float(np.mean([x["loss_vs_region"] for x in rt])), 4),
                       "worst_loss_vs_region": round(float(np.max([x["loss_vs_region"] for x in rt])), 4),
                       "mean_options": round(float(np.mean([x["options"] for x in rt])), 2)}
    out = {"region": args.region, "cases": len(rows), "preferences": list(PREFERENCES), "summary": table,
           "request_stability": stability, "rows": rows}
    Path(args.out).write_text(json.dumps(out, indent=1))

    print("\n| baseline | cells | colour change | cells changing third | rank corr. | same options | rec. route shared | "
          "match loss (mean / worst) | options |")
    print("|---|---|---|---|---|---|---|---|---|")
    for name, t in table.items():
        print(f"| {name} | {t['cells_in_baseline'] or 'per request'} | {t['colour_mean_abs_change']:.3f} | {t['colour_third_changed']:.0%} "
              f"| {t['colour_rank_correlation']:.3f} | {t['same_options']:.0%} | {t['recommended_on_region_route']:.0%} "
              f"| {t['mean_loss_vs_region']:+.3f} / {t['worst_loss_vs_region']:+.3f} | {t['mean_options']:.2f} |")
    print(f"\nrequest baseline, one cell across requests: {stability}")


if __name__ == "__main__":
    main()
