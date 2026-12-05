# Build a bike-routing graph for one area from an OpenStreetMap extract, and record which H3 cells every
# road segment passes through (so a segment's score can later be read from the cells under it).
# Run offline; the API service only loads the output files (src/api-service/api/road_graph.py).
#
#   python build_graph.py --city city_ma_boston_big --pbf massachusetts-240101.osm.pbf
#
# Output folder (default ../api-service/data/graphs/<city>/):
#   nodes.parquet         node (0..N-1), lon, lat, signal (traffic lights there)
#   edges.parquet         u, v, length_m, highway, cells (list of H3 ids, in travel order), coords (flat lon,lat,lon,lat,...),
#                         way_id, maxspeed_mph, lit, surface, bike, oneway (see attributes.py; empty = not mapped)
#   restrictions.parquet  from_way, via (node), to_way, kind ("no" or "only"): turn restrictions
#
# Simplifications: the graph is undirected (one-way streets and turn restrictions are recorded but not obeyed by the
# route search), and only the largest connected component is kept.
import argparse
import math
from pathlib import Path

import h3
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from attributes import edge_attributes, restriction, tags_of

CONFIG = Path(__file__).resolve().parents[1] / "data-collector" / "configs" / "1026_Full_data.yaml"


# ---------- Pure helpers (unit-tested) ----------

# Metres per degree of longitude / latitude at this latitude (flat-earth approximation, fine for a city)
def metres_per_degree(lat):
    return 111320.0 * math.cos(math.radians(lat)), 110540.0


# Length in metres of a polyline given as [(lon, lat), ...]
def polyline_length_m(coords):
    total = 0.0
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        kx, ky = metres_per_degree((y0 + y1) / 2)
        total += math.hypot((x1 - x0) * kx, (y1 - y0) * ky)
    return total


# Points along the polyline at most step_m apart, always including the first and last vertex
def sample_polyline(coords, step_m=40.0):
    points = [coords[0]]
    for (x0, y0), (x1, y1) in zip(coords, coords[1:]):
        kx, ky = metres_per_degree((y0 + y1) / 2)
        n = max(1, math.ceil(math.hypot((x1 - x0) * kx, (y1 - y0) * ky) / step_m))
        points += [(x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n) for i in range(1, n + 1)]
    return points


# H3 cells the polyline passes through, in the order they are first visited, without repeats
def cells_along(coords, res=10, step_m=40.0):
    seen = {}
    for lon, lat in sample_polyline(coords, step_m):
        seen.setdefault(h3.latlng_to_cell(lat, lon, res), None)
    return list(seen)


# Boolean mask over nodes 0..n-1 marking the largest connected component
def largest_component(u, v, n):
    graph = coo_matrix((np.ones(len(u)), (u, v)), shape=(n, n))
    _, labels = connected_components(graph, directed=False)
    return labels == np.bincount(labels).argmax()


# ---------- Reading OSM ----------

def bbox_of(city, config=CONFIG):
    import yaml
    for area in yaml.safe_load(Path(config).read_text(encoding="utf-8"))["areas"]:
        if area["area_id"] == city:
            return area["bbox"]                      # [west, south, east, north]
    raise KeyError(f"{city} is not in {config}")


# pyrosm reads the whole state file and keeps what falls inside the bounding box (slow, a few minutes); bbox None keeps
# everything (a whole state: 20 GB of memory or more)
def read_network(pbf, bbox, network_type="cycling"):
    import pyrosm
    osm = pyrosm.OSM(str(pbf), bounding_box=None if bbox is None else list(bbox))
    nodes, edges = osm.get_network(network_type=network_type, nodes=True)
    return nodes, edges, read_restrictions(osm)


# ---------- Building ----------

# Turn restrictions from the relations pyrosm read: (from way, via OSM node, to way, "no" | "only")
def read_restrictions(osm):
    if getattr(osm, "_relations", None) is None:
        osm._read_pbf()          # private to pyrosm (0.19): its public reader drops relations without a shape
    relations = osm._relations
    text = lambda x: x.decode() if isinstance(x, bytes) else str(x)
    found = []
    for tags, members in zip(relations["tags"], relations["members"]):
        parts = zip(members["member_type"], members["member_role"], members["member_id"])
        rule = restriction(tags_of(tags), [(text(t), text(r), int(i)) for t, r, i in parts])
        if rule:
            found.append(rule)
    return found


def build_graph(nodes, edges, h3_res=10, step_m=40.0, restrictions=()):
    edges = edges[edges.geometry.notna() & edges.u.isin(nodes.id) & edges.v.isin(nodes.id) & (edges.u != edges.v)].reset_index(drop=True)
    index = {osm_id: i for i, osm_id in enumerate(pd.unique(np.concatenate([edges.u.values, edges.v.values])))}
    u = edges.u.map(index).to_numpy()
    v = edges.v.map(index).to_numpy()
    keep_node = largest_component(u, v, len(index))
    keep_edge = keep_node[u] & keep_node[v]
    # renumber the kept nodes 0..N-1
    new_id = np.cumsum(keep_node) - 1
    node_xy = nodes.drop_duplicates("id").set_index("id").loc[list(index)][["lon", "lat"]].to_numpy()
    out_nodes = pd.DataFrame({"node": np.arange(keep_node.sum()), "lon": node_xy[keep_node, 0], "lat": node_xy[keep_node, 1]})

    # traffic lights, and where each OSM node ended up
    kept_ids = [osm_id for osm_id, i in index.items() if keep_node[i]]
    number = {osm_id: n for n, osm_id in enumerate(kept_ids)}
    extra = nodes.drop_duplicates("id").set_index("id")
    lights = set(extra.index[[tags_of(t).get("highway") == "traffic_signals" for t in extra["tags"]]]) if "tags" in extra else set()
    out_nodes["signal"] = [osm_id in lights for osm_id in kept_ids]

    rows = []
    for ui, vi, row in zip(u[keep_edge], v[keep_edge], edges[keep_edge].to_dict("records")):
        coords = [(x, y) for x, y, *_ in row["geometry"].coords]
        rows.append(dict(u=int(new_id[ui]), v=int(new_id[vi]), length_m=polyline_length_m(coords), highway=row["highway"],
                         cells=cells_along(coords, h3_res, step_m), coords=[c for p in coords for c in p],
                         **edge_attributes(row)))
    out_edges = pd.DataFrame(rows)
    out_edges["lit"] = out_edges["lit"].astype("Int8")
    out_edges["oneway"] = out_edges["oneway"].astype("int8")

    ways = set(out_edges.way_id)
    turns = [(a, number[via], b, kind) for a, via, b, kind in restrictions if via in number and a in ways and b in ways]
    info = dict(osm_edges=len(edges), dropped_by_component=int((~keep_edge).sum()), signals=int(out_nodes.signal.sum()),
                restrictions=pd.DataFrame(turns, columns=["from_way", "via", "to_way", "kind"]))
    return out_nodes, out_edges, info


# ---------- Command line ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--city", default="city_ma_boston_big", help="area name from the data-collector config (gives the bounding box)")
    ap.add_argument("--pbf", required=True, help="OpenStreetMap extract (.osm.pbf) covering the area")
    ap.add_argument("--margin", type=float, default=0.004, help="degrees added around the bounding box (same as data-collector)")
    ap.add_argument("--network-type", default="cycling")
    ap.add_argument("--h3-res", type=int, default=10)
    ap.add_argument("--step-m", type=float, default=40.0)
    ap.add_argument("--out", help="output folder; default ../api-service/data/graphs/<city>")
    a = ap.parse_args()

    w, s, e, n = bbox_of(a.city)
    bbox = [w - a.margin, s - a.margin, e + a.margin, n + a.margin]
    print(f"{a.city}: bbox {bbox}, reading {a.pbf} (this takes a few minutes)", flush=True)
    nodes, edges, restrictions = read_network(a.pbf, bbox, a.network_type)
    print(f"OSM: {len(nodes):,} nodes, {len(edges):,} segments; highway types: {edges.highway.value_counts().to_dict()}", flush=True)

    out_nodes, out_edges, info = build_graph(nodes, edges, a.h3_res, a.step_m, restrictions)
    turns = info.pop("restrictions")
    out = Path(a.out or Path(__file__).resolve().parents[1] / "api-service" / "data" / "graphs" / a.city)
    out.mkdir(parents=True, exist_ok=True)
    out_nodes.to_parquet(out / "nodes.parquet", index=False)
    out_edges.to_parquet(out / "edges.parquet", index=False)
    turns.to_parquet(out / "restrictions.parquet", index=False)
    print(f"graph: {len(out_nodes):,} nodes, {len(out_edges):,} edges, {out_edges.length_m.sum() / 1000:.1f} km; {info}")
    km = out_edges.length_m.sum()
    mapped = {name: f"{out_edges.length_m[out_edges[name].notna()].sum() / km:.0%}" for name in ("maxspeed_mph", "lit", "surface", "bike")}
    print(f"mapped by length: {mapped}; one-way {out_edges.length_m[out_edges.oneway != 0].sum() / km:.0%}; turn restrictions {len(turns)}")
    print(f"wrote {out}/")


if __name__ == "__main__":
    main()
