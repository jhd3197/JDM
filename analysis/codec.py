"""Torre scoring v5 evidence shared by the indexed and sequential formats.

Run regrading in a dedicated worker because preserving prior opening labels
temporarily replaces two module hooks. No Stockfish binary is needed here.
"""

import hashlib
import json
import struct
import sys
from unittest.mock import patch

import chess
import chess.pgn


DEPTH = 12
PROFILE = f"depth-{DEPTH}-pv2"


def compact(value):
    return json.dumps(value, separators=(",", ":")).encode("ascii")


def digest(data):
    return hashlib.sha256(data).digest()


def read(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise ValueError("Truncated evidence")
    return data


def rules(torre):
    """Only the modules that rebuild reviews. PGN ingestion and Stockfish
    search have already run, and the archive stores their exact outputs."""
    from torre.analysis import analyze, review_cache

    modules = (
        "analyze",
        "scoring",
        "review_cache",
        "badges",
        "phases",
        "game_stats",
        "game_moves",
        "opening_book",
        "novelty",
    )
    rules = [torre / "torre" / "analysis" / (name + ".py") for name in modules]
    rules.append(torre / "torre" / "paths.py")
    rules.append(torre / "torre" / "content" / "grading.json")
    return {
        "python": sys.version.split()[0],
        "chess": chess.__version__,
        "rules_sha256": digest(b"".join(digest(p.read_bytes()) for p in rules)).hex(),
        "scoring": analyze.SCORING_VERSION,
        "review": review_cache.VERSION,
    }


def positions_for(rec):
    from torre.analysis.game_moves import parse_game

    parsed = parse_game(rec)
    board = parsed["board"]
    yield board
    for move in parsed["moves"]:
        board.push(move)
        yield board


def json_pair(grades, positions):
    from torre.analysis import review_cache

    key = review_cache.search_key(grades["game_sha256"], grades["engine_profile"])
    checksum = review_cache.digest([key, positions])
    return (
        (json.dumps(grades) + "\n").encode("ascii"),
        compact({"positions": positions, "checksum": checksum}),
    )


def choices(board):
    return sorted(m.uci() for m in board.legal_moves)


def encode_record(rec, grades, positions, novel):
    """One game. Legal indices refer to the actual position at each PV step."""
    payload = bytearray(digest(compact(rec)))
    payload.extend(struct.pack(">H", novel or 0))
    flags = grades["move_grades"]
    bits = sum(int(g["book"]) << i for i, g in enumerate(flags))
    payload.extend(bits.to_bytes((len(flags) + 7) // 8, "little"))
    for board, position in zip(positions_for(rec), positions, strict=True):
        payload.append(len(position["lines"]))
        for line in position["lines"]:
            pv = board.copy(stack=False)
            mate = line["mate"]
            if mate is not None and not -127 <= mate <= 127:
                raise ValueError("Mate distance outside test format")
            payload.extend(
                struct.pack(
                    ">hbBB",
                    line["cp"],
                    mate if mate is not None else -128,
                    line["depth"],
                    len(line["uci"]),
                )
            )
            for uci in line["uci"]:
                payload.append(choices(pv).index(uci))
                pv.push_uci(uci)
    payload.extend(digest(b"".join(json_pair(grades, positions))))
    return payload


def decode_record(stream, rec, *, profile=PROFILE):
    from torre.analysis import analyze, novelty, opening_book
    from torre.analysis.game_moves import parse_game

    if read(stream, 32) != digest(compact(rec)):
        raise ValueError("Game data or ordering changed")
    novel = int.from_bytes(read(stream, 2), "big") or None
    n = len(parse_game(rec)["moves"])
    bits = int.from_bytes(read(stream, (n + 7) // 8), "little")
    if bits >> n or (novel is not None and novel > n):
        raise ValueError("Invalid opening data")
    positions = []
    for board in positions_for(rec):
        lines = []
        count = read(stream, 1)[0]
        if count > 2:
            raise ValueError("Unexpected line count")
        for _ in range(count):
            cp, mate, depth, length = struct.unpack(">hbBB", read(stream, 5))
            if not 1 <= length <= 7:
                raise ValueError("Unexpected PV length")
            uci, san = [], []
            pv = board.copy(stack=False)
            for index in read(stream, length):
                legal = choices(pv)
                if index >= len(legal):
                    raise ValueError("Illegal PV index")
                uci.append(legal[index])
                san.append(pv.san_and_push(chess.Move.from_uci(uci[-1])))
            lines.append(
                dict(
                    cp=cp,
                    mate=None if mate == -128 else mate,
                    moves=san,
                    uci=uci,
                    depth=depth,
                )
            )
        positions.append(dict(lines=lines, best=lines[0]["uci"][0] if lines else None))

    def was_book(board, move):
        return bool(bits & (1 << board.ply()))

    # The original game's novelty and opening labels survive book updates.
    with (
        patch.object(novelty, "novel_ply", lambda board, moves: novel),
        patch.object(opening_book, "is_book_move", was_book),
    ):
        grades = analyze.analyze_game(
            None, rec, DEPTH, positions=positions, profile=profile
        )
    pair = json_pair(grades, positions)
    if read(stream, 32) != digest(b"".join(pair)):
        raise ValueError("Restored Torre records differ from originals")
    return pair
