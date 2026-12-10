def analyze_graph(graph):
    """Вернуть (цикл, None) либо (None, топологический порядок)."""
    vertices = dict.fromkeys(graph)
    for neighbors in graph.values():
        for neighbor in neighbors:
            vertices.setdefault(neighbor, None)

    # 0 — не посещена, 1 — находится в текущем пути, 2 — полностью обработана.
    color = {vertex: 0 for vertex in vertices}
    order = []

    for start in vertices:
        if color[start] != 0:
            continue

        color[start] = 1
        path = [start]
        position = {start: 0}
        stack = [(start, iter(graph.get(start, [])))]

        while stack:
            vertex, neighbors = stack[-1]
            try:
                neighbor = next(neighbors)
            except StopIteration:
                stack.pop()
                color[vertex] = 2
                order.append(vertex)
                position.pop(vertex)
                path.pop()
                continue

            if color[neighbor] == 1:
                cycle = path[position[neighbor]:] + [neighbor]
                return cycle, None

            if color[neighbor] == 0:
                color[neighbor] = 1
                position[neighbor] = len(path)
                path.append(neighbor)
                stack.append((neighbor, iter(graph.get(neighbor, []))))

    order.reverse()
    return None, order


import copy
import itertools
import unittest


class DagTests(unittest.TestCase):
    def check_result(self, graph, has_cycle):
        original = copy.deepcopy(graph)
        cycle, order = analyze_graph(graph)
        self.assertEqual(graph, original)
        vertices = set(graph)
        vertices.update(neighbor for neighbors in graph.values() for neighbor in neighbors)

        if has_cycle:
            self.assertIsNone(order)
            self.assertIsNotNone(cycle)
            self.assertGreaterEqual(len(cycle), 2)
            self.assertEqual(cycle[0], cycle[-1])
            self.assertEqual(len(set(cycle[:-1])), len(cycle) - 1)
            for left, right in zip(cycle, cycle[1:]):
                self.assertIn(right, graph.get(left, []))
        else:
            self.assertIsNone(cycle)
            self.assertEqual(set(order), vertices)
            self.assertEqual(len(order), len(vertices))
            position = {vertex: index for index, vertex in enumerate(order)}
            for vertex, neighbors in graph.items():
                for neighbor in neighbors:
                    self.assertLess(position[vertex], position[neighbor])

    def test_empty_and_isolated_vertices(self):
        self.check_result({}, False)
        self.check_result({0: [], 1: [], 2: []}, False)

    def test_dag_with_shared_descendant(self):
        self.check_result({"A": ["B", "C"], "B": ["D"], "C": ["D"], "D": []}, False)

    def test_disconnected_dag_and_neighbor_only_vertex(self):
        self.check_result({"A": ["B"], "C": ["D"], "E": []}, False)

    def test_parallel_edges_do_not_create_cycle(self):
        self.check_result({0: [1, 1], 1: [2, 2]}, False)

    def test_self_loop_and_two_vertex_cycle(self):
        self.check_result({None: [None]}, True)
        self.check_result({0: [1], 1: [0]}, True)

    def test_cycle_in_later_component(self):
        self.check_result({0: [1], 1: [], 2: [3], 3: [4], 4: [2]}, True)

    def test_returned_cycle_excludes_prefix(self):
        graph = {0: [1], 1: [2], 2: [3], 3: [1]}
        self.check_result(graph, True)
        cycle, _ = analyze_graph(graph)
        self.assertNotIn(0, cycle)

    def test_mixed_hashable_labels(self):
        self.check_result({None: [0], 0: ["A"], (1, 2): ["A"]}, False)
        self.check_result({None: [0], 0: ["A"], "A": [None]}, True)

    def test_long_chain_and_long_cycle_without_recursion(self):
        n = 10000
        graph = {vertex: [vertex + 1] for vertex in range(n - 1)}
        self.check_result(graph, False)
        graph[n - 1] = [n // 2]
        self.check_result(graph, True)

    def test_all_directed_graphs_up_to_three_vertices(self):
        # Независимый эталон наличия цикла — алгоритм Кана.
        for n in range(4):
            edges = list(itertools.product(range(n), repeat=2))
            for mask in range(1 << len(edges)):
                graph = {vertex: [] for vertex in range(n)}
                indegree = [0] * n
                for bit, (left, right) in enumerate(edges):
                    if mask & (1 << bit):
                        graph[left].append(right)
                        indegree[right] += 1

                ready = [vertex for vertex in range(n) if indegree[vertex] == 0]
                processed = 0
                while ready:
                    vertex = ready.pop()
                    processed += 1
                    for neighbor in graph[vertex]:
                        indegree[neighbor] -= 1
                        if indegree[neighbor] == 0:
                            ready.append(neighbor)

                with self.subTest(n=n, mask=mask):
                    self.check_result(graph, processed != n)


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DagTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise SystemExit(1)

    for example in ({"A": ["B"], "B": ["C"], "C": ["A"]}, {"A": ["B", "C"], "B": ["D"], "C": ["D"]}):
        cycle, order = analyze_graph(example)
        if cycle is not None:
            print("Найден цикл:", cycle)
        else:
            print("Топологический порядок:", order)
