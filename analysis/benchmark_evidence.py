"""Build real Torre review rows in memory and compare the complete JDE sidecar."""

import argparse
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import statistics
import sys
import time
from unittest.mock import patch

from analysis import benchmark as bench, codec


def generate(torre, executable, folder, count):
    from torre.analysis import analyze, review_cache
    from torre.games import masters

    players = sorted(p.stem for p in folder.glob("*.pgn"))
    if not 1 <= count <= len(players):
        raise ValueError(
            "Choose a positive sample size at most the number of master PGNs"
        )
    records = bench.sample(folder, alternate=True, players=players[:count])
    files = {"analysis.jsonl": bytearray()}
    search_time = 0
    plies = 0
    with (
        bench.stockfish(executable) as engine,
        patch.object(masters, "_folders", lambda: [folder]),
    ):
        for i, rec in enumerate(records):
            start = time.perf_counter()
            positions = [
                bench.search(engine, board) for board in codec.positions_for(rec)
            ]
            search_time += time.perf_counter() - start
            grades = analyze.analyze_game(
                None, rec, bench.DEPTH, positions=positions, profile=bench.PROFILE
            )
            analysis, review = codec.json_pair(grades, positions)
            key = review_cache.search_key(
                grades["game_sha256"], grades["engine_profile"]
            )
            files["analysis.jsonl"].extend(analysis)
            files[f"review-lines/{key}.json"] = review
            plies += len(positions) - 1
            print(f"Imported {i + 1} games, {plies} plies", flush=True)
    files["analysis.jsonl"] = bytes(files["analysis.jsonl"])
    print(f"Stockfish search {search_time:.2f}s")
    return files, records, bench.provenance(torre, executable)


def run(args):
    root = args.torre.resolve()
    sys.path.insert(0, str(root))
    folder = args.pgn_dir or root / "data" / "masters" / "pgn"
    files, records, env = generate(root, args.stockfish.resolve(), folder, args.count)
    print(json.dumps(env, sort_keys=True), flush=True)
    if args.save_input:
        dest = args.save_input
        dest.mkdir(parents=True, exist_ok=False)
        (dest / "review-lines").mkdir()
        for name, data in files.items():
            (dest / name).write_bytes(data)
        with (dest / "games.jsonl").open("xb") as f:
            for rec in records:
                f.write((json.dumps(rec) + "\n").encode())
        (dest / "engine.json").write_text(json.dumps(env), encoding="utf-8")
        return
    measure(files, records, env, root)


def measure(files, records, env, root):
    from analysis.evidence import Evidence, pack
    from torre.analysis import review_cache

    game_bytes = b"".join((json.dumps(rec) + "\n").encode() for rec in records)
    combined = b"".join(files[k] for k in sorted(files))
    t = time.perf_counter()
    archive = pack(files, records, engine=env, torre=root, mode="strict")
    cost = time.perf_counter() - t
    with Evidence(archive, records, torre=root) as reader:
        print(reader.summary)
        t = time.perf_counter()
        if reader.restore() != files:
            raise ValueError("Restoration mismatch")
        rebuild = time.perf_counter() - t
        times = []
        rows = files["analysis.jsonl"].splitlines(keepends=True)
        for rec, expected in zip(reversed(records), reversed(rows), strict=True):
            t = time.perf_counter()
            row, cache = reader.get(rec["id"])
            times.append((time.perf_counter() - t) * 1000)
            key = json.loads(row)["game_sha256"]
            review_key = review_cache.search_key(key, bench.PROFILE)
            if (
                row != expected
                or json.loads(row)["id"] != rec["id"]
                or cache != files["review-lines/" + review_key + ".json"]
            ):
                raise ValueError("Lookup mismatch")
    print(
        f"Encode and check {cost:.2f}s, restore {rebuild:.2f}s, lookup median {statistics.median(times):.1f}ms"
    )
    print(
        f"Original {len(combined):,} bytes, gzip6 {len(gzip.compress(combined, compresslevel=6)):,}, XZ6 {len(lzma.compress(combined, preset=6)):,}"
    )
    print(f"Portable sidecar {len(pack(files, records, mode='portable')):,} bytes")
    print(
        f"JDE2 complete {len(archive):,} bytes, SHA256 {hashlib.sha256(archive).hexdigest()}"
    )
    print(
        f"Games + review together XZ6 {len(lzma.compress(game_bytes + combined, preset=6)):,}, XZ6 games + JDE2 {len(lzma.compress(game_bytes, preset=6)) + len(archive):,}"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--torre", type=Path, required=True)
    p.add_argument("--stockfish", type=Path, required=True)
    p.add_argument("--pgn-dir", type=Path)
    p.add_argument("--count", type=int, default=24)
    p.add_argument(
        "--save-input",
        type=Path,
        help="Save input rows under a new scratch folder and skip compression.",
    )
    run(p.parse_args())
