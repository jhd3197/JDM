"""Read-only benchmark for keeping Torre's engine evidence and rebuilding its grades."""

import argparse
from contextlib import contextmanager
import gzip
import hashlib
import io
import json
import lzma
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch

import chess.engine
import chess.pgn

if __package__:
    from . import codec
else:
    import codec

DEPTH = codec.DEPTH
PROFILE = codec.PROFILE

sys.dont_write_bytecode = True
SAMPLE = ("Carlsen", "Fischer", "Morphy", "Nakamura", "Anand", "Karpov", "Ding", "Tal")
MAGIC = b"JDE1"


def provenance(torre, executable):
    with executable.open("rb") as handle:
        stockfish_sha = hashlib.file_digest(handle, "sha256").hexdigest()
    return {
        **codec.rules(torre),
        "generation_sha256": codec.digest(
            (torre / "torre" / "games" / "importer.py").read_bytes()
            + (torre / "torre" / "analysis" / "engine_service.py").read_bytes()
        ).hex(),
        "profile": PROFILE,
        "stockfish_sha256": stockfish_sha,
        "threads": 1,
        "hash_mib": 64,
    }


def command(process, text, final):
    print(text, file=process.stdin, flush=True)
    for line in process.stdout:
        if line.startswith(final):
            return
        yield line.rstrip()
    raise RuntimeError("Unexpected end of engine output")


@contextmanager
def stockfish(path):
    with subprocess.Popen(
        [str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf8",
        errors="replace",
    ) as process:
        try:
            intro = list(command(process, "uci", "uciok"))
            name = next(line[8:] for line in intro if line.startswith("id name "))
            if not name.startswith("Stockfish"):
                raise ValueError("This experiment requires Stockfish")
            setup = "\n".join(
                (
                    "setoption name Threads value 1",
                    "setoption name Hash value 64",
                    "setoption name MultiPV value 2",
                    "isready",
                )
            )
            list(command(process, setup, "readyok"))
            print(name, flush=True)
            yield process
        finally:
            if process.poll() is None:
                print("quit", file=process.stdin, flush=True)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


def search(process, board):
    from torre.analysis import engine_service

    if board.outcome(claim_draw=True):
        return {"lines": [], "best": None}
    moves = " ".join(m.uci() for m in board.move_stack)
    request = f"position startpos moves {moves}\ngo depth {DEPTH}"
    rows = {}
    for line in command(process, request, "bestmove"):
        if line.startswith("info ") and " score " in line and " pv " in line:
            info = chess.engine._parse_uci_info(line[5:], board)
            rows[info["multipv"]] = info
    if set(rows) != set(range(1, min(board.legal_moves.count(), 2) + 1)):
        raise ValueError("Missing engine line")
    return engine_service.format_lines(board, [rows[i] for i in sorted(rows)])


def sample(folder, *, alternate=False, players=SAMPLE):
    from torre.games.importer import pgn_games

    records = []
    for player in players:
        with (folder / (player + ".pgn")).open(encoding="latin-1") as source:
            game = chess.pgn.read_game(source)
        if (
            not game
            or game.errors
            or type(game.board()) is not chess.Board
            or game.board().chess960
            or game.board().fen() != chess.STARTING_FEN
            or not game.next()
        ):
            raise ValueError(f"Expected a standard game in {player}.pgn")
        side = "Black" if alternate and len(records) % 2 else "White"
        rows, failures = pgn_games(str(game), {game.headers[side].lower()})
        if failures or len(rows) != 1:
            raise ValueError(f"Torre could not import {player}.pgn")
        records.append(rows[0])
    return records


def restore(blob, records, environment):
    stream = io.BytesIO(blob)
    header = (
        MAGIC + len(records).to_bytes(4, "big") + codec.compact(environment) + b"\n"
    )
    if codec.read(stream, len(header)) != header:
        raise ValueError("Environment or version mismatch")
    pairs = [codec.decode_record(stream, rec) for rec in records]
    if stream.read(1):
        raise ValueError("Trailing bytes")
    return pairs


def report(label, blob):
    gz = gzip.compress(blob, compresslevel=6, mtime=0)
    xz = lzma.compress(blob, preset=6)
    if gzip.decompress(gz) != blob or lzma.decompress(xz) != blob:
        raise RuntimeError("Compression round-trip failed")
    print(f"{label:<21} {len(blob):>10,} {len(gz):>10,} {len(xz):>10,}")


def benchmark(torre, executable, folder):
    from torre.analysis import analyze, novelty
    from torre.analysis.game_moves import parse_game
    from torre.games import masters

    records = sample(folder)
    env = provenance(torre, executable)
    print(codec.compact(env).decode("ascii"))
    original = []
    payload = bytearray(
        MAGIC + len(records).to_bytes(4, "big") + codec.compact(env) + b"\n"
    )
    plies = 0
    search_time = 0
    with (
        stockfish(executable) as engine,
        patch.object(masters, "_folders", lambda: [folder]),
    ):
        for rec in records:
            t = time.perf_counter()
            positions = [search(engine, board) for board in codec.positions_for(rec)]
            search_time += time.perf_counter() - t
            parsed = parse_game(rec)
            novel = novelty.novel_ply(parsed["board"], parsed["moves"])
            grades = analyze.analyze_game(
                None, rec, DEPTH, positions=positions, profile=PROFILE
            )
            plies += len(positions) - 1
            original.append(codec.json_pair(grades, positions))
            payload.extend(codec.encode_record(rec, grades, positions, novel))
            print(f"Game {len(original)}  {len(positions) - 1} plies", flush=True)

    t = time.perf_counter()
    rebuilt = restore(payload, records, env)
    restore_time = time.perf_counter() - t
    if rebuilt != original:
        raise RuntimeError("JSON mismatch")
    for broken in [
        payload[:-1],
        payload + b"!",
        payload[:-1] + bytes([payload[-1] ^ 1]),
    ]:
        try:
            restore(broken, records, env)
        except ValueError:
            continue
        raise RuntimeError("Failed to detect corruption")

    print(f"Exact reconstruction of {len(records)} games, {plies} plies")
    print(f"Engine pass {search_time:.2f}s, restore {restore_time:.2f}s")
    games = b"".join((json.dumps(rec) + "\n").encode("ascii") for rec in records)
    grades = b"".join(pair[0] for pair in original)
    reviews = b"".join(pair[1] for pair in original)
    print(f"{'bytes':<21} {'raw':>10} {'gzip-6':>10} {'xz-6':>10}")
    report("source rows", games)
    report("analysis.jsonl", grades)
    report("review lines", reviews)
    report("both", grades + reviews)
    report("evidence", bytes(payload))
    report("games + both", games + grades + reviews)
    report("games + evidence", games + payload)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--torre", type=Path, required=True, help="Local Torre source checkout"
    )
    parser.add_argument(
        "--stockfish", type=Path, required=True, help="Local Stockfish executable"
    )
    parser.add_argument(
        "--pgn-dir",
        type=Path,
        help="Folder with master PGNs, defaults to Torre/data/masters/pgn",
    )
    args = parser.parse_args()
    root = args.torre.resolve()
    sys.path.insert(0, str(root))
    benchmark(
        root,
        args.stockfish.resolve(),
        args.pgn_dir or root / "data" / "masters" / "pgn",
    )
