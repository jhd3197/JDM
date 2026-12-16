"""Run with python -B -m unittest after cargo build --release --locked."""

from pathlib import Path
import base64
import importlib.util
import json
import tempfile
import unittest
import jdm

TRACE = [
    b"e4 e5 Nf3 Nc6 Bb5 a6 Ba4 Nf6 O-O",
    b"e4 e5 Nf3 Nc6 Bc4 Bc5",
    b"e4 a6 e5 d5 exd6",
    b"f3 e5 g4 Qh4+",
    b"invalid SAN",
    b"e4 e5 Nf3 Nc6 Bc4 Bc5",
    b"a4 h5 a5 h4 a6 h3 axb7 hxg2 bxa8=N",
    b"",
]


class ArchiveTest(unittest.TestCase):
    def test_frozen_stream(self):
        for name in ("fixture.b64", "fixture5.b64"):
            with self.subTest(name=name):
                data = base64.b64decode(Path(__file__).with_name(name).read_bytes())
                self.assertEqual(jdm.unpack_moves(data), TRACE)

    @unittest.skipUnless(
        importlib.util.find_spec("chess"), "optional legacy JDM1 codec"
    )
    def test_legacy_stream(self):
        import chess
        import legacy_jdm1

        raw = bytes.fromhex("4a444d310005585e778063b7be2a")
        line = ["e2e4", "a7a6", "e4e5", "d7d5", "e5d6"]
        self.assertEqual(legacy_jdm1.decode(chess.Board(), raw), line)
        self.assertEqual(legacy_jdm1.encode(chess.Board(), line), raw)

    def test_browser_fixture(self):
        fixture = json.loads(
            (Path(__file__).parent / "web" / "fixture.json").read_bytes()
        )
        files = {
            name: b"".join(map(base64.b64decode, rows))
            for name, rows in fixture["expected"].items()
        }
        self.assertEqual(jdm.unpack(base64.b64decode(fixture["archive"])), files)

    def test_move_stream(self):
        data = jdm.pack_moves(TRACE)
        self.assertEqual(jdm.unpack_moves(data), TRACE)
        for broken in [data[:-1], data + b"!", data[:12] + b"xx" + data[14:]]:
            with self.assertRaises(ValueError):
                jdm.unpack_moves(broken)
        self.assertEqual(
            jdm.native("v1", TRACE[2]).hex(), "4a444d310005585e778063b7be2a"
        )

    def test_preserve_whole_files(self):
        rows = []
        for i in range(600):
            tags = [
                b"Test",
                b"?",
                b"2026.01.01",
                str(i).encode(),
                b"One",
                b"Two",
                b"1-0",
                b"",
                b"",
            ]
            if i % 2:
                tags.append(b"C01")
            rows.append(jdm.pgn_record(tags, TRACE[i % 3], 3))
        timed = b'[Event "Clock"]' + b"\n\n1. e4 { [%clk 0:08:21] } e5 2. Nf3 *\n\n"
        varied = b'[Event "Annotated"]\n\n1. e4 (1. d4) e5 *\n'
        cases = {
            "Master.pgn": b"".join(rows),
            "Test.PGN": timed + varied,
            "empty.pgn": b"",
        }
        saved, lines, moves = jdm.pack(cases)
        self.assertEqual(saved[:4], b"JDP2")
        self.assertEqual(lines[-2:], [b"e4 e5 Nf3", b"e4 e5"])
        self.assertEqual(jdm.unpack_moves(moves), lines)
        self.assertEqual(jdm.unpack(saved), cases)
        with self.assertRaises(ValueError):
            jdm.unpack(saved[:-1])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "restore"
            jdm.save(jdm.unpack(saved), folder)
            self.assertEqual(jdm.load_files(folder), cases)
            with self.assertRaises(FileExistsError):
                jdm.save(cases, folder)

    def test_nested_variations_and_glyphs(self):
        game = b'[Event "Review"]\n\n1.e4!$2 (1. d4 {) text} d5 (1... Nf6)) e5?! ; (ignored\n2.Nf3 *'
        line, template = jdm.template(game)
        self.assertEqual(line, b"e4 e5 Nf3")
        self.assertEqual(jdm.fill_template(template, line), game)
        self.assertIsNone(jdm.template(game + b"("))
        self.assertIsNone(jdm.template(game + b"}"))

    def test_dense_and_default_compatibility(self):
        payload = jdm.pack_moves(TRACE, dense=True)
        self.assertEqual(payload[:4], b"JDM5")
        self.assertEqual(jdm.unpack_moves(payload), TRACE)
        self.assertEqual(jdm.unpack_moves(jdm.pack_moves(TRACE)), TRACE)

    def test_passthrough(self):
        files = {"custom.pgn": b'[Event "Demo"]\n[Variant "Chess960"]\n\n1. e4 *\n\xff'}
        data, _, moves = jdm.pack(files)
        self.assertEqual(data[:4], b"JDX2")
        self.assertIsNone(moves)
        self.assertEqual(jdm.unpack(data), files)

    def test_names(self):
        for names in [
            ["x.pgn", "X.pgn"],
            ["../game.pgn"],
            ["CON.pgn"],
            ["file.txt"],
            ["Z:\\game.pgn"],
        ]:
            with self.assertRaises(ValueError):
                jdm.validate_names(names)

    def test_stripes(self):
        for n in range(16):
            for stride in [3, 4]:
                self.assertEqual(
                    jdm.untranspose(jdm.transpose(bytes(range(n)), stride), stride),
                    bytes(range(n)),
                )


if __name__ == "__main__":
    unittest.main()
