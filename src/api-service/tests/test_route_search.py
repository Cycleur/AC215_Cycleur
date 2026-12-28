"""Route search on a toy graph: paths, detour ellipse, mismatch, route options and the intensity rule."""
import h3
import numpy as np
import pytest
from scipy.sparse import csr_matrix

from api import road_graph, route_search
from api.schemas import DIMENSION_NAMES
from api.road_graph import Graph, NoRouteError
from tests.graphs import literal_route

# Toy graph: S=0 A=1 B=2 C=3 D=4. Shortest S->D is S-B-A-D (8).
# Detours: S-B-C-D is 10 (+25 %), S-A-D is 11 (+37.5 %).
#   edge: 0 S-A 6, 1 S-B 2, 2 B-A 1, 3 A-D 5, 4 B-C 5, 5 C-D 3
NODES = {0: (-71.10, 42.350), 1: (-71.09, 42.350), 2: (-71.10, 42.360), 3: (-71.08, 42.360), 4: (-71.08, 42.350)}
EDGES = [(0, 1, 6), (0, 2, 2), (2, 1, 1), (1, 4, 5), (2, 3, 5), (3, 4, 3)]
CANOPY = DIMENSION_NAMES.index("tree_canopy")


# One real H3 cell (resolution 10) under the middle of each edge
CELLS = [h3.latlng_to_cell((NODES[a][1] + NODES[b][1]) / 2, (NODES[a][0] + NODES[b][0]) / 2, 10) for a, b, _ in EDGES]


def toy_graph(lengths=None) -> Graph:
    """lengths: optional edge lengths replacing EDGES' (same order)."""
    u, v, length = (np.array([e[i] for e in EDGES]) for i in range(3))
    if lengths is not None:
        length = np.array(lengths)
    lon = np.array([NODES[i][0] for i in range(5)])
    lat = np.array([NODES[i][1] for i in range(5)])
    coords = [[*NODES[a], *NODES[b]] for a, b, _ in EDGES]
    return Graph(lon, lat, u, v, length.astype(float), [[cell] for cell in CELLS], coords)


# The scenic detour S-B-C-D is 13 long (+62.5 %): too far for the first ellipse (+50 %), reachable after widening to +75 %
FAR_LENGTHS = [6, 2, 1, 5, 7, 4]


def toy_scores(graph, prep) -> np.ndarray:
    """Raw scores for prep.cells: only the two edges of the S-B-C-D detour have tree canopy."""
    canopy = {CELLS[4]: 1.0, CELLS[5]: 1.0}
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    for row, i in enumerate(prep.cells):
        X[row, CANOPY] = canopy.get(graph.cell_list[i], 0.0)
    return X


def weights(canopy: float) -> np.ndarray:
    w = np.zeros(len(DIMENSION_NAMES))
    w[CANOPY] = canopy
    return w


@pytest.fixture
def setup():
    graph = toy_graph()
    prep = route_search.prepare(graph, NODES[0], NODES[4])
    return graph, prep, toy_scores(graph, prep)


def test_shortest_path_and_unreachable():
    g = toy_graph()
    assert road_graph.shortest_path(g, g.length, 0, 4) == ([0, 2, 1, 4], [1, 2, 3])
    assert road_graph.shortest_path(g, g.length, 0, 4, edge_ids=[0]) is None


def test_parallel_edges_keep_the_cheapest():
    g = Graph(np.array([0.0, 1.0]), np.array([0.0, 0.0]), np.array([0, 0]), np.array([1, 1]), np.array([5.0, 3.0]),
              [["a"], ["b"]], [[0, 0, 1, 0], [0, 0, 1, 0]])
    assert road_graph.shortest_path(g, g.length, 0, 1) == ([0, 1], [1])
    tie = np.array([2.0, 2.0])
    assert road_graph.shortest_path(g, tie, 0, 1) == road_graph.Network(g, [0, 1]).path(tie, 0, 1) == ([0, 1], [0])
    assert road_graph.Network(g, [1, 0]).path(tie, 0, 1) == ([0, 1], [1])       # a tie: the first edge in edge_ids order
    assert road_graph.Network(g, [0, 1]).path(g.length, 0, 1) == ([0, 1], [1])


def test_network_is_reused_with_other_costs():
    g = toy_graph()
    network = road_graph.Network(g, [1, 2, 3, 4, 5])                  # without S-A
    assert network.path(g.length, 0, 4) == ([0, 2, 1, 4], [1, 2, 3])
    cheap_detour = g.length.copy()
    cheap_detour[[4, 5]] = 1.0
    assert network.path(cheap_detour, 0, 4) == ([0, 2, 3, 4], [1, 4, 5])
    assert network.path(cheap_detour, 0, 4) == road_graph.shortest_path(g, cheap_detour, 0, 4, [1, 2, 3, 4, 5])
    assert network.path(g.length, 3, 3) == ([3], [])
    assert road_graph.Network(g, [4]).path(g.length, 0, 0) == ([0], [])     # a start no usable edge touches
    assert road_graph.Network(g, [4]).path(g.length, 0, 4) is None
    assert road_graph.Network(g, []).path(g.length, 2, 2) == ([2], [])
    assert road_graph.Network(g, []).path(g.length, 0, 4) is None


def _random_graph(rng, size=6, split=3, parallel=8, loops=3, one_way=0.0, rules=0):
    """A grid whose roads are cut into chains of up to `split` pieces, with parallel roads and loops. one_way: the share of
    roads that are one-way streets (half of them the other way round). rules: turn restrictions, a third of them over a
    street in between, a quarter of the "only" kind."""
    u, v, way, xy = [], [], [], {}
    node = lambda i, j: i * size + j
    for i in range(size):
        for j in range(size):
            xy[node(i, j)] = (i, j)
    nxt = size * size
    for i in range(size):
        for j in range(size):
            for di, dj in ((0, 1), (1, 0)):
                if i + di >= size or j + dj >= size or rng.random() < 0.15:
                    continue
                a, pieces = node(i, j), int(rng.integers(1, split + 1))
                way += [len(u)] * pieces
                for k in range(1, pieces):                       # nodes with two roads
                    xy[nxt] = (i + di * k / pieces, j + dj * k / pieces)
                    u.append(a), v.append(nxt)
                    a, nxt = nxt, nxt + 1
                u.append(a), v.append(node(i + di, j + dj))
    for _ in range(parallel):
        k = int(rng.integers(len(u)))
        u.append(v[k]), v.append(u[k]), way.append(len(u))
    for _ in range(loops):
        k = int(rng.integers(nxt))
        u.append(k), v.append(k), way.append(len(u))
    lon = np.array([xy[k][0] for k in range(nxt)]) * 0.001
    lat = 42 + np.array([xy[k][1] for k in range(nxt)]) * 0.001
    m = len(u)
    attributes = None
    if one_way:
        attributes = {"oneway": rng.choice([0, 1, -1], size=m, p=[1 - one_way, one_way / 2, one_way / 2]).astype(np.int8)}
    restrictions = []
    if rules:
        attributes = {**(attributes or {}), "way_id": np.array(way)}
        at = [sorted({w for a, b, w in zip(u, v, way) if x in (a, b)}) for x in range(size * size)]      # streets of each corner
        ends = lambda w: [x for x in range(size * size) if w in at[x]]
        while len(restrictions) < rules:
            x = int(rng.integers(size * size))
            if len(at[x]) < 2:
                continue
            come, leave = (int(w) for w in rng.choice(at[x], 2, replace=False))
            kind, over = "only" if rng.random() < 0.25 else "no", None
            if rng.random() < 0.33 and (across := [y for y in ends(leave) if y != x and len(at[y]) > 1]):
                x, over = across[0], [leave]
                leave = int(rng.choice([w for w in at[x] if w != over[0]]))
            restrictions.append((come, x, leave, kind, over))
    return Graph(lon, lat, np.array(u), np.array(v), rng.uniform(1, 10, m), [["c"]] * m, [[0, 0, 0, 0]] * m, attributes=attributes,
                 restrictions=tuple(restrictions))


@pytest.mark.parametrize("one_way, rules", [(0.0, 0), (0.1, 0), (0.3, 0), (0.6, 0), (0.0, 25), (0.3, 25)])
def test_the_cheapest_route_is_the_one_a_slow_literal_search_finds(one_way, rules):
    rng = np.random.default_rng(7)
    found = 0
    for _ in range(12):
        g = _random_graph(rng, size=5, one_way=one_way, rules=rules)
        edges = np.flatnonzero(rng.random(g.m) < 0.95)
        for _ in range(5):
            s, t = (int(x) for x in rng.choice(g.n, size=2, replace=False))
            cost = g.length * rng.uniform(1, 5, g.m)
            if rng.random() < 0.3:
                cost[rng.integers(g.m, size=5)] = 0.0           # clamped to 1e-6
            network = road_graph.Network(g, edges, keep=(s, t))
            expected, route = literal_route(g, cost, s, t, edges), network.path(cost, s, t)
            assert road_graph.Network(g, edges).path(cost, s, t) == route            # s, t inside a chain: kept on demand
            assert (route is None) == (expected is None)
            if route is not None:
                found += 1
                assert np.maximum(cost[route[1]], 1e-6).sum() == pytest.approx(expected)
                assert _joined_up(g, route, s, t) and _ridden_against(g, route) == 0 and road_graph.turns_allowed(g, *route)
                assert network.path(cost, s, t, road_graph.route_cost(cost, route[1])) == route
    assert found >= 10


def _joined_up(g, route, s, t) -> bool:
    """Whether a route's edges join its nodes one after the other, from s to t."""
    nodes, edges = route
    return (nodes[0], nodes[-1]) == (s, t) and all({int(g.u[k]), int(g.v[k])} == {p, q} for k, p, q in zip(edges, nodes, nodes[1:], strict=False))


def test_matrix_keeps_what_a_sort_by_pair_and_cost_keeps():
    rng = np.random.default_rng(5)
    for _ in range(30):
        n, m = 12, 60
        u, v = rng.integers(n, size=m), rng.integers(n, size=m)
        cost = rng.integers(1, 4, size=m).astype(float)                       # many ties
        ids = rng.permutation(1000)[:m]
        matrix, keys, kept = road_graph._matrix(n, u, v, cost, ids)
        a, b = np.minimum(u, v), np.maximum(u, v)                             # the version with np.lexsort
        key = a.astype(np.int64) * n + b
        order = np.lexsort((cost, key))
        keep = order[np.r_[True, key[order][1:] != key[order][:-1]]]
        assert keys.tolist() == key[keep].tolist() and kept.tolist() == ids[keep].tolist()
        assert (matrix != csr_matrix((np.maximum(cost[keep], 1e-6), (a[keep], b[keep])), shape=(n, n))).nnz == 0


def test_shortest_tree_gives_the_route_and_the_distances():
    rng = np.random.default_rng(11)
    for _ in range(10):
        g = _random_graph(rng)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        route, dist = road_graph.shortest_tree(g, s, t)
        assert route == road_graph.shortest_path(g, g.length, s, t)
        assert np.array_equal(dist, road_graph.distances(g, s))


def test_edge_cells_are_the_cells_under_the_edges():
    g = toy_graph()
    for edges in ([], [3], [5, 0, 2], range(6)):
        expected = np.unique(np.concatenate([g.flat[g.ptr[k]:g.ptr[k + 1]] for k in edges])) if len(edges) else []
        assert g.edge_cells(list(edges)).tolist() == list(expected)


def test_a_bound_gives_the_same_route():
    g = toy_graph()
    network = road_graph.Network(g, range(6))
    cheap_detour = g.length.copy()
    cheap_detour[[4, 5]] = 1.0
    for cost in (g.length, cheap_detour):
        best = network.path(cost, 0, 4)
        assert network.path(cost, 0, 4, road_graph.route_cost(cost, best[1])) == best
        assert network.path(cost, 0, 4, road_graph.route_cost(cost, [0, 3])) == best          # another route's cost
        assert network.path(cost, 0, 4, 0.5) == best                                          # too low: found without it
    assert road_graph.Network(g, [4]).path(g.length, 0, 4, 100.0) is None


def test_ellipse_follows_the_detour_limit():
    g = toy_graph()
    ds, dt = road_graph.distances(g, 0), road_graph.distances(g, 4)
    assert road_graph.ellipse_mask(g, ds, dt, 8.0, 0.1).tolist() == [False, True, True, True, False, False]   # limit 8.8
    assert road_graph.ellipse_mask(g, ds, dt, 8.0, 0.25).tolist() == [False, True, True, True, True, True]    # limit 10
    assert road_graph.ellipse_mask(g, ds, dt, 8.0, 0.5).all()                                                 # limit 12


def test_prepare_returns_base_route_and_cells_under_the_ellipse(setup):
    graph, prep, _ = setup
    assert prep.base_nodes == [0, 2, 1, 4] and prep.base_length == 8.0
    assert sorted(prep.cell_ids(graph)) == sorted(CELLS)


def test_prepare_rejects_points_outside_the_graph():
    with pytest.raises(NoRouteError) as far:
        route_search.prepare(toy_graph(), (-70.0, 42.35), NODES[4])
    assert far.value.code == "too_far_from_road" and far.value.info["which"] == "start" and far.value.info["distance_m"] > 80_000


def test_prepare_says_when_the_two_points_are_not_connected():
    g = toy_graph()
    island = Graph(np.r_[g.lon, -71.08, -71.079], np.r_[g.lat, 42.365, 42.365], np.r_[g.u, 5], np.r_[g.v, 6],
                   np.r_[g.length, 80.0], [[c] for c in CELLS] + [[CELLS[0]]], [[*NODES[a], *NODES[b]] for a, b, _ in EDGES] + [[-71.08, 42.365, -71.079, 42.365]])
    with pytest.raises(NoRouteError) as cut:
        route_search.prepare(island, NODES[0], (-71.079, 42.365))
    assert cut.value.code == "not_connected" and str(cut.value) == "No road connects the start and the destination."


def test_split_preference_separates_direction_from_intensity():
    direction, intensity = route_search.split_preference(np.array([0.3, -0.6, 0.0]))
    assert intensity == pytest.approx(0.6) and direction.tolist() == pytest.approx([0.5, -1.0, 0.0])
    assert route_search.split_preference(np.zeros(3))[1] == 0


def test_cell_mismatch_is_zero_for_the_best_cells_and_one_for_the_worst(setup):
    _, _, X = setup
    mismatch = route_search.cell_mismatch(X, weights(1.0), [])
    assert mismatch == pytest.approx(1 - X[:, CANOPY])                  # canopy 0 -> worst, canopy 1 -> best


def test_cell_mismatch_ignores_unscored_cells_and_applies_must_have(setup):
    _, _, X = setup
    X[0] = np.nan
    X[3, CANOPY] = 0.05                     # below the must-have threshold
    mismatch = route_search.cell_mismatch(X, weights(-1.0), [CANOPY])
    assert np.isnan(mismatch[0]) and mismatch[3] == 1.0


def test_edge_mismatch_treats_unscored_cells_as_neutral(setup):
    graph, prep, _ = setup
    cell_mis = np.full(len(graph.cell_list), np.nan)
    cell_mis[graph.cell_list.index(CELLS[0])], cell_mis[graph.cell_list.index(CELLS[1])] = 0.0, 1.0
    assert route_search.edge_mismatch(graph, cell_mis).tolist() == [0.0, 1.0, 0.5, 0.5, 0.5, 0.5]


def test_offers_the_scenic_detour_inside_its_budget(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(1.0))
    assert result.shortest.nodes == [0, 2, 1, 4]
    assert list(result.options) == ["balanced"]                        # +25 % is the first budget that fits it
    detour = result.options["balanced"]
    assert detour.nodes == [0, 2, 3, 4] and detour.length_m == 10.0
    assert detour.match > result.shortest.match
    assert result.recommended == "balanced"                            # the only option offered


def test_without_alternatives_only_routes_that_fit_better_are_offered(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(1.0))
    assert result.improved and all(c.match > result.shortest.match for c in result.options.values())
    assert all(c.length_m <= (1 + prep.max_detour) * prep.base_length + 1e-6 for c in result.options.values())


def test_intensity_does_not_change_the_routes_only_the_recommendation(setup):
    graph, prep, X = setup
    mild, strong = (route_search.search(graph, prep, X, weights(w)) for w in (0.3, 1.0))
    assert {k: c.edges for k, c in mild.options.items()} == {k: c.edges for k, c in strong.options.items()}
    assert np.allclose(mild.mismatch, strong.mismatch)
    assert (mild.intensity, strong.intensity) == (0.3, 1.0)


def test_recommendation_follows_intensity_and_falls_back_to_the_closest_option():
    all_three = ["efficient", "balanced", "preferred"]
    assert [route_search.recommend(i, all_three) for i in (0.2, 0.6, 1.0)] == ["efficient", "balanced", "preferred"]
    assert route_search.recommend(1.0, ["efficient", "balanced"]) == "balanced"
    assert route_search.recommend(0.2, ["preferred"]) == "preferred"
    assert route_search.recommend(0.5, []) == "shortest"


def test_no_preference_returns_only_the_shortest_route(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(0.0))
    assert result.options == {} and result.recommended == "shortest" and result.intensity == 0


def test_unscored_detour_is_not_preferred_over_a_scored_route(setup):
    graph, prep, X = setup
    X[prep.cells.tolist().index(graph.cell_list.index(CELLS[4]))] = np.nan
    X[prep.cells.tolist().index(graph.cell_list.index(CELLS[5]))] = np.nan
    assert route_search.search(graph, prep, X, weights(1.0)).options == {}


def test_profile_is_the_length_weighted_mean_of_predicted_scores(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(1.0))
    detour, base = result.options["balanced"], result.shortest
    assert route_search.profile(graph, prep.cells, X, detour.edges, [CANOPY])[CANOPY] == pytest.approx(8 / 10)   # 8 of 10 m have canopy
    assert route_search.profile(graph, prep.cells, X, base.edges, [CANOPY])[CANOPY] == 0.0


def test_route_coordinates_are_continuous_and_end_at_the_snapped_nodes(setup):
    graph, prep, X = setup
    detour = route_search.search(graph, prep, X, weights(1.0)).options["balanced"]
    assert graph.route_coords(detour.nodes, detour.edges) == [list(NODES[i]) for i in (0, 2, 3, 4)]


def test_cells_are_ordered_nearest_to_the_shortest_route_first(setup):
    graph, prep, _ = setup
    on_route = {CELLS[k] for k in (1, 2, 3)}                            # the shortest route S-B-A-D
    assert {graph.cell_list[i] for i in prep.cells[:3]} == on_route      # cells under the route come first
    assert {graph.cell_list[i] for i in prep.cells[3:]} == {CELLS[0], CELLS[4], CELLS[5]}


def test_reference_makes_a_cells_mismatch_independent_of_the_other_cells(setup):
    _, _, X = setup
    reference = X.copy()
    whole = route_search.cell_mismatch(X, weights(1.0), [], reference)
    canopy = np.flatnonzero(X[:, CANOPY] == 1.0)                                 # the two cells with tree canopy
    part = route_search.cell_mismatch(X[canopy], weights(1.0), [], reference)
    assert len(canopy) == 2 and part == pytest.approx(whole[canopy]) and part == pytest.approx([0, 0])
    assert np.isnan(route_search.cell_mismatch(X[:1], weights(1.0), [])).all()     # one cell alone has nothing to compare with


def test_reference_is_used_for_the_search_too(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(1.0), reference=X)
    assert list(result.options) == ["balanced"] and result.options["balanced"].nodes == [0, 2, 3, 4]


def test_candidates_list_every_distinct_route_with_its_sensitivity(setup):
    graph, prep, X = setup
    result = route_search.search(graph, prep, X, weights(1.0))
    assert [c.nodes for c in result.candidates] == [[0, 2, 1, 4], [0, 2, 3, 4]]
    assert result.candidates[0].sensitivity == 0 and 0.25 < result.candidates[1].sensitivity <= 0.5      # the first s that makes the detour win


# A fan of five separate routes between S and D, 8, 10, 12, 14 and 16 long (+0 %, +25 % ... +100 %)
# Route k goes S - M_k - D. Tree canopy grows with k, with diminishing returns, so every longer route fits "shade" better.
FAN_LENGTHS = [8, 10, 12, 14, 16]
FAN_CANOPY = [0.0, 0.6, 0.8, 0.9, 1.0]
FAN_S, FAN_D = (-71.10, 42.35), (-71.08, 42.35)
FAN_MID = [(-71.09, 42.35 + 0.004 * k) for k in range(5)]
FAN_CELLS = [h3.latlng_to_cell((a[1] + b[1]) / 2, (a[0] + b[0]) / 2, 10)           # edge 2k = S-M_k, edge 2k+1 = M_k-D
             for k in range(5) for a, b in ((FAN_S, FAN_MID[k]), (FAN_MID[k], FAN_D))]


def fan_graph(canopy_cells=None) -> Graph:
    lon = np.array([FAN_S[0], FAN_D[0]] + [m[0] for m in FAN_MID])
    lat = np.array([FAN_S[1], FAN_D[1]] + [m[1] for m in FAN_MID])
    u = np.array([x for k in range(5) for x in (0, 2 + k)])
    v = np.array([x for k in range(5) for x in (2 + k, 1)])
    length = np.array([FAN_LENGTHS[k] / 2 for k in range(5) for _ in range(2)], dtype=float)
    coords = [[lon[a], lat[a], lon[b], lat[b]] for a, b in zip(u, v)]
    return Graph(lon, lat, u, v, length, [[c] for c in FAN_CELLS], coords)


def fan_canopy(cell) -> float:
    return FAN_CANOPY[FAN_CELLS.index(cell) // 2]


def fan_scores(graph, prep) -> np.ndarray:
    X = np.full((len(prep.cells), len(DIMENSION_NAMES)), 0.5)
    for row, i in enumerate(prep.cells):
        X[row, CANOPY] = fan_canopy(graph.cell_list[i])
    return X


def fan(max_detour):
    graph = fan_graph()
    prep = route_search.prepare(graph, FAN_S, FAN_D, max_detour)
    return graph, prep, fan_scores(graph, prep)


def pairwise_overlaps(graph, result):
    routes = [result.shortest, *result.options.values()]
    return [route_search._overlap(graph, a, b) for i, a in enumerate(routes) for b in routes[i + 1:]]


def test_three_options_are_clearly_different_routes_spread_over_the_allowed_detour():
    graph, prep, X = fan(1.0)
    result = route_search.search(graph, prep, X, weights(1.0))
    assert sorted(result.options) == ["balanced", "efficient", "preferred"] and result.improved
    lengths = [result.options[k].length_m for k in ("efficient", "balanced", "preferred")]
    assert lengths == sorted(lengths) and len(set(lengths)) == 3
    assert min(b - a for a, b in zip(lengths, lengths[1:])) >= route_search.MIN_LENGTH_STEP * prep.base_length   # lengths clearly apart
    assert result.options["preferred"].match == max(c.match for c in result.options.values())        # the best match is 'preferred'
    assert all(o < route_search.MAX_OVERLAP for o in pairwise_overlaps(graph, result))              # no two routes are alike
    assert all(c.length_m <= 2 * prep.base_length + 1e-6 for c in result.options.values())


def test_a_narrow_detour_limit_offers_only_the_routes_that_exist_inside_it():
    graph, prep, X = fan(0.5)                                  # only the 10 and 12 long routes fit besides the shortest
    result = route_search.search(graph, prep, X, weights(1.0), add_alternatives=True)
    assert sorted(result.options) == ["efficient", "preferred"]
    assert [c.length_m for c in result.options.values()] == [10.0, 12.0]


def test_alternatives_are_offered_even_when_nothing_fits_the_preference_better():
    graph, prep, X = fan(1.0)
    X[:, CANOPY] = 0.5                                         # no place is better than another
    plain = route_search.search(graph, prep, X, weights(1.0))
    assert plain.options == {} and not plain.improved
    result = route_search.search(graph, prep, X, weights(1.0), add_alternatives=True)
    assert len(result.options) == 3 and not result.improved
    assert all(o < route_search.MAX_OVERLAP for o in pairwise_overlaps(graph, result))
    assert result.recommended == "shortest"                     # none of them is worth riding further for


def test_a_route_is_worth_its_length_only_if_each_step_up_buys_enough_match():
    C = route_search.Candidate
    shortest = C([0, 1], [0], 1000.0, 0.40)
    tiny = C([0, 2, 1], [1, 2], 1010.0, 0.404)            # +1 %: +0.004 is less than MIN_GAIN
    step = C([0, 3, 1], [3, 4], 1100.0, 0.42)             # +10 %: +0.02 (needs +0.01)
    flat = C([0, 4, 1], [5, 6], 1500.0, 0.43)             # +40 % more than `step`: +0.01 (needs +0.04)
    climb = C([0, 5, 1], [7, 8], 1600.0, 0.50)            # +50 % more than `step`: +0.08 (needs +0.05)
    kept = route_search._worth_it(shortest, [climb, flat, tiny, step], 1000.0)
    assert [c.length_m for c in kept] == [1100.0, 1600.0]
    assert route_search._worth_it(shortest, [tiny, flat], 1000.0) == []            # `flat` alone: +50 % for +0.03


def test_an_added_route_keeps_longer_options_fitting_better():
    C = route_search.Candidate
    base_match, option = 0.40, C([0, 1], [0], 1200.0, 0.60)
    assert route_search._in_order(C([0, 2], [1], 1400.0, 0.70), [option], base_match)       # longer and better
    assert route_search._in_order(C([0, 2], [1], 1100.0, 0.50), [option], base_match)       # shorter and worse
    assert not route_search._in_order(C([0, 2], [1], 1400.0, 0.50), [option], base_match)   # longer but worse
    assert not route_search._in_order(C([0, 2], [1], 1100.0, 0.70), [option], base_match)   # shorter and better
    assert route_search._in_order(C([0, 2], [1], 1500.0, 0.40), [option], base_match)       # no better than the shortest: other streets


def fan_with(canopy):
    """The fan at +100 % with this tree canopy on its five routes (8, 10, 12, 14 and 16 long)."""
    graph, prep, X = fan(1.0)
    for row, i in enumerate(prep.cells):
        X[row, CANOPY] = canopy[FAN_CELLS.index(graph.cell_list[i]) // 2]
    return graph, prep, X


def test_a_strong_wish_gets_the_longest_route_still_worth_its_length():
    # The 14 and 16 long routes fit barely better than the 12 long one: offered, but not worth riding further for
    graph, prep, X = fan_with([0.0, 0.6, 0.8, 0.81, 0.82])
    result = route_search.search(graph, prep, X, weights(1.0), add_alternatives=True)
    assert result.options["preferred"].length_m == 16.0
    assert result.recommended != "preferred" and result.options[result.recommended].length_m == 12.0
    # The same routes and the same strong wish: when every step up is worth it, the best route is recommended
    graph, prep, X = fan_with([0.0, 0.6, 0.8, 0.9, 1.0])
    assert route_search.search(graph, prep, X, weights(1.0), add_alternatives=True).recommended == "preferred"


def fan_route(*paths, match):
    """A candidate that uses whole fan routes (edges 2k and 2k+1 of every path k)."""
    graph = fan_graph()
    edges = [e for k in paths for e in (2 * k, 2 * k + 1)]
    return route_search.Candidate([], edges, float(graph.length[edges].sum()), match)


def test_options_form_a_staircase_each_longer_route_fits_better_and_none_is_a_copy():
    g = fan_graph()
    shortest = fan_route(0, match=.1)
    copy_of_shortest = fan_route(0, 1, match=.9)          # contains the whole shortest route
    p1, p2, p3, p4 = fan_route(1, match=.5), fan_route(2, match=.6), fan_route(3, match=.55), fan_route(4, match=.9)
    chosen = route_search._select(g, shortest, [copy_of_shortest, p1, p2, p3, p4], 8.0, 1.0)
    # p3 is longer than p2 but fits worse: beaten on both counts, so it is never offered
    assert sorted(c.length_m for c in chosen) == [10.0, 12.0, 16.0]
    ordered = sorted(chosen, key=lambda c: c.length_m)
    assert [c.match for c in ordered] == sorted(c.match for c in ordered)
    assert all(route_search._overlap(g, c, shortest) < route_search.MAX_OVERLAP for c in chosen)


def test_select_gives_fewer_options_when_there_are_not_enough_different_better_routes():
    g = fan_graph()
    shortest = fan_route(0, match=.1)
    only_one = route_search._select(g, shortest, [fan_route(1, match=.5), fan_route(1, 2, match=.6)], 8.0, 0.5)
    assert [c.length_m for c in only_one] == [10.0]       # the second route contains the first one
    assert route_search._select(g, shortest, [], 8.0, 0.5) == []


def test_best_then_short_keeps_the_short_option_a_middle_one_would_shut_out():
    # A ride through points: a route with one leg through a stretch often runs along a shorter option. Largest budget first,
    # the middle budget takes such a route and the short option is shut out; best, then short, then middle keeps three.
    g = fan_graph()
    shortest = fan_route(0, match=.1)
    best, short, middle, other_middle = fan_route(4, match=.9), fan_route(1, match=.5), fan_route(1, 2, match=.6), fan_route(2, match=.55)
    short.length_m, middle.length_m = 9.5, 12.0           # within 20 % and 50 % of the detour (the overlap looks at the roads only)
    improving = [best, short, middle, other_middle]
    assert [c.length_m for c in route_search._select(g, shortest, improving, 8.0, 1.0)] == [16.0, 12.0]
    chosen = route_search._select(g, shortest, improving, 8.0, 1.0, best_then_short=True)
    assert [c.length_m for c in chosen] == [16.0, 9.5, 12.0] and chosen[2] is other_middle


def test_overlap_measures_how_far_the_shorter_route_runs_along_the_other():
    g = fan_graph()
    p0, p4 = fan_route(0, match=0), fan_route(4, match=0)
    assert route_search._overlap(g, p0, p0) == 1.0
    assert route_search._overlap(g, fan_route(0, 1, match=0), p0) == 1.0                  # one route contains the other
    assert route_search._overlap(g, p0, p4) < 0.3                                         # separate routes meet only at S and D
    assert route_search._overlap(g, p0, p4) == route_search._overlap(g, p4, p0)


def test_route_points_are_those_of_linspace():
    rng = np.random.default_rng(3)
    xy = rng.uniform(-200, 200, (60, 2)).round(rng.integers(0, 3))
    xy[10:13, 0] = xy[9, 0]                                     # pieces with dx = 0, dy = 0 and no length at all
    xy[20:22, 1] = xy[19, 1]
    xy[30] = xy[29]
    first = np.array([i for i in range(59) if i % 7 != 6])
    for spacing in (20, 25):
        expected = np.vstack([np.linspace(xy[i], xy[i + 1], max(2, int(np.hypot(*(xy[i + 1] - xy[i])) // spacing) + 1))
                              for i in first])
        assert np.array_equal(route_search._densify(xy, first, spacing), expected)        # the same numbers, bit for bit
    g = fan_graph()
    route = fan_route(0, 1, match=0)
    expected = np.vstack([np.linspace(a, b, max(2, int(np.hypot(*(b - a)) // 25) + 1))
                          for k in route.edges
                          for xy_k in [np.array(g.coords[k], dtype=float).reshape(-1, 2) * [g.kx, g.ky]]
                          for a, b in zip(xy_k[:-1], xy_k[1:])])
    assert np.array_equal(route_search._points(g, route), expected)


def test_overlap_is_kept_per_pair_of_routes():
    g = fan_graph()
    a, b = fan_route(0, match=0), fan_route(4, match=0)
    first = route_search._overlap(g, a, b)
    assert route_search._overlap(g, b, a) == first and a.overlaps[id(b)] == (b, first)
    c = fan_route(0, 1, match=0)
    c_overlap = route_search._overlap(g, a, c)
    assert c_overlap == 1.0 and route_search._overlap(g, a, b) == first


def test_streets_one_block_apart_count_as_the_same_route():
    # Path 1 is redrawn to run 40 m from path 0: no shared road, yet on the map it is nearly the same route
    g = fan_graph()
    near = fan_graph()
    mid = [FAN_MID[0][0], FAN_MID[0][1] + 0.0004]
    near.coords[2] = [FAN_S[0], FAN_S[1], *mid]
    near.coords[3] = [*mid, FAN_D[0], FAN_D[1]]
    a, b = fan_route(0, match=0), fan_route(1, match=0)
    assert route_search._overlap(near, a, b) > 0.8
    a, b = fan_route(0, match=0), fan_route(1, match=0)                                    # fresh routes: the points are cached per route
    assert route_search._overlap(g, a, b) < route_search.MAX_OVERLAP                       # the real fan: clearly apart


def test_the_extra_length_is_half_the_shortest_route_but_at_most_two_kilometres():
    assert route_search.detour_limit(1000) == 0.5 and route_search.detour_limit(4000) == 0.5
    assert route_search.detour_limit(5000) == 0.4 and route_search.detour_limit(8000) == 0.25
    assert route_search.detour_limit(0) == 0.5
    assert route_search.detour_limit(4000, 1.0, 3000) == 0.75 and route_search.detour_limit(4000, 0.25, 3000) == 0.25


def test_the_sweep_finds_the_route_of_every_sensitivity():
    from types import SimpleNamespace
    rng = np.random.default_rng(13)
    runs = []
    for _ in range(30):
        g = _random_graph(rng, size=8)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        edges = np.arange(g.m)
        mis = rng.random(g.m) * (rng.random(g.m) < 0.6)
        network = road_graph.Network(g, edges, keep=(s, t))
        runs.append(0)
        counted = network.path

        def path(*args):
            runs[-1] += 1
            return counted(*args)

        network.path = path
        swept = route_search._sweep(g, network, SimpleNamespace(s=s, t=t), mis, [])
        expected = [road_graph.shortest_path(g, g.length * (1 + x * mis), s, t, edges) for x in route_search.SENSITIVITIES]
        assert swept == expected
    assert sum(runs) < 25 * len(runs)                                    # fewer Dijkstras than sensitivities


# One-way streets

def _ridden_against(g, route) -> int:
    """Roads of a route (nodes, edges) ridden against their one-way direction."""
    direction = road_graph.one_way(g)
    if direction is None:
        return 0
    nodes, edges = route
    return sum(1 for node, k in zip(nodes, edges) if direction[k] == (-1 if g.u[k] == node else 1))


def _one_way_toy(direction):
    """The toy graph with a one-way direction per edge (0, 1 = as drawn, -1 = the other way)."""
    g = toy_graph()
    return Graph(g.lon, g.lat, g.u, g.v, g.length, [[cell] for cell in CELLS], [[*NODES[a], *NODES[b]] for a, b, _ in EDGES],
                 attributes={"oneway": np.array(direction, dtype=np.int8)})


def test_a_one_way_street_is_not_ridden_against():
    # S-B (edge 1) only from B to S: the way S -> D must leave S by S-A, 11 instead of 8
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    assert road_graph.shortest_path(g, g.length, 0, 4) == ([0, 1, 4], [0, 3])
    assert road_graph.shortest_path(g, g.length, 2, 0) == ([2, 0], [1])                  # the allowed way is still open
    # nothing may leave D: D cannot reach anything, S reaches D
    sealed = _one_way_toy([0, 0, 0, 1, 0, 1])                                           # A->D, C->D
    assert road_graph.shortest_path(sealed, sealed.length, 4, 0) is None
    assert road_graph.shortest_path(sealed, sealed.length, 0, 4) is not None


def test_one_way_streets_can_be_switched_off(monkeypatch):
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    monkeypatch.setattr(road_graph, "OBEY_ONE_WAY", False)
    assert road_graph.shortest_path(g, g.length, 0, 4) == ([0, 2, 1, 4], [1, 2, 3])


def test_distances_follow_the_direction_of_travel():
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    from_s, to_s = road_graph.distances(g, 0), road_graph.distances(g, 0, reverse=True)
    assert from_s[2] == 7 and to_s[2] == 2                    # B -> S is allowed, S -> B goes round by A


def test_the_ellipse_keeps_the_roads_of_allowed_routes_only():
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    dist_s, dist_t = road_graph.distances(g, 0), road_graph.distances(g, 4, reverse=True)
    base = road_graph.shortest_path(g, g.length, 0, 4)
    mask = road_graph.ellipse_mask(g, dist_s, dist_t, float(g.length[base[1]].sum()), 0.5)
    # base S-A-D = 11, limit 16.5. S-A-B-C-D = 15 is allowed; S-B (only B -> S) is on no route from S to D that short
    assert mask.tolist() == [True, False, True, True, True, True]


def test_one_way_matrix_keeps_the_cheapest_edge_of_each_direction():
    rng = np.random.default_rng(23)
    for _ in range(30):
        n, m = 10, 50
        u, v = rng.integers(n, size=m), rng.integers(n, size=m)
        direction = rng.choice([0, 1, -1], size=m).astype(np.int8)
        cost = rng.integers(1, 4, size=m).astype(float)                       # many ties
        ids = rng.permutation(1000)[:m]
        matrix, keys, kept = road_graph._matrix(n, u, v, cost, ids, direction)
        best = {}
        for k in range(m):                                                    # the first cheapest edge of each arc
            arcs = ([(u[k], v[k])] if direction[k] >= 0 else []) + ([(v[k], u[k])] if direction[k] <= 0 else [])
            for arc in arcs:
                if arc not in best or cost[k] < cost[best[arc]]:
                    best[arc] = k
        rows = np.repeat(np.arange(n), np.diff(matrix.indptr))
        assert keys is None and (rows != matrix.indices).all()                # loops are never on a route
        got = {(int(r), int(c)): int(i) for r, c, i in zip(rows, matrix.indices, kept)}
        assert got == {a: int(ids[k]) for a, k in best.items() if a[0] != a[1]}
        assert (matrix.data == np.maximum(np.array([cost[list(ids).index(i)] for i in kept]), 1e-6)).all()


def test_the_sweep_and_the_search_with_one_way_streets():
    from types import SimpleNamespace
    rng = np.random.default_rng(29)
    for _ in range(20):
        g = _random_graph(rng, size=8, one_way=0.3)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        edges = np.arange(g.m)
        mis = rng.random(g.m) * (rng.random(g.m) < 0.6)
        network = road_graph.Network(g, edges, keep=(s, t))
        swept = route_search._sweep(g, network, SimpleNamespace(s=s, t=t), mis, [])
        assert swept == [road_graph.shortest_path(g, g.length * (1 + x * mis), s, t, edges) for x in route_search.SENSITIVITIES]


# Walking the bike against a one-way street at the start and the end

def test_a_start_in_a_one_way_street_may_walk_against_it():
    # S-B (2 m) only from B to S. Strict: S -> D leaves by S-A, 11. With a walk of 2.5 m from S, S-B may be used: 8.
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    ride = road_graph.walking(g, 0, 4, radius=2.5)
    assert ride is not g and road_graph.one_way(g).tolist() == [0, -1, 0, 0, 0, 0]     # the shared graph is untouched
    assert road_graph.shortest_path(ride, ride.length, 0, 4) == ([0, 2, 1, 4], [1, 2, 3])
    assert road_graph.shortest_tree(ride, 0, 4)[0] == ([0, 2, 1, 4], [1, 2, 3])
    assert road_graph.distances(ride, 4, reverse=True)[0] == 8                          # reaching D from S
    assert road_graph.shortest_path(g, g.length, 0, 4) == ([0, 1, 4], [0, 3])           # the others still go by S-A
    assert road_graph.walking(g, 0, 4, radius=1.0) is g                                  # no one-way street that near
    assert road_graph.walking(g, 0, 4, radius=0) is g
    road_graph.release(ride)
    assert road_graph.shortest_path(ride, ride.length, 0, 4) == ([0, 2, 1, 4], [1, 2, 3])   # built again when needed


def test_walking_keeps_every_other_one_way_street_and_matches_a_graph_with_those_streets_open():
    rng = np.random.default_rng(31)
    for _ in range(15):
        g = _random_graph(rng, one_way=0.3)
        s, t = (int(x) for x in rng.integers(g.n, size=2))
        ride = road_graph.walking(g, s, t, radius=3.0)
        direction = road_graph.one_way(ride)
        opened = Graph(g.lon, g.lat, g.u, g.v, g.length, [["c"]] * g.m, [[0, 0, 0, 0]] * g.m,
                       attributes={"oneway": np.zeros(g.m, np.int8) if direction is None else direction})
        for a, b in ((s, t), (t, s)):
            route, dist = road_graph.shortest_tree(ride, a, b)
            expected, expected_dist = road_graph.shortest_tree(opened, a, b)
            assert np.array_equal(dist, expected_dist)
            assert (route is None) == (expected is None)
            assert np.array_equal(road_graph.distances(ride, b, reverse=True), road_graph.distances(opened, b, reverse=True))
            if route is not None:
                assert np.isclose(g.length[route[1]].sum(), g.length[expected[1]].sum())
                assert _ridden_against(ride, route) == 0
        assert (road_graph.one_way(g) != 0).sum() >= (0 if direction is None else (direction != 0).sum())


def test_prepare_runs_the_ride_on_its_own_view_of_the_graph():
    g = _one_way_toy([0, -1, 0, 0, 0, 0])
    old = road_graph.WALK_M
    try:
        road_graph.WALK_M = 2.5
        prep = route_search.prepare(g, NODES[0], NODES[4])
        assert prep.graph is not g and prep.base_nodes == [0, 2, 1, 4] and prep.base_length == 8
        assert road_graph.one_way(g).tolist() == [0, -1, 0, 0, 0, 0]
        assert road_graph.one_way(prep.graph) is None             # its only one-way street is the one that may be walked
        road_graph.WALK_M = 0.0
        strict = route_search.prepare(g, NODES[0], NODES[4])
        assert strict.graph is g and strict.base_nodes == [0, 1, 4] and strict.base_length == 11
    finally:
        road_graph.WALK_M = old
