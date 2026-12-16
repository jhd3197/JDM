import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import indexed
import jdm
from test_jdm import TRACE


def regular(i, moves):
    tags = [
        b"Demo",
        b"?",
        b"2026.12.16",
        str(i).encode(),
        b"One",
        b"Two",
        b"*",
        b"2500",
        b"2400",
    ]
    if i % 3:
        tags.append(b"C15")
    return jdm.pgn_record(tags, moves, 3)


class IndexedTest(unittest.TestCase):
    def test_mixed(self):
        records = [regular(i, m) for i, m in enumerate(TRACE)]
        extras = [
            b'[Event "Clock"]\n\n1. e4 { [%clk 0:08:21] } e5 2. Nf3 *\n\n',
            b'[Event "Tree"]\n\n1. e4 (1. d4) e5 *\n\n',
            b'[Event "960"]\n[Variant "Chess960"]\n\n1. c4 *\n',
        ]
        files = {
            "one.pgn": b"".join(records),
            "two.pgn": b"".join(extras),
            "empty.pgn": b"",
        }
        data = indexed.pack(files, 4)
        self.assertEqual(jdm.unpack(data), files)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "games.jdm"
            path.write_bytes(data)
            with indexed.Archive(path) as reader:
                with patch.object(
                    indexed.Archive, "unpack", side_effect=AssertionError
                ):
                    for name, rows in [("two.pgn", extras), ("one.pgn", records)]:
                        for i, expected in enumerate(rows):
                            self.assertEqual(reader.get(name, i + 1), expected)
                self.assertEqual(reader.read_pages, 2)
                for args in [
                    ("one.pgn", 0),
                    ("one.pgn", len(records) + 1),
                    ("empty.pgn", 1),
                    ("x.pgn", 1),
                ]:
                    with self.assertRaises(ValueError):
                        reader.get(*args)
            self.assertIsNone(reader.worker)

    def test_opaque(self):
        files = {
            "opaque.pgn": b'\xef\xbb\xbf[Event "One"]\n\n1. e4 *\n\n[Event "Two"]\n\n*\n'
        }
        data = indexed.pack(files)
        with indexed.Archive(data) as reader:
            self.assertEqual(
                reader.get("opaque.pgn", 1),
                files["opaque.pgn"].split(b'[Event "Two"]')[0],
            )
            self.assertIsNone(reader.worker)
            self.assertEqual(reader.unpack(), files)
        self.assertEqual(jdm.unpack(indexed.pack({"none.pgn": b""})), {"none.pgn": b""})

    def test_boundaries(self):
        # More than one header page, more than one move page, and an
        # incomplete last block. Noncanonical rows use the literal SAN path.
        records = [regular(i, f"spelling{i % 1100}".encode()) for i in range(2079)]
        files = {"A.pgn": b"".join(records)}
        data = indexed.pack(files)
        with indexed.Archive(data, cache=0) as a:
            self.assertEqual(a.first_move, 2)
            self.assertEqual(len(a.pages), 4)
            for i in (0, 15, 16, 1023, 1024, 1099, 1100, 2047, 2048, 2078):
                self.assertEqual(a.get("A.pgn", i + 1), records[i])
            self.assertEqual(a.unpack(), files)

    def test_corruption(self):
        data = indexed.pack({"a.pgn": regular(1, TRACE[0])})
        for modified in [
            data[:-1],
            data + b"!",
            data[:40] + bytes([data[40] ^ 1]) + data[41:],
        ]:
            with self.assertRaises(ValueError):
                indexed.Archive(modified)
        with indexed.Archive(data) as a:
            pages = a.pages
        for at, _, _ in pages:
            damaged = data[:at] + bytes([data[at] ^ 1]) + data[at + 1 :]
            with indexed.Archive(damaged) as a:
                with self.assertRaisesRegex(ValueError, "damaged archive page"):
                    a.get("a.pgn", 1)
