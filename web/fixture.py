"""Regenerate the synthetic portability fixture after building the native codec."""

import base64
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT.parent))

import indexed  # noqa: E402
import jdm  # noqa: E402


def classic(name, moves, style, eco=True):
    tags = [name, b"Test", b"2026.01.01", b"1", b"A", b"B", b"*", b"", b""]
    if eco:
        tags.append(b"C00")
    return jdm.pgn_record(tags, moves, style)


records = {
    "Mixed.pgn": [
        classic(b"Castle", b"e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O", 3),
        classic(b"En passant", b"e4 a6 e5 d5 exd6", 2, False),
        classic(b"Mate", b"f3 e5 g4 Qh4+", 3),
        classic(b"Earlier", b"e4 e5 Nf3 Nc6", 2),
        classic(b"Promotion", b"a4 h5 a5 h4 a6 h3 axb7 hxg2 bxa8=N", 3),
        classic(b"Literal", b"raw spelling", 2),
        classic(b"Duplicate", b"e4 a6 e5 d5 exd6", 3),
        b'[Event "Clocks"]\n\n1. e4 { [%clk 0:08:21] } e5 2. Nf3 *\n\n',
        b'[Event "960"]\n[Variant "Chess960"]\n\n1. c4 *\n\n',
        b'[Event "Variation"]\n\n1. e4 (1. d4) e5 *\n',
    ],
    "Opaque.pgn": [b'\xef\xbb\xbf[Event "Opaque"]\n\n1. e4 { \xff } *\n'],
    "Empty.pgn": [],
}


def b64(data):
    return base64.b64encode(data).decode("ascii")


data = indexed.pack({k: b"".join(v) for k, v in records.items()}, 4)
fixture = dict(
    archive=b64(data), expected={k: list(map(b64, v)) for k, v in records.items()}
)
(ROOT / "fixture.json").write_text(
    json.dumps(fixture, indent=2) + "\n", encoding="utf-8"
)
