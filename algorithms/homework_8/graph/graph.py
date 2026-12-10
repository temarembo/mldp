def connected_components(graph):
    """Вернуть компоненты неориентированного графа, не меняя вход."""
    adjacency = {}
    for vertex, neighbors in graph.items():
        adjacency.setdefault(vertex, [])
        for neighbor in neighbors:
            adjacency[vertex].append(neighbor)
            adjacency.setdefault(neighbor, []).append(vertex)

    visited = set()
    components = []

    for start in adjacency:
        if start in visited:
            continue

        visited.add(start)
        stack = [start]
        component = []

        while stack:
            vertex = stack.pop()
            component.append(vertex)
            for neighbor in adjacency[vertex]:
                if neighbor not in visited:
                    visited.add(neighbor)
                    stack.append(neighbor)

        components.append(component)

    return components


# Тесты используют стандартную библиотеку; сам обход написан вручную.
import copy
import itertools
import unittest


class GraphTests(unittest.TestCase):
    def check_components(self, graph, expected):
        original = copy.deepcopy(graph)
        components = connected_components(graph)
        self.assertEqual(graph, original)
        flattened = [vertex for component in components for vertex in component]
        self.assertEqual(len(flattened), len(set(flattened)))
        self.assertTrue(all(components))
        self.assertEqual(
            {frozenset(component) for component in components},
            {frozenset(component) for component in expected},
        )

    def test_empty_graph(self):
        self.check_components({}, [])

    def test_isolated_vertices(self):
        self.check_components({0: [], 1: [], 2: []}, [[0], [1], [2]])

    def test_multiple_components_with_cycle(self):
        self.check_components(
            {0: [1, 2], 1: [0, 2], 2: [0, 1], 3: [4], 4: [3], 5: []},
            [[0, 1, 2], [3, 4], [5]],
        )

    def test_neighbor_only_and_one_sided_edges(self):
        self.check_components({"A": [], "B": ["A", "C"]}, [["A", "B", "C"]])

    def test_self_loops_and_parallel_edges(self):
        self.check_components({0: [0, 0, 1, 1], 1: [0, 0], 2: [2]}, [[0, 1], [2]])

    def test_mixed_hashable_labels(self):
        self.check_components({None: [0], 0: ["A"], (1, 2): []}, [[None, 0, "A"], [(1, 2)]])

    def test_long_chain_without_recursion(self):
        n = 10000
        graph = {vertex: [vertex + 1] for vertex in range(n - 1)}
        self.check_components(graph, [range(n)])

    def test_all_simple_graphs_up_to_five_vertices(self):
        # Независимый эталон: объединение множеств через представителей (DSU).
        for n in range(6):
            edges = list(itertools.combinations(range(n), 2))
            for mask in range(1 << len(edges)):
                graph = {vertex: [] for vertex in range(n)}
                parent = list(range(n))

                def find(vertex):
                    while parent[vertex] != vertex:
                        vertex = parent[vertex]
                    return vertex

                for bit, (left, right) in enumerate(edges):
                    if mask & (1 << bit):
                        graph[left].append(right)
                        parent[find(left)] = find(right)

                groups = {}
                for vertex in range(n):
                    groups.setdefault(find(vertex), []).append(vertex)

                with self.subTest(n=n, mask=mask):
                    self.check_components(graph, groups.values())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GraphTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)

    example = {"A": ["B"], "B": ["A", "C"], "C": ["B"], "D": []}
    print("Компоненты связности:")
    for component in connected_components(example):
        print(component)
