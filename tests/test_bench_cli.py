# tests/test_bench_cli.py
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.cli import main


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.cfg = str(make_source(self.src))
        self.results = str(Path(self.tmp.name) / "results")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = main(["--results-root", self.results, *args])
        return code, err.getvalue()

    def test_dataset_add_save_rescore_check(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.assertEqual(self.run_cli("dataset-add", "--dataset", "toy", *common)[0], 0)
        self.assertEqual(self.run_cli("save", "--dataset", "toy", "--caller", "toycaller",
                                      "--version", "1.0", "--clean", *common)[0], 0)
        self.assertEqual(self.run_cli("rescore", "--check")[0], 0)
        p = Path(self.results) / "bundles/toy/toycaller/1.0/scores/precision.tsv"
        p.write_text("stale\n")
        code, err = self.run_cli("rescore", "--check")
        self.assertEqual(code, 1)
        self.assertIn("toy/toycaller/1.0", err)
        self.assertEqual(self.run_cli("rescore")[0], 0)
        self.assertEqual(self.run_cli("rescore", "--check")[0], 0)

    def test_clean_and_dirty_are_exclusive(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            main(["save", "--dataset", "toy", "--caller", "toycaller", "--clean", "--dirty"])

    def test_dirty_flag_marks_bundle_dirty(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.assertEqual(self.run_cli("save", "--dataset", "toy", "--caller", "toycaller",
                                      "--version", "1.0", "--dirty", *common)[0], 0)
        self.assertTrue((Path(self.results) / "bundles/toy/toycaller/1.0-dirty").is_dir())

    def test_dry_run_writes_nothing(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.assertEqual(self.run_cli("save", "--dataset", "toy", "--caller", "toycaller",
                                      "--version", "1.0", "--clean", "--dry-run", *common)[0], 0)
        self.assertFalse((Path(self.results) / "bundles").exists())

    def test_missing_config_is_an_error(self):
        code, err = self.run_cli("dataset-add", "--dataset", "toy",
                                 "--config", str(self.src / "absent.toml"))
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)
        self.assertIn("absent.toml", err)

    def test_bad_toml_is_an_error(self):
        bad = self.src / "bad.toml"
        bad.write_text("[datasets\n")
        code, err = self.run_cli("dataset-add", "--dataset", "toy", "--config", str(bad))
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)
        self.assertIn("bad.toml", err)

    def test_refusal_prints_error_and_exits_1(self):
        code, err = self.run_cli("save", "--config", self.cfg, "--source-root", str(self.src),
                                 "--dataset", "toy", "--caller", "toycaller", "--version", "1")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: dataset 'toy' is not registered", err)

    def test_save_warns_when_config_scoring_differs(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        other = Path(self.cfg).with_name("window25.toml")
        other.write_text(Path(self.cfg).read_text().replace("match_window = 10",
                                                            "match_window = 25"))
        code, err = self.run_cli("save", "--dataset", "toy", "--caller", "toycaller",
                                 "--version", "1.0", "--clean", "--config", str(other),
                                 "--source-root", str(self.src))
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING: ", err)
        self.assertIn("match_window", err)


if __name__ == "__main__":
    unittest.main()
