"""Private JDE2 replay worker. Only trust a Torre root supplied by the caller.

Torre discovers novelty and opening labels from the current collection. Replaying
saved labels temporarily replaces these hooks, so keep this process isolated.
"""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import re
import struct
import sys


def encode(rec, raw, cache):
    from torre.analysis import analyze, review_cache
    from torre.analysis.game_moves import parse_game

    grades = json.loads(raw)
    positions = json.loads(cache)["positions"]
    parsed = parse_game(rec)
    if (
        not parsed
        or parsed["board"].fen() != codec.chess.STARTING_FEN
        or type(parsed["board"]) is not codec.chess.Board
        or parsed["board"].chess960
        or not 1 <= len(parsed["moves"]) <= 4096
        or grades.get("scoring_version") != analyze.SCORING_VERSION
        or grades.get("engine_version") != review_cache.VERSION
    ):
        raise ValueError("unsupported game or scoring version")
    profile = grades["engine_profile"]
    if not re.fullmatch(r"depth-[1-9][0-9]{0,2}-pv2|review-150ms", profile):
        raise ValueError("unsupported review profile")
    flags = grades["move_grades"]
    if len(flags) != len(parsed["moves"]) or len(positions) != len(flags) + 1:
        raise ValueError("position count mismatch")
    novel = next((i + 1 for i, g in enumerate(flags) if g.get("novel")), None)
    encoded = codec.encode_record(rec, grades, positions, novel)
    # Preserve exact CRLF, LF or no final newline. Reject incompatible output.
    ending = b"\r\n" if raw.endswith(b"\r\n") else b"\n" if raw.endswith(b"\n") else b""
    if decode(rec, profile, ending, encoded) != (raw, cache):
        raise ValueError("replay differs")
    return {"profile": profile, "eol": ending.decode(), "data": b64(encoded)}


def decode(rec, profile, ending, data):
    stream = io.BytesIO(data)
    row, cache = codec.decode_record(stream, rec, profile=profile)
    if stream.read(1):
        raise ValueError("trailing evidence")
    return row[:-1] + ending, cache


def b64(data):
    return base64.b64encode(data).decode("ascii")


def unb64(data):
    return base64.b64decode(data, validate=True)


def dispatch(message):
    if message["op"] == "encode":
        return encode(message["record"], unb64(message["row"]), unb64(message["cache"]))
    if message["op"] == "decode":
        row, cache = decode(
            message["record"],
            message["profile"],
            message["eol"].encode(),
            unb64(message["data"]),
        )
        return {"row": b64(row), "cache": b64(cache)}
    raise ValueError("unexpected replay request")


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    if not (root / "torre" / "analysis" / "analyze.py").is_file():
        sys.exit("A trusted Torre checkout is required for replay")
    sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(root)]
    from analysis import codec

    print(json.dumps(codec.rules(root)), flush=True)
    for line in sys.stdin:
        try:
            result = dispatch(json.loads(line))
        except (
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
            IndexError,
            OverflowError,
            struct.error,
            AssertionError,
        ) as exc:
            # No record contents travel in logs or diagnostics.
            result = {"error": type(exc).__name__}
        print(json.dumps(result), flush=True)
