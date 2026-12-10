import heapq
import math


def dijkstra(graph, start):
    """Вернуть расстояния от start до всех вершин графа с неотрицательными весами."""
    vertices = dict.fromkeys(graph)
    for neighbors in graph.values():
        for neighbor, weight in neighbors:
            if type(weight) not in (int, float):
                raise TypeError("Вес ребра должен иметь тип int или float")
            if weight < 0 or (isinstance(weight, float) and not math.isfinite(weight)):
                raise ValueError("Вес ребра должен быть конечным и неотрицательным")
            vertices.setdefault(neighbor, None)

    if start not in vertices:
        raise KeyError("Начальная вершина отсутствует в графе")

    distances = {vertex: float("inf") for vertex in vertices}
    distances[start] = 0
    counter = 0
    queue = [(0, counter, start)]

    while queue:
        distance, _, vertex = heapq.heappop(queue)
        if distance != distances[vertex]:
            continue

        for neighbor, weight in graph.get(vertex, []):
            candidate = distance + weight
            if isinstance(candidate, float) and not math.isfinite(candidate):
                raise OverflowError("Сумма весов не представима конечным float")
            if candidate < distances[neighbor]:
                distances[neighbor] = candidate
                counter += 1
                heapq.heappush(queue, (candidate, counter, neighbor))

    return distances


import copy
import itertools
import unittest


class DijkstraTests(unittest.TestCase):
    def check_distances(self, graph, start, expected):
        original = copy.deepcopy(graph)
        self.assertEqual(dijkstra(graph, start), expected)
        self.assertEqual(graph, original)

    def test_single_vertex_and_none_source(self):
        self.check_distances({"A": []}, "A", {"A": 0})
        self.check_distances({None: []}, None, {None: 0})

    def test_shorter_route_and_outdated_queue_entries(self):
        graph = {
            "A": [("B", 10), ("C", 1)],
            "B": [("D", 1)],
            "C": [("B", 2), ("D", 8)],
            "D": [],
            "E": [],
        }
        self.check_distances(graph, "A", {"A": 0, "B": 3, "C": 1, "D": 4, "E": float("inf")})

    def test_unreachable_vertices_and_isolated_source(self):
        graph = {0: [], 1: [(2, 1)]}
        self.check_distances(graph, 0, {0: 0, 1: float("inf"), 2: float("inf")})

    def test_neighbor_only_vertex_and_direction(self):
        graph = {"A": [("B", 3)]}
        self.check_distances(graph, "A", {"A": 0, "B": 3})
        self.check_distances(graph, "B", {"A": float("inf"), "B": 0})

    def test_undirected_graph_with_explicit_reverse_edges(self):
        graph = {0: [(1, 4), (2, 1)], 1: [(0, 4), (2, 2)], 2: [(0, 1), (1, 2)]}
        self.check_distances(graph, 0, {0: 0, 1: 3, 2: 1})

    def test_zero_weight_cycle(self):
        graph = {0: [(1, 0), (2, 5)], 1: [(0, 0), (2, 0)], 2: [(1, 0)]}
        self.check_distances(graph, 0, {0: 0, 1: 0, 2: 0})

    def test_self_loops_and_parallel_edges(self):
        graph = {0: [(0, 0), (0, 5), (1, 10), (1, 1), (1, 7)], 1: [(1, 0)]}
        self.check_distances(graph, 0, {0: 0, 1: 1})

    def test_equal_distances_with_incomparable_vertex_labels(self):
        graph = {"start": [(None, 1), ("B", 1), ((2, 3), 1)]}
        self.check_distances(graph, "start", {"start": 0, None: 1, "B": 1, (2, 3): 1})

    def test_fractional_weights(self):
        graph = {0: [(1, 0.5), (2, 2.0)], 1: [(2, 0.25)]}
        self.check_distances(graph, 0, {0: 0, 1: 0.5, 2: 0.75})

    def test_arbitrarily_large_integer_weights(self):
        big = 10 ** 1000
        graph = {0: [(1, big)], 1: [(2, big)]}
        self.check_distances(graph, 0, {0: 0, 1: big, 2: 2 * big})

    def test_empty_graph_and_missing_source(self):
        for graph, source in (({}, 0), ({0: []}, 1)):
            with self.subTest(graph=graph, source=source):
                with self.assertRaises(KeyError):
                    dijkstra(graph, source)

    def test_invalid_weights_even_in_unreachable_component(self):
        for weight, error in (
            (-1, ValueError),
            (-0.5, ValueError),
            (float("nan"), ValueError),
            (float("inf"), ValueError),
            (-float("inf"), ValueError),
            (True, TypeError),
            ("3", TypeError),
            (None, TypeError),
        ):
            graph = {0: [], 1: [(2, weight)]}
            original = copy.deepcopy(graph)
            with self.subTest(weight=weight):
                with self.assertRaises(error):
                    dijkstra(graph, 0)
                self.assertEqual(graph, original)

    def test_float_sum_overflow_is_reported(self):
        graph = {0: [(1, 1e308)], 1: [(2, 1e308)]}
        with self.assertRaises(OverflowError):
            dijkstra(graph, 0)

    def test_long_chain_without_recursion(self):
        n = 10000
        graph = {vertex: [(vertex + 1, 1)] for vertex in range(n - 1)}
        self.check_distances(graph, 0, {vertex: vertex for vertex in range(n)})

    def test_all_small_weighted_graphs_against_floyd_warshall(self):
        # Каждое ребро отсутствует либо имеет вес 0 или 2.
        # Эталон — независимый алгоритм Флойда — Уоршелла, без очереди с приоритетом.
        for n in range(1, 4):
            edges = list(itertools.permutations(range(n), 2))
            for choices in itertools.product((None, 0, 2), repeat=len(edges)):
                graph = {vertex: [] for vertex in range(n)}
                matrix = [[float("inf")] * n for _ in range(n)]
                for vertex in range(n):
                    matrix[vertex][vertex] = 0
                for (left, right), weight in zip(edges, choices):
                    if weight is not None:
                        graph[left].append((right, weight))
                        matrix[left][right] = weight

                for middle in range(n):
                    for left in range(n):
                        for right in range(n):
                            matrix[left][right] = min(
                                matrix[left][right], matrix[left][middle] + matrix[middle][right]
                            )

                for start in range(n):
                    with self.subTest(n=n, choices=choices, start=start):
                        self.check_distances(graph, start, dict(enumerate(matrix[start])))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DijkstraTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)

    example = {
        "A": [("B", 10), ("C", 1)],
        "B": [("D", 1)],
        "C": [("B", 2), ("D", 8)],
        "D": [],
        "E": [],
    }
    print("Расстояния от A:", dijkstra(example, "A"))
