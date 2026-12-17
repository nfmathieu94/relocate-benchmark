# tests/test_bench_cli.py
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench import cli
from bench import runs
from bench.cli import main

RUN = "2026-12-17-cli-test"


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.cfg = str(make_source(self.src))
        self.results = str(Path(self.tmp.name) / "results")
        # bench save needs a run record whose purpose is filled in
        runs.new_run(self.results, RUN, title="CLI test", created="t")
        md = Path(self.results) / "runs" / RUN / "run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "Exercise the CLI."))
        # keep lists are read from REPO_ROOT; the fixture source has callers/toycaller/keep.txt
        patcher = mock.patch.object(cli, "REPO_ROOT", self.src)
        patcher.start()
        self.addCleanup(patcher.stop)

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
        self.assertEqual(self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller",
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
            main(["save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller", "--clean", "--dirty"])

    def test_dirty_flag_marks_bundle_dirty(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.assertEqual(self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller",
                                      "--version", "1.0", "--dirty", *common)[0], 0)
        self.assertTrue((Path(self.results) / "bundles/toy/toycaller/1.0-dirty").is_dir())

    def test_save_reads_keep_list_from_repo_root(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        (self.src / "callers/toycaller/keep.txt").write_text("calls.normalized.tsv\n")
        repo = Path(self.tmp.name) / "repo"
        (repo / "callers/toycaller").mkdir(parents=True)
        (repo / "callers/toycaller/keep.txt").write_text("# nothing native\n")
        with mock.patch.object(cli, "REPO_ROOT", repo):
            code, err = self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller",
                                     "toycaller", "--version", "1.0", "--clean", *common)
        self.assertEqual(code, 0, err)
        bundle = Path(self.results) / "bundles/toy/toycaller/1.0"
        self.assertFalse((bundle / "native").exists())   # the source root's list is ignored
        m = json.loads((bundle / "manifest.json").read_text())
        self.assertEqual(m["provenance"]["native_sha256"],
                         {"cov5x_rep1": {}, "cov5x_rep2": {}})

    def test_dry_run_writes_nothing(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.assertEqual(self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller",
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
        code, err = self.run_cli("save", "--run", RUN, "--config", self.cfg, "--source-root", str(self.src),
                                 "--dataset", "toy", "--caller", "toycaller", "--version", "1")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: dataset 'toy' is not registered", err)

    def test_save_warns_when_config_scoring_differs(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        other = Path(self.cfg).with_name("window25.toml")
        other.write_text(Path(self.cfg).read_text().replace("match_window = 10",
                                                            "match_window = 25"))
        code, err = self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller",
                                 "--version", "1.0", "--clean", "--config", str(other),
                                 "--source-root", str(self.src))
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING: ", err)
        self.assertIn("match_window", err)

    # Task 4: provenance key, --caller-git-rev, --run-date, benchmark_dirty
    def saved_manifest(self, *extra, version="1.0"):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        code, err = self.run_cli("save", "--run", RUN, "--dataset", "toy", "--caller", "toycaller",
                                 "--version", version, "--clean", *common, *extra)
        self.assertEqual(code, 0, err)
        path = Path(self.results) / f"bundles/toy/toycaller/{version}/manifest.json"
        return json.loads(path.read_text())

    def test_save_records_source_config(self):
        prov = self.saved_manifest()["provenance"]
        self.assertEqual(prov["source_config"], self.cfg)
        self.assertNotIn("config", prov)

    def test_save_caller_git_rev(self):
        m = self.saved_manifest("--caller-git-rev", "a" * 40)
        self.assertEqual(m["caller_git_rev"], "a" * 40)

    def test_save_run_date(self):
        self.assertEqual(self.saved_manifest("--run-date", "2026-10-07")["run_date"],
                         "2026-10-07")

    def test_save_records_benchmark_dirty(self):
        with mock.patch.object(cli, "_git_dirty", return_value=True):
            prov = self.saved_manifest()["provenance"]
        self.assertIs(prov["benchmark_dirty"], True)

    def test_git_dirty_reads_porcelain_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(cli._git_dirty(tmp))  # not a git repo: unknown
            run = lambda *a: subprocess.run(["git", "-C", tmp, *a], check=True,  # noqa: E731
                                            capture_output=True)
            run("init", "-q")
            run("config", "user.email", "t@example.invalid")
            run("config", "user.name", "t")
            (Path(tmp) / "f").write_text("1\n")
            run("add", "f")
            run("commit", "-qm", "x")
            (Path(tmp) / "untracked").write_text("u\n")
            self.assertIs(cli._git_dirty(tmp), False)  # untracked files do not count
            (Path(tmp) / "f").write_text("2\n")
            self.assertIs(cli._git_dirty(tmp), True)

    def test_run_date_help_says_utc(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            main(["save", "--help"])
        self.assertRegex(" ".join(out.getvalue().split()), r"--run-date RUN_DATE.*\(UTC\)")


if __name__ == "__main__":
    unittest.main()
