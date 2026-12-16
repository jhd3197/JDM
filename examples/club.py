"""Make the fictional PGNs shown in the Torre import example."""

from pathlib import Path


OPENINGS = [
    "1. e4 e5 2. Nf3 Nc6 3. Bc4 Bc5 4. O-O *",
    "1. d4 d5 2. c4 e6 3. Nc3 Nf6 4. Bg5 *",
    "1. c4 Nf6 2. Nc3 g6 3. g3 Bg7 4. Bg2 *",
]


def write_games(path, count):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        for i in range(count):
            out.write(
                f'[Event "{path.stem}"]\n'
                '[Site "?"]\n'
                f'[Date "2026.01.{i % 28 + 1:02d}"]\n'
                f'[Round "{i + 1}"]\n'
                f'[White "White {i + 1}"]\n'
                f'[Black "Black {i + 1}"]\n'
                '[Result "*"]\n\n'
                f"{OPENINGS[i % len(OPENINGS)]}\n\n"
            )


if __name__ == "__main__":
    folder = Path("club-games")
    folder.mkdir()
    write_games(folder / "Club League.pgn", 64)
    write_games(folder / "Weekend Blitz.pgn", 48)
