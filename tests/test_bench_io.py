# tests/test_bench_io.py
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench.io import (BenchError, gz_bytes, json_bytes, parse_tsv, read_content,
                      sha256_bytes, staged_dir, tsv_bytes, write_files)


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

    def test_result_mode_follows_umask(self):
        umask = os.umask(0)
        os.umask(umask)
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with staged_dir(final):
                pass
            self.assertEqual(final.stat().st_mode & 0o777, 0o777 & ~umask)

    def test_refuses_target_created_during_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with self.assertRaises(BenchError):
                with staged_dir(final):
                    final.mkdir()  # a concurrent writer wins the race
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["out"])
            self.assertEqual(list(final.iterdir()), [])

    def test_rename_failure_is_bench_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with mock.patch("bench.io.os.rename", side_effect=OSError("exists")):
                with self.assertRaises(BenchError):
                    with staged_dir(final):
                        pass
            self.assertEqual(list(Path(tmp).iterdir()), [])


class WriteFilesTest(unittest.TestCase):
    def test_writes_nested(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_files(tmp, {"a/b.txt": b"x"})
            self.assertEqual((Path(tmp) / "a" / "b.txt").read_bytes(), b"x")

    def test_rejects_unsafe_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            inner = Path(tmp) / "inner"
            inner.mkdir()
            for name in ("../x", "a/../../x", "/tmp/x", ""):
                with self.assertRaises(BenchError, msg=name):
                    write_files(inner, {name: b"x"})
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["inner"])
            self.assertEqual(list(inner.iterdir()), [])


class JsonTest(unittest.TestCase):
    def test_sorted_and_newline(self):
        self.assertEqual(json.loads(json_bytes({"b": 1, "a": 2})), {"a": 2, "b": 1})
        self.assertTrue(json_bytes({}).endswith(b"\n"))

    def test_rejects_nan(self):
        with self.assertRaises(ValueError):
            json_bytes({"x": float("nan")})


if __name__ == "__main__":
    unittest.main()
