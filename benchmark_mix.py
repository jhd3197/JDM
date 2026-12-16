"""Compare formats on a second corpus and controlled variations in PGN layout.

Supply the benchmark.pgn file included with chess.js 1.4.0 for reproduction.
python-chess is only needed to generate the deterministic stress tests.
"""

import argparse
import contextlib
import gzip
import hashlib
import io
import json
import lzma
from pathlib import Path
import random
import time

import chess.pgn
import indexed
import jdm


def render(original, kind):
    stream = io.StringIO(original.decode("utf-8-sig"))
    out = []
    rng = random.Random(3197)
    while (g := chess.pgn.read_game(stream)) is not None:
        jdm.require(not g.errors, "PGN parser errors")
        if kind == "clocks":
            clocks = [6000, 6000]
            g.headers["TimeControl"] = "600+2"
            for i, node in enumerate(g.mainline()):
                clocks[i % 2] = max(1, clocks[i % 2] + 20 - rng.randint(1, 155))
                node.set_clock(clocks[i % 2] / 10)
        elif kind == "variations":
            for i, node in enumerate(g.mainline()):
                if i % 12 == 0:
                    other = next(
                        (m for m in node.parent.board().legal_moves if m != node.move),
                        None,
                    )
                    if other:
                        branch = node.parent.add_variation(other)
                        branch.comment = "Alternative for review"
        out.append(
            g.accept(
                chess.pgn.StringExporter(headers=True, variations=True, comments=True)
            )
        )
    return ("\n\n".join(out) + "\n").encode()


def check(files):
    data = b"".join(files.values())
    gz = gzip.compress(data, compresslevel=6, mtime=0)
    xz = lzma.compress(data, preset=6)
    jdm.require(gzip.decompress(gz) == lzma.decompress(xz) == data)
    results = {
        "sha256": hashlib.sha256(data).hexdigest(),
        "pgn": len(data),
        "gzip6": len(gz),
        "xz6": len(xz),
    }
    for name, encode in (
        ("compact", lambda: jdm.pack(files)[0]),
        ("dense", lambda: jdm.pack(files, dense=True)[0]),
        ("indexed", lambda: indexed.pack(files)),
    ):
        with contextlib.redirect_stdout(io.StringIO()):
            t = time.perf_counter()
            encoded = encode()
            packed = time.perf_counter()
            restored = jdm.unpack(encoded)
            done = time.perf_counter()
        jdm.require(files == restored)
        results[name] = {
            "format": encoded[:4].decode(),
            "bytes": len(encoded),
            "encode_s": round(packed - t, 3),
            "decode_s": round(done - packed, 3),
        }
    return results


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pgn", type=Path)
    args = cli.parse_args()
    raw = args.pgn.read_bytes()
    for kind in ["unchanged", "clocks", "variations", "single"]:
        data = (
            raw
            if kind == "unchanged"
            else jdm.records(raw)[0]
            if kind == "single"
            else render(raw, kind)
        )
        print(
            json.dumps(
                {
                    "sample": kind,
                    "records": len(indexed.source_records(data)),
                    **check({"sample.pgn": data}),
                }
            ),
            flush=True,
        )
