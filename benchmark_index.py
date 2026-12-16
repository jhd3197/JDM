"""Verify exact single-game reads and measure indexed lookup latency."""

import argparse
from math import ceil
from pathlib import Path
import random
import statistics
from time import perf_counter_ns
import indexed
import jdm


def elapsed(start):
    return (perf_counter_ns() - start) / 1_000_000


def run(path, source, queries):
    t = perf_counter_ns()
    with indexed.Archive(path) as reader:
        opened = elapsed(t)
        spec = [(name, len(rows)) for name, rows in source.items()]
        jdm.require(spec == [(s, n) for s, n, *_ in reader.files], "wrong PGN list")
        initial = reader.bytes_read
        first = queries[0]
        t = perf_counter_ns()
        game = reader.get(*first)
        startup = elapsed(t)
        jdm.require(game == source[first[0]][first[1] - 1])
        print(f"{path.name}: {path.stat().st_size:,} bytes, {reader.block} lines/block")
        print(
            f"open {opened:.2f} ms, {initial:,} bytes | first get {startup:.2f} ms, {reader.bytes_read - initial:,} bytes"
        )
        timings = []
        read = reader.bytes_read
        for name, n in queries[1:]:
            t = perf_counter_ns()
            game = reader.get(name, n)
            timings.append(elapsed(t))
            jdm.require(game == source[name][n - 1], "wrong record")
        print(
            f"{len(timings)} verified random reads | p50 {statistics.median(timings):.2f} ms | p95 {sorted(timings)[ceil(0.95 * len(timings)) - 1]:.2f} ms | mean bytes requested {(reader.bytes_read - read) / len(timings):,.0f}"
        )
        for name, count in spec:
            if count:
                for i in (1, count):
                    jdm.require(
                        reader.get(name, i) == source[name][i - 1],
                        "file boundary mismatch",
                    )
    with indexed.Archive(path) as reader:
        t = perf_counter_ns()
        files = reader.unpack()
        full = elapsed(t)
        jdm.require(
            files == {name: b"".join(rows) for name, rows in source.items()},
            "bulk decode mismatch",
        )
        print(f"full decode {full / 1000:.2f} s, all files and boundaries verified")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("archives", type=Path, nargs="+")
    cli.add_argument("--samples", type=int, default=500)
    args = cli.parse_args()
    source = {
        name: indexed.source_records(data)
        for name, data in jdm.load_files(args.source).items()
    }
    population = [
        (name, i + 1) for name, games in source.items() for i in range(len(games))
    ]
    jdm.require(population and args.samples > 0, "no games to sample")
    rng = random.Random(3197)
    queries = [rng.choice(population) for _ in range(args.samples + 1)]
    for path in args.archives:
        run(path, source, queries)
