"""Just Decode Moves v0.1 (JDM1) experiment. Run with Python 3.11 and python-chess.

    python legacy_jdm1.py ./games

Read-only benchmark. Each binary record holds ONE main line. The caller
supplies the starting board (including variant), and keeps all metadata,
results, clocks, comments and variations separately. Keep original PGNs.

Layout: JDM1, uint16 ply count, packed indices, uint32 CRC (big endian).
At each position sort legal moves by ASCII UCI (king-to-rook for Chess960).
Write the zero-based index using ceil(log2(number of legal moves)) bits,
MSB first. A forced move takes zero bits. Pad the last byte with zeroes.
CRC32 covers variant, starting Shredder-FEN with raw ep target, and moves,
separated by spaces. It checks accidental errors, not authenticity.
"""

import argparse
import gzip
from pathlib import Path
from zlib import crc32

import chess
import chess.pgn


def _choices(board):
    return sorted(m.uci() for m in board.legal_moves)


def _checksum(start, moves):
    variant = "960" if start.chess960 else "standard"
    line = " ".join([variant, start.shredder_fen(en_passant="fen"), *moves])
    return crc32(line.encode("ascii")).to_bytes(4, "big")


def _board(start):
    if type(start) is not chess.Board or not start.is_valid():
        raise ValueError("Need a valid standard or Chess960 starting board")
    return start.copy(stack=False)


def encode(start, moves):
    board = _board(start)
    moves = list(moves)
    if len(moves) > 65535:
        raise ValueError("Too many plies")
    data = bytearray(b"JDM1" + len(moves).to_bytes(2, "big"))
    bits = pending = 0
    for uci in moves:
        choices = _choices(board)
        width = (len(choices) - 1).bit_length()
        bits = (bits << width) | choices.index(uci)
        pending += width
        while pending >= 8:
            pending -= 8
            data.append(bits >> pending)
            bits &= (1 << pending) - 1
        board.push(chess.Move.from_uci(uci))
    if pending:
        data.append(bits << (8 - pending))
    return bytes(data) + _checksum(start, moves)


def decode(start, data):
    if len(data) < 10 or data[:4] != b"JDM1":
        raise ValueError("Missing or unsupported JDM header")
    board = _board(start)
    moves = []
    offset = 6
    bits = pending = 0
    for _ in range(int.from_bytes(data[4:6], "big")):
        choices = _choices(board)
        width = (len(choices) - 1).bit_length()
        while pending < width:
            if offset >= len(data) - 4:
                raise ValueError("Truncated move data")
            bits = (bits << 8) | data[offset]
            pending += 8
            offset += 1
        pending -= width
        index = bits >> pending
        bits &= (1 << pending) - 1
        if index >= len(choices):
            raise ValueError("Illegal move index")
        moves.append(choices[index])
        board.push(chess.Move.from_uci(moves[-1]))
    if offset != len(data) - 4 or bits or data[-4:] != _checksum(start, moves):
        raise ValueError("Unexpected padding, wrong starting position or damaged data")
    return moves


def benchmark(folder, limit):
    files = sorted(folder.glob("*.pgn"))
    if not files or limit < 1:
        raise ValueError("Supply a folder of PGNs and a positive sample size")
    raw = zipped = headers = plies = count = skipped = 0
    rows = bytearray()
    packed = bytearray()
    for path in files:
        original = path.read_bytes()
        compressed = gzip.compress(original, compresslevel=6, mtime=0)
        if gzip.decompress(compressed) != original:
            raise RuntimeError("PGN round-trip failed")
        raw += len(original)
        zipped += len(compressed)
        headers += sum(line.startswith(b"[Event ") for line in original.splitlines())
        with path.open(encoding="latin-1") as stream:
            for _ in range(limit):
                game = chess.pgn.read_game(stream)
                if game is None:
                    break
                moves = [m.uci() for m in game.mainline_moves()]
                if game.errors or not moves:
                    skipped += 1
                    continue
                start = game.board()
                record = encode(start, moves)
                if decode(start, record) != moves:
                    raise RuntimeError("Move round-trip failed")
                packed.extend(record)
                rows.extend((" ".join(moves) + "\n").encode("ascii"))
                count += 1
                plies += len(moves)
    print(f"Whole archive: {len(files)} files, {headers:,} Event headers")
    print(f"PGN {raw:,} bytes, gzip per file {zipped:,} bytes")
    print(f"Sample: {count:,} main lines, {plies:,} plies, {skipped} skipped")
    for name, data in [("UCI lines", rows), ("JDM records", packed)]:
        gz = gzip.compress(data, compresslevel=6, mtime=0)
        print(f"{name}: {len(data):,} bytes, gzip as one batch {len(gz):,} bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--per-file", type=int, default=25)
    args = parser.parse_args()
    benchmark(args.folder, args.per_file)
