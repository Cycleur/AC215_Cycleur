"""Route search on a toy graph: paths, detour ellipse, mismatch, route options and the intensity rule."""
import h3
import numpy as np
import pytest
from scipy.sparse import csr_matrix

from api import road_graph, route_search
from api.schemas import DIMENSION_NAMES
from api.road_graph import Graph, NoRouteError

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


def _random_graph(rng, size=6, split=3, parallel=8, loops=3):
    """A grid whose roads are cut into chains of up to `split` pieces, with parallel roads and loops."""
    u, v, xy = [], [], {}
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
                for k in range(1, pieces):                       # nodes with two roads
                    xy[nxt] = (i + di * k / pieces, j + dj * k / pieces)
                    u.append(a), v.append(nxt)
                    a, nxt = nxt, nxt + 1
                u.append(a), v.append(node(i + di, j + dj))
    for _ in range(parallel):
        k = int(rng.integers(len(u)))
        u.append(v[k]), v.append(u[k])
    for _ in range(loops):
        k = int(rng.integers(nxt))
        u.append(k), v.append(k)
    lon = np.array([xy[k][0] for k in range(nxt)]) * 0.001
    lat = 42 + np.array([xy[k][1] for k in range(nxt)]) * 0.001
    m = len(u)
    return Graph(lon, lat, np.array(u), np.array(v), rng.uniform(1, 10, m), [["c"]] * m, [[0, 0, 0, 0]] * m)


def test_merged_chains_give_the_routes_of_the_full_graph():
    rng = np.random.default_rng(7)
    for _ in range(20):
        g = _random_graph(rng)
        edges = np.flatnonzero(rng.random(g.m) < 0.9)
        for _ in range(10):
            s, t = (int(x) for x in rng.integers(g.n, size=2))
            cost = g.length * rng.uniform(1, 5, g.m)
            if rng.random() < 0.3:
                cost[rng.integers(g.m, size=5)] = 0.0           # clamped to 1e-6, as in the matrices
            network = road_graph.Network(g, edges, keep=(s, t))
            expected = road_graph.shortest_path(g, cost, s, t, edges)
            assert network.path(cost, s, t) == expected
            assert road_graph.Network(g, edges).path(cost, s, t) == expected        # s, t inside a chain: kept on demand
            if expected is not None:
                assert network.path(cost, s, t, road_graph.route_cost(cost, expected[1])) == expected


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


# ---------- A fan of five separate routes between S and D, 8, 10, 12, 14 and 16 long (+0 %, +25 % ... +100 %) ----------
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
