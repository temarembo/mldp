import random
import unittest
import itertools


def sift_down_max(arr, index, size):
    """Восстановить maxheap в arr[0:size] без создания среза."""
    while 2 * index + 1 < size:
        child = 2 * index + 1
        right = child + 1

        if right < size and arr[right] > arr[child]:
            child = right
        if arr[index] >= arr[child]:
            break

        arr[index], arr[child] = arr[child], arr[index]
        index = child


def heapsort(arr):
    """Отсортировать исходный список по возрастанию за O(n log n)."""
    n = len(arr)

    # В maxheap корень содержит максимум текущего участка.
    for index in range(n // 2 - 1, -1, -1):
        sift_down_max(arr, index, n)

    for end in range(n - 1, 0, -1):
        arr[0], arr[end] = arr[end], arr[0]
        sift_down_max(arr, 0, end)

    return arr


def mergesort(nums):
    arr = nums.copy()
    n = len(arr)
    buffer = arr.copy()
    width = 1

    while width < n:
        for start in range(0, n, 2 * width):
            middle = min(start + width, n)
            end = min(start + 2 * width, n)

            i = start
            j = middle
            k = start

            while i < middle and j < end:
                if arr[i] <= arr[j]:
                    buffer[k] = arr[i]
                    i += 1
                else:
                    buffer[k] = arr[j]
                    j += 1
                k += 1

            while i < middle:
                buffer[k] = arr[i]
                i += 1
                k += 1

            while j < end:
                buffer[k] = arr[j]
                j += 1
                k += 1

        arr, buffer = buffer, arr
        width *= 2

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


class HeapsortTests(unittest.TestCase):
    def check_sorted(self, original):
        arr = original.copy()
        result = heapsort(arr)
        self.assertIs(result, arr)
        self.assertEqual(arr, sorted(original))

    def test_edge_cases_and_same_list(self):
        for nums in CASES:
            with self.subTest(nums=nums):
                self.check_sorted(nums)

    def test_all_small_arrays_with_duplicates(self):
        for size in range(6):
            for values in itertools.product((-1, 0, 1), repeat=size):
                with self.subTest(values=values):
                    self.check_sorted(list(values))

    def test_large_and_random_inputs(self):
        rng = random.Random(42)
        cases = [
            list(range(5000)),
            list(range(4999, -1, -1)),
            [7] * 5000,
            [rng.randint(-10000, 10000) for _ in range(5000)],
        ]
        for case, nums in enumerate(cases):
            with self.subTest(case=case):
                self.check_sorted(nums)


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
    functions = (heapsort, sorted, mergesort)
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
                    if result != expected:
                        raise AssertionError(f"Некорректная сортировка: {func.__name__}")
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
    random_times = {
        name: timings[largest, "Случайный", name] for name in names
    }
    fastest = min(random_times, key=lambda name: random_times[name])
    lines.extend([
        "", "### Выводы", "",
        f"- На случайном массиве при n = {largest} самый быстрый "
        f"в этом запуске — {fastest}.",
        "- Встроенный sorted выполняет основную работу в C и использует "
        "упорядоченные участки. Учебные heapsort и mergesort исполняют циклы на Python.",
        "- Heapsort гарантирует O(n log n) в худшем случае и O(1) "
        "дополнительной памяти; он нестабилен. Mergesort стабилен, но требует O(n) памяти.",
        "- На одинаковых значениях sift_down_max сразу останавливается, "
        "и эта реализация heapsort работает линейно.",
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
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(HeapsortTests)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        raise SystemExit(not result.wasSuccessful())
