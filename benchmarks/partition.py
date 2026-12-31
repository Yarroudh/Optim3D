"""Measure partitioning only, excluding file I/O and external programs."""

import argparse
from time import perf_counter

import numpy as np

from optim3d.spatial import partition


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=1_000_000)
    parser.add_argument("--limit", type=int, default=3500)
    args = parser.parse_args()
    x, y = np.random.default_rng(42).random((2, args.count))
    start = perf_counter()
    leaves = list(partition(x, y, (0, 0, 1, 1), args.limit))
    elapsed = perf_counter() - start
    rows = np.concatenate([leaf.rows for leaf in leaves])
    np.testing.assert_array_equal(np.sort(rows), np.arange(args.count))
    print(f"{len(rows):,} centroids, {len(leaves)} leaves, {elapsed:.3f} seconds")


if __name__ == "__main__":
    main()
