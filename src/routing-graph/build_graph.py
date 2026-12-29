# Build a bike-routing graph for one area from an OpenStreetMap extract, and record which H3 cells every
# road segment passes through (so a segment's score can later be read from the cells under it).
# Run offline; the API service only loads the output files (src/api-service/api/road_graph.py).
#
#   python build_graph.py --city city_ma_boston_big --pbf massachusetts-240101.osm.pbf
#
# Output folder (default ../api-service/data/graphs/<city>/):
#   nodes.parquet         node (0..N-1), lon, lat, signal (traffic lights there)
#   edges.parquet         u, v, length_m, highway, cells (list of H3 ids, in travel order), coords (flat lon,lat,lon,lat,...),
#                         way_id, maxspeed_mph, lit, surface, bike, oneway, walk (see attributes.py; empty = not mapped)
#   restrictions.parquet  from_way, via (node where the turn ends), to_way, kind ("no" or "only"), via_ways (streets in
#                         between, mostly none), hours (when it holds; empty = always): turn restrictions
#
# Roads for buses alone are left out, no road leads through a closed gate, and only the largest connected component is kept.
import argparse
import math
from concurrent.futures import ProcessPoolExecutor
from itertools import chain, repeat
from multiprocessing import get_context
from pathlib import Path

import h3
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from attributes import EDGE_COLUMNS, MAIN_ROADS, bus_only, closed_gate, edge_attributes, tags_of, turn_restrictions

CONFIG = Path(__file__).resolve().parents[1] / "data-collector" / "configs" / "1026_Full_data.yaml"
CHUNK = 20_000                                       # pieces of road a process takes at a time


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


# The island (connected component) of each of the nodes 0..n-1, numbered from 0
def islands(u, v, n):
    graph = coo_matrix((np.ones(len(u), np.int8), (u, v)), shape=(n, n))
    return connected_components(graph, directed=False)[1]


# Boolean mask over nodes 0..n-1 marking the largest connected component
def largest_component(u, v, n):
    labels = islands(u, v, n)
    return labels == np.bincount(labels).argmax()


def bbox_of(city, config=CONFIG):
    import yaml
    for area in yaml.safe_load(Path(config).read_text(encoding="utf-8"))["areas"]:
        if area["area_id"] == city:
            return area["bbox"]                      # [west, south, east, north]
    raise KeyError(f"{city} is not in {config}")


# pyrosm reads the whole state file and keeps what falls inside bbox, which takes a few minutes.
# bbox None keeps the whole state and needs 20 GB of memory or more.
def read_network(pbf, bbox, network_type="cycling"):
    import pyrosm
    osm = pyrosm.OSM(str(pbf), bounding_box=None if bbox is None else list(bbox))
    nodes, edges = osm.get_network(network_type=network_type, nodes=True)
    return nodes, edges, read_restrictions(osm)


# Turn restrictions from the relations pyrosm read, with OSM's node and way numbers (attributes.Restriction)
def read_restrictions(osm):
    if getattr(osm, "_relations", None) is None:
        osm._read_pbf()          # private to pyrosm (0.19): its public reader drops relations without a shape
    relations = osm._relations
    text = lambda x: x.decode() if isinstance(x, bytes) else str(x)
    found = []
    for tags, members in zip(relations["tags"], relations["members"]):
        parts = zip(members["member_type"], members["member_role"], members["member_id"])
        found += turn_restrictions(tags_of(tags), [(text(t), text(r), int(i)) for t, r, i in parts])
    return found


# Closed gates cut the road: each road that ends at one gets its own copy of the gate's node, so both sides can be reached
# and nothing leads through. Gates on main roads are left alone (MAIN_ROADS).
def cut_at_closed_gates(nodes, edges):
    if "tags" not in nodes:
        return nodes, edges
    tagged = nodes[nodes["tags"].notna()]
    shut = tagged.id[[closed_gate(tags_of(t)) for t in tagged["tags"]]]
    main = edges[edges.highway.isin(MAIN_ROADS)]
    shut = set(shut) - set(main.u) - set(main.v)
    if not shut:
        return nodes, edges
    at_gate = {end: np.flatnonzero(edges[end].isin(shut)) for end in ("u", "v")}
    gates = np.concatenate([edges[end].to_numpy()[rows] for end, rows in at_gate.items()])
    copies = nodes.drop_duplicates("id").set_index("id").loc[gates].reset_index()
    # The copy's number comes from its road, so it is the same in every map file that holds the road. Below 0, as OSM
    # numbers its nodes from 1 up.
    way = edges["id"] if "id" in edges else edges["u"]
    roads = pd.concat([pd.DataFrame({"way": way.to_numpy()[rows], "u": edges.u.to_numpy()[rows], "v": edges.v.to_numpy()[rows],
                                     "end": end}) for end, rows in at_gate.items()])
    copies["id"] = -1 - (pd.util.hash_pandas_object(roads, index=False).to_numpy() >> 2).astype(np.int64)
    edges = edges.copy()
    for end, new in zip(("u", "v"), np.split(copies["id"].to_numpy(), [len(at_gate["u"])])):
        edges.iloc[at_gate[end], edges.columns.get_loc(end)] = new
    return pd.concat([nodes, copies], ignore_index=True), edges


# The restrictions between streets of the graph, as a table with the graph's own node numbers. `number` maps OSM's. An
# "only" rule also counts when it leads into a road the graph leaves out: no street there may be taken by bike.
def restriction_table(rules, out_edges, number):
    named = {w for rule in rules for w in (rule.from_way, rule.to_way, *rule.via_ways)}
    nodes_of = {}
    for row in out_edges.loc[out_edges.way_id.isin(named), ["way_id", "u", "v"]].itertuples(index=False):
        nodes_of.setdefault(row.way_id, set()).update((row.u, row.v))
    rows = []
    for rule in rules:
        leaves_graph = rule.kind == "only" and not rule.via_ways and rule.to_way not in nodes_of
        if not nodes_of.keys() >= {rule.from_way, *rule.via_ways} | (set() if leaves_graph else {rule.to_way}):
            continue
        via = number.get(rule.via) if rule.via is not None else min(nodes_of[rule.via_ways[-1]] & nodes_of[rule.to_way], default=None)
        if via is not None:
            rows.append((rule.from_way, via, rule.to_way, rule.kind, list(rule.via_ways), rule.hours))
    return pd.DataFrame(rows, columns=["from_way", "via", "to_way", "kind", "via_ways", "hours"])


# The rows of edges.parquet for some pieces of road, as {column: values}. u and v are the graph's own node numbers.
def edge_rows(edges, h3_res, step_m):
    columns = {}
    for row in edges.to_dict("records"):
        coords = [(x, y) for x, y, *_ in row["geometry"].coords]
        values = dict(u=row["u"], v=row["v"], length_m=polyline_length_m(coords), highway=row["highway"],
                      cells=cells_along(coords, h3_res, step_m), coords=[c for p in coords for c in p], **edge_attributes(row))
        for name, value in values.items():
            columns.setdefault(name, []).append(value)
    return columns


# All of them, made by one process per CPU: this is plain Python, so a single process leaves the rest of the machine idle,
# and a state's network needs a large one for its memory. Joined as lists, so the column types do not depend on the chunks.
def all_edge_rows(edges, h3_res, step_m):
    if len(edges) <= CHUNK:
        parts = [edge_rows(edges, h3_res, step_m)]
    else:
        chunks = [edges.iloc[i:i + CHUNK] for i in range(0, len(edges), CHUNK)]
        with ProcessPoolExecutor(mp_context=get_context("fork")) as processes:
            parts = list(processes.map(edge_rows, chunks, repeat(h3_res), repeat(step_m)))
    return pd.DataFrame({name: list(chain.from_iterable(part[name] for part in parts)) for name in parts[0]})


# The graph of one map file: nodes, edges and what was left out. Its nodes are numbered from 0 and only the largest island
# is kept. With whole=True the file is one state of a larger network (tiles.join): nodes keep OSM's numbers, which are the
# same in the neighbours' files, and every island stays, numbered in the column island, since a neighbour may connect it.
def build_graph(nodes, edges, h3_res=10, step_m=40.0, restrictions=(), whole=False):
    edges = edges[edges.geometry.notna() & edges.u.isin(nodes.id) & edges.v.isin(nodes.id) & (edges.u != edges.v)]
    bicycle = edges["bicycle"] if "bicycle" in edges else [None] * len(edges)
    edges = edges[[not bus_only(highway, bike) for highway, bike in zip(edges.highway, bicycle)]].reset_index(drop=True)
    nodes, edges = cut_at_closed_gates(nodes, edges)
    codes, osm_ids = pd.factorize(np.concatenate([edges.u.to_numpy(), edges.v.to_numpy()]))
    u, v = np.split(codes, 2)
    island = islands(u, v, len(osm_ids))
    keep_node = np.ones(len(osm_ids), bool) if whole else island == np.bincount(island).argmax()
    keep_edge = keep_node[u]                                          # its other end is on the same island
    number = osm_ids if whole else np.cumsum(keep_node) - 1           # the node numbers of the graph
    known = nodes.drop_duplicates("id").set_index("id")
    node_xy = known.loc[osm_ids[keep_node], ["lon", "lat"]].to_numpy()
    out_nodes = pd.DataFrame({"node": number[keep_node], "lon": node_xy[:, 0], "lat": node_xy[:, 1]})

    tagged = known[known["tags"].notna()] if "tags" in known else known[:0].assign(tags=None)
    lights = tagged.index[[tags_of(t).get("highway") == "traffic_signals" for t in tagged["tags"]]]
    out_nodes["signal"] = np.isin(osm_ids[keep_node], lights)

    needed = [name for name in ("geometry", *EDGE_COLUMNS) if name in edges]
    kept = edges.loc[keep_edge, needed].assign(u=number[u[keep_edge]], v=number[v[keep_edge]])
    out_edges = all_edge_rows(kept, h3_res, step_m)
    out_edges["lit"] = out_edges["lit"].astype("Int8")
    for name in ("oneway", "walk"):
        out_edges[name] = out_edges[name].astype("int8")
    if whole:
        out_nodes["island"], out_edges["island"] = island, island[u]

    at_rule = keep_node & np.isin(osm_ids, [rule.via for rule in restrictions if rule.via is not None])
    info = dict(osm_edges=len(edges), dropped_by_component=int((~keep_edge).sum()), signals=int(out_nodes.signal.sum()),
                restrictions=restriction_table(restrictions, out_edges, dict(zip(osm_ids[at_rule].tolist(), number[at_rule].tolist()))))
    return out_nodes, out_edges, info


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
    print(f"mapped by length: {mapped}; one-way {out_edges.length_m[out_edges.oneway != 0].sum() / km:.0%}; "
          f"walk the bike {out_edges.length_m[out_edges.walk == 1].sum() / km:.1%}; turn restrictions {len(turns)}")
    print(f"wrote {out}/")


if __name__ == "__main__":
    main()
