# tests/test_bench_io.py
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench.io import (BenchError, gz_bytes, parse_tsv, read_content,
                      sha256_bytes, staged_dir, tsv_bytes)


class GzTest(unittest.TestCase):
    def test_gzip_is_deterministic_and_round_trips(self):
        data = b"a\tb\n1\t2\n"
        self.assertEqual(gz_bytes(data), gz_bytes(data))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.tsv.gz"
            p.write_bytes(gz_bytes(data))
            self.assertEqual(read_content(p), data)

    def test_read_content_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.tsv"
            p.write_bytes(b"hi")
            self.assertEqual(read_content(p), b"hi")

    def test_sha256(self):
        self.assertEqual(sha256_bytes(b"")[:8], "e3b0c442")


class TsvTest(unittest.TestCase):
    def test_round_trip(self):
        data = tsv_bytes(["a", "b"], [{"a": "1", "b": "2", "extra": "x"}])
        self.assertEqual(data, b"a\tb\n1\t2\n")
        self.assertEqual(parse_tsv(data), (["a", "b"], [{"a": "1", "b": "2"}]))


class StagedDirTest(unittest.TestCase):
    def test_success_moves_into_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with staged_dir(final) as work:
                (work / "f").write_text("x")
            self.assertEqual((final / "f").read_text(), "x")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["out"])

    def test_failure_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with self.assertRaises(RuntimeError):
                with staged_dir(final) as work:
                    (work / "f").write_text("x")
                    raise RuntimeError("boom")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_refuses_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            final.mkdir()
            with self.assertRaises(BenchError):
                with staged_dir(final):
                    pass


if __name__ == "__main__":
    unittest.main()
