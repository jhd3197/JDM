"""JDE2 framing and optional replay checks. No Stockfish process required."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from analysis import evidence as jde


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.grade = {
            "id": "demo",
            "engine_version": 1,
            "engine_profile": "depth-12-pv2",
            "game_sha256": "a" * 64,
        }
        self.name = jde.review_path(self.grade)
        self.old = b'{"id":"demo","scoring_version":1}\r\n'
        self.new = jde.compact(self.grade) + b"\n"
        self.files = {
            jde.ANALYSIS: self.old + b"\n" + self.new + b"invalid row",
            self.name: b'{"positions":[]}',
            "review-lines/" + ("f" * 64) + ".json": b"unreferenced",
        }

    def test_portable(self):
        with patch.object(jde, "Replay", side_effect=AssertionError):
            data = jde.pack(self.files, torre="not-used", mode="portable")
            with jde.Evidence(data) as archive:
                self.assertEqual(
                    archive.summary, {"compact": 0, "literal": 4, "orphan": 1}
                )
                self.assertEqual(archive.restore(), self.files)
                self.assertEqual(archive.get("demo"), (self.new, self.files[self.name]))
                with self.assertRaises(KeyError):
                    archive.get("not found")
        with self.assertRaisesRegex(ValueError, "row 1"):
            jde.pack(self.files, mode="strict")

    def test_fallback_preserves_order_and_empty_files(self):
        for files in [
            {},
            {jde.ANALYSIS: b""},
            {self.name: b""},
            {jde.ANALYSIS: self.new * 2, self.name: b""},
            {jde.ANALYSIS: b'{"id":1}\n\n{"id":1}\xff'},
            self.files,
        ]:
            with jde.Evidence(jde.pack(files)) as archive:
                self.assertEqual(archive.restore(), files)

    def test_corruption_and_versions(self):
        data = jde.pack(self.files)
        for broken in (
            data[:-1],
            data + b"!",
            b"JDE1" + data[4:],
            data[:40] + bytes([data[40] ^ 1]) + data[41:],
        ):
            with self.assertRaises(ValueError):
                jde.Evidence(broken)
        with jde.Evidence(data[:-1] + bytes([data[-1] ^ 1])) as archive:
            # The last frame is unrelated. A single lookup does not read it.
            self.assertEqual(archive.get("demo"), (self.new, self.files[self.name]))
            with self.assertRaisesRegex(ValueError, "damaged evidence frame"):
                archive.restore()

    def test_paths(self):
        for key in (
            "../outside",
            "review-lines/../outside",
            "review-lines/a.json",
            "review-lines/" + ("x" * 64) + ".json",
        ):
            with self.assertRaises(ValueError):
                jde.pack({key: b""})
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "output"
            jde.write_files(folder, self.files)
            self.assertEqual(jde.read_files(folder), self.files)
            with self.assertRaises(FileExistsError):
                jde.write_files(folder, self.files)


@unittest.skipUnless(
    os.environ.get("JDM_TEST_TORRE"), "Set JDM_TEST_TORRE to a trusted Torre checkout"
)
class TorreReplayTests(unittest.TestCase):
    """Synthetic legal PVs isolate the archive tests from engine variability."""

    @classmethod
    def setUpClass(cls):
        import sys

        cls.root = Path(os.environ["JDM_TEST_TORRE"]).resolve()
        sys.path.insert(0, str(cls.root))
        cls.addClassCleanup(sys.path.remove, str(cls.root))
        from analysis import codec
        from torre.analysis import analyze, novelty

        cls.game = {
            "id": "demo",
            "user_color": "black",
            "moves": ["e2e4", "e7e5", "g1f3", "b8c6"],
        }
        cls.positions = []
        for board in codec.positions_for(cls.game):
            lines = []
            for i, m in enumerate(list(board.legal_moves)[:2]):
                lines.append(
                    dict(
                        cp=100 - i,
                        mate=None,
                        moves=[board.san(m)],
                        uci=[m.uci()],
                        depth=12,
                    )
                )
            cls.positions.append(dict(lines=lines, best=lines[0]["uci"][0]))
        cls.cases = []
        for profile in ("depth-12-pv2", "review-150ms"):
            with patch.object(novelty, "novel_ply", return_value=2):
                grades = analyze.analyze_game(
                    None, cls.game, 12, positions=cls.positions, profile=profile
                )
            row, review = codec.json_pair(grades, cls.positions)
            cls.cases.append((row, jde.review_path(grades), review))

    def test_replay_without_engine(self):
        for row, name, review in self.cases:
            for eol in (b"\r\n", b"\n", b""):
                files = {jde.ANALYSIS: row[:-1] + eol, name: review}
                data = jde.pack(files, [self.game], torre=self.root, mode="strict")
                with jde.Evidence(data, [self.game], torre=self.root) as archive:
                    self.assertEqual(archive.restore(), files)
                    self.assertEqual(archive.summary["compact"], 1)
                    self.assertEqual(archive.get("demo"), (files[jde.ANALYSIS], review))

    def test_changed_source_or_runtime(self):
        row, name, review = self.cases[0]
        data = jde.pack(
            {jde.ANALYSIS: row, name: review},
            [self.game],
            torre=self.root,
            mode="strict",
        )
        with jde.Evidence(data) as archive:
            with self.assertRaisesRegex(ValueError, "missing source"):
                archive.restore()
        changed = {**self.game, "user_color": "white"}
        with jde.Evidence(data, [changed], torre=self.root) as archive:
            with self.assertRaisesRegex(ValueError, "source game changed"):
                archive.restore()
        with jde.Evidence(data, [self.game], torre=self.root) as archive:
            archive.rules["scoring"] += 1
            with self.assertRaisesRegex(ValueError, "incompatible"):
                archive.restore()

    def test_auto_preserves_unknown_fields(self):
        row, name, review = self.cases[0]
        changed = json.loads(row)
        changed["extra"] = True
        files = {jde.ANALYSIS: row + jde.compact(changed), name: review}
        data = jde.pack(files, [self.game], torre=self.root)
        with jde.Evidence(data, [self.game], torre=self.root) as archive:
            self.assertEqual(archive.summary, {"compact": 1, "literal": 1, "orphan": 0})
            self.assertEqual(archive.restore(), files)
