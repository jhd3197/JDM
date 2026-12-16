"""Just Decode Moves | JDE2 indexed Torre review sidecar.

The archive covers analysis.jsonl and review-lines/*.json. Original game rows
remain in games.jsonl. Compact replay needs a trusted compatible Torre checkout.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from contextlib import ExitStack
import hashlib
import io
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib

MAGIC = b"JDE2"
U32 = struct.Struct("<I")
ANALYSIS = "analysis.jsonl"
CACHE = re.compile(r"review-lines/([a-f0-9]{64})\.json")
MAX_RECORD = 64 * 1024**2
MAX_SOURCE = 512 * 1024**2


def require(ok, reason="invalid JDE2 archive"):
    if not ok:
        raise ValueError(reason)


def compact(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def sha(data):
    return hashlib.sha256(data).digest()


def inflate(raw):
    decoder = zlib.decompressobj()
    data = decoder.decompress(raw, MAX_RECORD + 1)
    require(
        decoder.eof and not decoder.unused_data and len(data) <= MAX_RECORD,
        "bad or oversized JDE2 frame",
    )
    return data


def read_exact(fp, n):
    data = fp.read(n)
    require(len(data) == n, "truncated JDE2 archive")
    return data


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(data):
    return base64.b64decode(data, validate=True)


def game_id(row):
    if isinstance(row, dict) and type(row.get("id")) in (str, int):
        return str(row["id"])
    return None


def game_map(games):
    return {game_id(row): row for row in games if game_id(row) is not None}


def review_path(grade):
    """Torre review cache v1 keys. Unrecognized references stay independent."""
    if not isinstance(grade, dict):
        return None
    version, profile, game = (
        grade.get(k) for k in ("engine_version", "engine_profile", "game_sha256")
    )
    if version != 1 or not isinstance(profile, str) or not isinstance(game, str):
        return None
    key = sha(compact([version, "stockfish", profile, game])).hex()
    return "review-lines/" + key + ".json"


class Replay:
    """Dedicated local process for optional Torre code and replay-only hooks."""

    def __init__(self, root):
        worker = Path(__file__).with_name("replay.py")
        self.proc = subprocess.Popen(
            [sys.executable, "-I", "-B", str(worker), str(Path(root).resolve())],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        try:
            self.rules = self._receive()
        except BaseException:
            self.close()
            raise

    def _receive(self):
        line = self.proc.stdout.readline()
        require(
            line,
            "Torre replay failed. Check the supplied checkout and python-chess installation.",
        )
        return json.loads(line)

    def call(self, op, record, **kwargs):
        self.proc.stdin.write(compact(dict(op=op, record=record, **kwargs)) + b"\n")
        self.proc.stdin.flush()
        return self._receive()

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except (BrokenPipeError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            self.proc.stdout.close()


def pack(files, games=(), *, torre=None, mode="auto", engine=None):
    """Build a JDE2 sidecar. Supply a trusted Torre path to enable regrading.

    files is a dictionary of original relative names and bytes. games is an
    iterable of imported record dictionaries. mode='portable' avoids regrading.
    mode='strict' rejects any analysis row that cannot be encoded compactly.
    """
    require(mode in ("auto", "strict", "portable"), "unknown evidence mode")
    require(
        all(name == ANALYSIS or CACHE.fullmatch(name) for name in files),
        "unexpected review file name",
    )
    require(sum(map(len, files.values())) <= MAX_SOURCE, "review batch exceeds 512 MiB")
    records = game_map(games)
    frames, entries = [], []
    linked = set()
    rules = None

    def append(gid, name, kind, profile, eol, raw):
        require(len(raw) <= MAX_RECORD, "evidence row exceeds 64 MiB")
        data = zlib.compress(raw, 9)
        entries.append([gid, name, kind, profile, eol, len(data), sha(data).hex()])
        frames.append(data)

    with ExitStack() as stack:
        worker = None
        for ordinal, row in enumerate(
            files.get(ANALYSIS, b"").splitlines(keepends=True), 1
        ):
            try:
                grade = json.loads(row)
            except (ValueError, UnicodeError):
                grade = None
            gid = game_id(grade)
            name = review_path(grade)
            if name not in files:
                name = None
            else:
                linked.add(name)
            cache = files.get(name, b"")
            if mode != "portable" and torre is not None and gid in records and name:
                if worker is None:
                    worker = Replay(torre)
                    stack.callback(worker.close)
                reply = worker.call(
                    "encode", records[gid], row=b64(row), cache=b64(cache)
                )
                if "error" not in reply:
                    rules = worker.rules
                    append(
                        gid,
                        name,
                        "compact",
                        reply["profile"],
                        reply["eol"],
                        unb64(reply["data"]),
                    )
                    continue
            if mode == "strict":
                raise ValueError(f"analysis row {ordinal} cannot be rebuilt exactly")
            append(gid, name, "literal", None, None, U32.pack(len(row)) + row + cache)

    for name in sorted(set(files) - linked - {ANALYSIS}):
        append(None, name, "orphan", None, None, files[name])
    header = compact(
        dict(analysis=ANALYSIS in files, rules=rules, engine=engine, entries=entries)
    )
    require(len(header) <= MAX_RECORD, "index exceeds 64 MiB")
    index = zlib.compress(header, 9)
    return MAGIC + U32.pack(len(index)) + sha(index) + index + b"".join(frames)


class Evidence:
    """Single-reader context manager with lookup by game ID or full restore."""

    def __init__(self, source, games=(), *, torre=None):
        self.fp = (
            io.BytesIO(source) if isinstance(source, bytes) else Path(source).open("rb")
        )
        self.torre = torre
        self.worker = None
        try:
            self.games = game_map(games)
            self._index()
        except BaseException:
            self.close()
            raise

    def _index(self):
        size = self.fp.seek(0, 2)
        self.fp.seek(0)
        require(read_exact(self.fp, 4) == MAGIC, "unsupported evidence version")
        n = U32.unpack(read_exact(self.fp, 4))[0]
        require(n <= MAX_RECORD + 65536 and n <= size - 40)
        checksum = read_exact(self.fp, 32)
        raw = read_exact(self.fp, n)
        require(sha(raw) == checksum, "damaged evidence index")
        info = json.loads(inflate(raw))
        self.rules = info["rules"]
        self.engine = info.get("engine")
        self.has_analysis = info["analysis"]
        self.entries = info["entries"]
        self.offsets = []
        self.ids = {}
        counts = Counter()
        start = 40 + n
        for i, (gid, name, kind, profile, eol, length, digest) in enumerate(
            self.entries
        ):
            require(name is None or CACHE.fullmatch(name), "invalid cache path")
            require(kind in ("compact", "literal", "orphan"))
            require(0 < length <= MAX_RECORD + 65536)
            if kind == "compact":
                require(
                    name
                    and gid is not None
                    and self.rules
                    and eol in ("", "\n", "\r\n")
                )
            if kind == "orphan":
                require(name and gid is None)
            else:
                require(self.has_analysis)
            counts[kind] += 1
            self.offsets.append(start)
            if gid is not None:
                self.ids[gid] = i
            start += length
        require(start == size, "unexpected evidence length")
        self.summary = {k: counts[k] for k in ("compact", "literal", "orphan")}

    def _read(self, i):
        gid, name, kind, profile, eol, size, digest = self.entries[i]
        self.fp.seek(self.offsets[i])
        data = read_exact(self.fp, size)
        require(sha(data).hex() == digest, "damaged evidence frame")
        raw = inflate(data)
        if kind == "orphan":
            return b"", raw
        if kind == "literal":
            require(len(raw) >= 4)
            n = U32.unpack_from(raw)[0]
            require(4 + n <= len(raw))
            return raw[4 : 4 + n], raw[4 + n :] if name else None
        require(gid in self.games, "missing source game for compact review")
        require(
            self.torre is not None,
            "supply a matching trusted Torre checkout for compact replay",
        )
        if self.worker is None:
            self.worker = Replay(self.torre)
        require(
            self.worker.rules == self.rules,
            "incompatible Torre scoring code or runtime",
        )
        reply = self.worker.call(
            "decode", self.games[gid], data=b64(raw), profile=profile, eol=eol
        )
        require("error" not in reply, "source game changed or review bytes differ")
        return unb64(reply["row"]), unb64(reply["cache"])

    def get(self, gid):
        """Last physical analysis row for an ID and its review bytes, if present."""
        key = str(gid)
        if key not in self.ids:
            raise KeyError(key)
        return self._read(self.ids[key])

    def restore(self):
        out = {}
        rows = bytearray()
        caches = 0
        for i, entry in enumerate(self.entries):
            row, cache = self._read(i)
            rows.extend(row)
            name = entry[1]
            if name is not None:
                if name not in out:
                    caches += len(cache)
                    out[name] = cache
                require(out[name] == cache, "inconsistent shared review")
            require(caches + len(rows) <= MAX_SOURCE, "review batch exceeds 512 MiB")
        if self.has_analysis:
            out[ANALYSIS] = bytes(rows)
        return out

    def close(self):
        self.fp.close()
        if self.worker is not None:
            self.worker.close()
            self.worker = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def read_games(folder):
    path = folder / "games.jsonl"
    if not path.exists():
        return []
    with path.open("rb") as f:
        return [json.loads(line) for line in f if line.strip()]


def read_files(folder):
    files = {}
    analysis = folder / ANALYSIS
    if analysis.exists():
        files[ANALYSIS] = analysis.read_bytes()
    for path in sorted((folder / "review-lines").glob("*.json")):
        files["review-lines/" + path.name] = path.read_bytes()
    require(files, "no analysis or review files found")
    return files


def write_files(folder, files):
    folder.mkdir(parents=True, exist_ok=False)
    for name, raw in files.items():
        require(name == ANALYSIS or CACHE.fullmatch(name), "invalid output name")
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as f:
            f.write(raw)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    for action in ("pack", "verify", "restore", "get"):
        p = commands.add_parser(action)
        if action == "pack":
            p.add_argument("data", type=Path)
            p.add_argument("archive", type=Path)
            p.add_argument(
                "--mode", choices=("auto", "portable", "strict"), default="auto"
            )
        else:
            p.add_argument("archive", type=Path)
            p.add_argument("data", type=Path)
        if action == "get":
            p.add_argument("id")
        if action in ("restore", "get"):
            p.add_argument("output", type=Path)
        p.add_argument(
            "--torre",
            type=Path,
            help="Trusted local Torre checkout for compact regrading.",
        )
    args = cli.parse_args()
    # Portable archives do not depend on games.jsonl.
    portable = getattr(args, "mode", None) == "portable"
    games = read_games(args.data) if args.torre is not None and not portable else []
    if args.action == "pack":
        files = read_files(args.data)
        data = pack(files, games, torre=args.torre, mode=args.mode)
        with Evidence(data, games, torre=args.torre) as archive:
            require(archive.restore() == files, "evidence round trip failed")
            print(archive.summary)
        with args.archive.open("xb") as f:
            f.write(data)
        print(
            f"Verified {sum(map(len, files.values())):,} original bytes in {len(data):,} bytes."
        )
        return
    with Evidence(args.archive, games, torre=args.torre) as archive:
        if args.action == "get":
            row, cache = archive.get(args.id)
            files = {ANALYSIS: row}
            if cache is not None:
                files[archive.entries[archive.ids[args.id]][1]] = cache
            write_files(args.output, files)
        elif args.action == "restore":
            write_files(args.output, archive.restore())
        else:
            require(
                archive.restore() == read_files(args.data),
                "source and restored files differ",
            )
            print("All analysis and review bytes verified.")
        print(archive.summary)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, zlib.error) as exc:
        sys.exit(f"JDE2: {exc}")
