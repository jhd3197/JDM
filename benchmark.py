"""Byte-for-byte comparison on a folder of unmodified PGNs."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import time
import jdm
import lzma
from pathlib import Path
import subprocess


def compress(raw, level, codec):
    data = codec.compress(raw, **level)
    jdm.require(codec.decompress(data) == raw, "baseline failed")
    return len(data)


def compare(files, args):
    raw = b"".join(files.values())
    print(f"input bytes {len(raw):,}, SHA256 {hashlib.sha256(raw).hexdigest()}")
    if args.zstd:
        subprocess.run(
            ["node", str(Path(__file__).with_name("benchmark_zstd.mjs"))],
            input=raw,
            check=True,
        )
    with ThreadPoolExecutor(max_workers=2) as pool:
        gz = pool.submit(compress, raw, dict(compresslevel=6, mtime=0), gzip)
        xz = pool.submit(compress, raw, dict(preset=6), lzma)
        t = time.perf_counter()
        packed, lines, moves = jdm.pack(files, dense=args.dense)
        t1 = time.perf_counter()
        jdm.require(jdm.unpack(packed) == files, "PGN round trip failed")
        print(
            f"verified {len(files):,} files, {packed[:4].decode()} {len(packed):,} bytes"
        )
        print(
            f"pack {t1 - t:.2f}s, unpack {time.perf_counter() - t1:.2f}s (baselines running in parallel)"
        )
        print(f"gzip {gz.result():,}, XZ {xz.result():,}")
    if moves is not None:
        print(
            f"structured lines {len(lines):,} | tokens {sum(len(s.split()) for s in lines):,}"
        )
        if args.v1:
            san = b"".join(s + b"\n" for s in lines)
            v1 = jdm.native("v1", san)
            print(
                f"SAN lines {len(san):,} | JDM1 {len(v1):,} | JDM1 gzip {len(gzip.compress(v1, compresslevel=6, mtime=0)):,}"
            )
            print("JDM1 SHA256", hashlib.sha256(v1).hexdigest())
        print(f"{moves[:4].decode()} {len(moves):,} bytes, including order and model")
        if args.unique:
            # Keep one of each line, ordered by its FIRST occurrence.
            unique = list(dict.fromkeys(lines))
            data = jdm.pack_moves(unique, dense=args.dense)
            jdm.require(jdm.unpack_moves(data) == unique)
            print(
                f"distinct lines only {len(unique):,} | tokens {sum(len(s.split()) for s in unique):,} | {data[:4].decode()} {len(data):,}"
            )
            if args.v1:
                old = jdm.native("v1", b"".join(s + b"\n" for s in unique))
                print(
                    f"distinct lines only JDM1 {len(old):,} | JDM1 gzip {len(gzip.compress(old, compresslevel=6, mtime=0)):,}"
                )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--dense", action="store_true", help="use the JDM5 predictor")
    p.add_argument(
        "--zstd", action="store_true", help="also compare Zstandard via Node.js 22.17+"
    )
    p.add_argument(
        "--first-lines",
        action="store_true",
        help="keep the complete first record of each distinct standard main line",
    )
    p.add_argument("--per-file", type=int, help="take this many Event records per PGN")
    p.add_argument(
        "--unique", action="store_true", help="also measure one of each main line"
    )
    p.add_argument(
        "--v1", action="store_true", help="compare JDM1 on standard legal games only"
    )
    args = p.parse_args()
    files = jdm.load_files(args.folder)
    if args.per_file:
        jdm.require(args.per_file > 0)
        files = {k: b"".join(jdm.records(v)[: args.per_file]) for k, v in files.items()}
    if args.first_lines:
        seen = set()
        for name, data in files.items():
            kept = bytearray()
            for record in jdm.records(data):
                parsed = jdm.recognize(record)
                if parsed:
                    line = parsed[1]
                else:
                    generic = jdm.template(record)
                    jdm.require(
                        generic, "--first-lines requires a main line for every record"
                    )
                    line = generic[0]
                if line not in seen:
                    kept.extend(record)
                    seen.add(line)
            files[name] = bytes(kept)
        print(f"kept {len(seen):,} first occurrences")
    compare(files, args)
