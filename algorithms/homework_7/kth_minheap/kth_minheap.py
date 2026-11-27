import random
import unittest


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


def makeheap(arr):
    """Построить minheap в исходном списке снизу вверх за O(n)."""
    for index in range(len(arr) // 2 - 1, -1, -1):
        sift_down(arr, index, len(arr))
    return arr


def validate_k(nums, k):
    if type(k) is not int:
        raise TypeError("k должен быть целым числом")
    if not 1 <= k <= len(nums):
        raise ValueError("k должен быть от 1 до длины массива")


def kth_largest(nums, k):
    """Найти k-й максимум своей minheap размера k, сохранив вход."""
    validate_k(nums, k)
    heap = nums[:k]
    makeheap(heap)

    for index in range(k, len(nums)):
        if nums[index] > heap[0]:
            heap[0] = nums[index]
            sift_down(heap, 0, k)

    return heap[0]


def kth_largest_heapq(nums, k):
    """Тот же алгоритм с библиотечной minheap размера k."""
    import heapq

    validate_k(nums, k)
    heap = nums[:k]
    heapq.heapify(heap)

    for index in range(k, len(nums)):
        if nums[index] > heap[0]:
            heapq.heapreplace(heap, nums[index])

    return heap[0]


class KthMinheapTests(unittest.TestCase):
    def check_result(self, nums, k, expected):
        for func in (kth_largest, kth_largest_heapq):
            original = nums.copy()
            with self.subTest(method=func.__name__, nums=nums, k=k):
                self.assertEqual(func(nums, k), expected)
                self.assertEqual(nums, original)

    def test_examples(self):
        self.check_result([3, 2, 1, 5, 6, 4], 2, 5)
        self.check_result([3, 2, 3, 1, 2, 4, 5, 5, 6], 4, 4)

    def test_edges_duplicates_zero_and_negatives(self):
        for nums, k, expected in (
            ([7], 1, 7),
            ([3, 1, 2], 1, 3),
            ([3, 1, 2], 3, 1),
            ([5, 5, 4], 2, 5),
            ([4, 4, 4, 4], 3, 4),
            ([-5, -1, -3, -1], 2, -1),
            ([0, -2, 0, 3], 2, 0),
        ):
            self.check_result(nums, k, expected)

    def test_all_ranks_in_random_arrays(self):
        rng = random.Random(42)
        for size in range(1, 51):
            nums = [rng.randint(-20, 20) for _ in range(size)]
            expected = sorted(nums, reverse=True)
            for k in range(1, size + 1):
                self.check_result(nums, k, expected[k - 1])

    def test_large_input_small_heap(self):
        nums = list(range(10000))
        self.check_result(nums, 5, 9995)

    def test_invalid_k_does_not_change_input(self):
        for func in (kth_largest, kth_largest_heapq):
            for nums, k, error in (
                ([], 1, ValueError),
                ([1, 2], 0, ValueError),
                ([1, 2], -1, ValueError),
                ([1, 2], 3, ValueError),
                ([1, 2], 1.5, TypeError),
                ([1, 2], "1", TypeError),
                ([1, 2], True, TypeError),
            ):
                original = nums.copy()
                with self.subTest(method=func.__name__, nums=nums, k=k):
                    with self.assertRaises(error):
                        func(nums, k)
                    self.assertEqual(nums, original)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(KthMinheapTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
