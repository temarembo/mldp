import random
import unittest
import itertools
from collections import Counter


def sift_up(heap, index):
    """Поднять элемент, если он меньше родителя в minheap."""
    while index > 0:
        parent = (index - 1) // 2
        if heap[parent] <= heap[index]:
            break
        heap[parent], heap[index] = heap[index], heap[parent]
        index = parent


def sift_down(heap, index, size):
    """Опустить элемент в minheap; size — исключающая правая граница."""
    while 2 * index + 1 < size:
        child = 2 * index + 1
        right = child + 1

        if right < size and heap[right] < heap[child]:
            child = right
        if heap[index] <= heap[child]:
            break

        heap[index], heap[child] = heap[child], heap[index]
        index = child


def makeheap_n_log_n(arr):
    """Построить minheap в исходном списке последовательными sift_up."""
    for index in range(1, len(arr)):
        sift_up(arr, index)
    return arr


def makeheap(arr):
    """Построить minheap в исходном списке снизу вверх за O(n)."""
    for index in range(len(arr) // 2 - 1, -1, -1):
        sift_down(arr, index, len(arr))
    return arr


CASES = [
    [],
    [7],
    [2, 1],
    [1, 2],
    [4, 4, 4, 4],
    [9, 5, 6, 2, 3, 8, 1],
    [3, -1, 0, 3, -5, 2],
    list(range(10)),
    list(range(9, -1, -1)),
    [9, 3, 7, 1, 8, 2],
]


class MakeheapTests(unittest.TestCase):
    def check_heap(self, original, func):
        arr = original.copy()
        result = func(arr)
        self.assertIs(result, arr)
        self.assertEqual(Counter(arr), Counter(original))
        for child in range(1, len(arr)):
            self.assertLessEqual(arr[(child - 1) // 2], arr[child])
        if arr:
            self.assertEqual(arr[0], min(original))

    def test_edge_cases_and_inplace(self):
        for func in (makeheap_n_log_n, makeheap):
            for original in CASES:
                with self.subTest(method=func.__name__, nums=original):
                    self.check_heap(original, func)

    def test_all_small_arrays_with_duplicates(self):
        for size in range(6):
            for values in itertools.product((-1, 0, 1), repeat=size):
                for func in (makeheap_n_log_n, makeheap):
                    with self.subTest(method=func.__name__, values=values):
                        self.check_heap(list(values), func)

    def test_large_and_random_inputs(self):
        rng = random.Random(42)
        cases = [
            list(range(5000)),
            list(range(4999, -1, -1)),
            [7] * 5000,
            [rng.randint(-10000, 10000) for _ in range(5000)],
        ]
        for func in (makeheap_n_log_n, makeheap):
            for case, original in enumerate(cases):
                with self.subTest(method=func.__name__, case=case):
                    self.check_heap(original, func)

    def test_sift_up_after_insert(self):
        heap = [2, 4, 3, 8, 5, 1]
        sift_up(heap, len(heap) - 1)
        self.assertEqual(heap[0], 1)
        self.assertEqual(Counter(heap), Counter([2, 4, 3, 8, 5, 1]))
        for child in range(1, len(heap)):
            self.assertLessEqual(heap[(child - 1) // 2], heap[child])

    def test_sift_down_respects_heap_boundary(self):
        heap = [9, 2, 3, 4, 5, -100]
        sift_down(heap, 0, 5)
        self.assertEqual(heap[5], -100)
        self.assertEqual(Counter(heap[:5]), Counter([9, 2, 3, 4, 5]))
        for child in range(1, 5):
            self.assertLessEqual(heap[(child - 1) // 2], heap[child])


def compare(sizes=(1000, 5000, 20000), repeats=5, date=None):
    import csv
    from datetime import datetime
    from io import StringIO
    from pathlib import Path
    import platform
    from statistics import median
    import sys
    from time import perf_counter
    from zoneinfo import ZoneInfo

    date = date or datetime.now(ZoneInfo("Europe/Moscow")).date().isoformat()
    functions = (makeheap_n_log_n, makeheap)
    names = [func.__name__ for func in functions]
    lines = [
        "## Сравнение времени",
        "",
        f"Дата: {date} (Europe/Moscow). Python {sys.version.split()[0]}; "
        f"{platform.system()} {platform.release()}, {platform.machine()}.",
        f"Медиана {repeats} запусков после одного прогрева; время в миллисекундах.",
        "Данные воспроизводимы: random.Random(42).",
        "",
        "Свежая копия входа готовится до таймера. Прогрев и проверка результата "
        "не учитываются; внутренние выделения памяти алгоритмов учитываются.",
        "",
        "| n | Данные | " + " | ".join(names) + " |",
        "|---:|---|" + "---:|" * len(names),
    ]
    raw = StringIO()
    writer = csv.writer(raw, lineterminator="\n")
    writer.writerow(["n", "case", "algorithm", "median_ms", "samples_ms"])
    timings = {}

    for n in sizes:
        rng = random.Random(42)
        cases = {
            "Случайный": [rng.randint(-10 * n, 10 * n) for _ in range(n)],
            "Возрастающий": list(range(n)),
            "Убывающий": list(range(n - 1, -1, -1)),
            "Одинаковые": [7] * n,
        }
        for case, nums in cases.items():
            expected = sorted(nums)
            values = []
            for func in functions:
                samples = []
                for repetition in range(repeats + 1):
                    arr = nums.copy()
                    start = perf_counter()
                    result = func(arr)
                    elapsed = (perf_counter() - start) * 1000
                    valid = all(
                        result[(child - 1) // 2] <= result[child]
                        for child in range(1, len(result))
                    )
                    if not valid or sorted(result) != expected or result is not arr:
                        raise AssertionError(f"Некорректная куча: {func.__name__}")
                    if repetition > 0:
                        samples.append(elapsed)
                value = median(samples)
                values.append(value)
                timings[n, case, func.__name__] = value
                writer.writerow([
                    n, case, func.__name__, f"{value:.9f}",
                    ";".join(f"{sample:.9f}" for sample in samples),
                ])
            lines.append(
                f"| {n} | {case} | "
                + " | ".join(f"{value:.6f}" for value in values) + " |"
            )

    largest = max(sizes)
    ratio = (
        timings[largest, "Убывающий", "makeheap_n_log_n"]
        / timings[largest, "Убывающий", "makeheap"]
    )
    lines.extend([
        "", "### Выводы", "",
        f"- На убывающем массиве при n = {largest} отношение времени "
        f"построения вставками к построению снизу вверх составило {ratio:.2f}.",
        "- Убывающий вход заставляет каждый новый элемент подниматься к корню: "
        "на нём хорошо видна разница между O(n log n) и O(n).",
        "- На возрастающем входе sift_up останавливается сразу. "
        "Небольшая разница времени здесь не противоречит худшей оценке O(n log n).",
    ])
    lines.extend([
        "",
        "Замеры зависят от окружения и нагрузки. Медиана уменьшает шум, "
        "но не заменяет асимптотического доказательства. "
        "Время не используется как критерий прохождения тестов.",
        "",
    ])
    print("\n".join(lines))
    lines.extend([
        "<details>", "<summary>Исходные измерения</summary>", "",
        "```csv", raw.getvalue().rstrip(), "```", "", "</details>", "",
    ])
    path = Path(__file__).with_name("README.md")
    report = path.read_text(encoding="utf-8")
    start = "<!-- benchmark-results:start -->"
    end = "<!-- benchmark-results:end -->"
    before, marker, rest = report.partition(start)
    _, closing, after = rest.partition(end)
    if not marker or not closing:
        raise ValueError("В README.md отсутствуют границы раздела замеров")
    path.write_text(
        before + start + "\n\n" + "\n".join(lines) + "\n" + end + after,
        encoding="utf-8",
    )
    print("Таблица и исходные измерения сохранены в README.md.")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--benchmark", action="store_true")
    parser.add_argument("--sizes", nargs="+", type=int, default=[1000, 5000, 20000])
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--date", default=None)
    args = parser.parse_args()
    if args.repeats < 1 or any(n < 1 for n in args.sizes):
        parser.error("Размеры и число повторений должны быть положительными")
    if args.benchmark:
        compare(sorted(set(args.sizes)), args.repeats, args.date)
    else:
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(MakeheapTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(not result.wasSuccessful())
