"""Incomplete bundles: the pre-declared failure rule (user decision 2026-12-21).

A sample that failed within the tool's documented limits (crash on valid input, or no
result within the stated time limit) is saved as ZERO calls, scored (not dropped), and
listed with its cause and log tail. The bundle is marked incomplete; complete bundles are
unchanged. Setup failures are fixed and rerun instead, so they are refused here.
"""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench import cli
from bench.bundle import read_failed_samples, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError, parse_tsv, read_content, sha256_bytes
from bench.manifest import kept_file_errors, validate_manifest
from bench.rescore import SCORE_FILES, compute_scores, rescore
from lib.calls import NORMALIZED_HEADER
from lib.config import load_config

FAILED = "cov5x_rep2"
DONE = "cov5x_rep1"


class IncompleteSaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.src = root / "src"
        self.results = root / "results"
        self.cfg = load_config(make_source(self.src))
        register_dataset(self.cfg, "toy", self.results, self.src)
        # the failed sample produced no calls
        (self.src / "runs/toy/toycaller" / FAILED / "calls.normalized.tsv").unlink()
        self.log = root / "logs" / "benchmark.123_1.log"
        self.log.parent.mkdir()
        self.log.write_text("".join(f"line {i}\n" for i in range(500)) + "Segmentation fault\n")

    def tearDown(self):
        self.tmp.cleanup()

    def failed(self, **over):
        entry = {"cause_class": "tool_crash", "cause": "TLDR segfault in consensus",
                 "log": str(self.log)}
        entry.update(over)
        return {FAILED: entry}

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=self.src, version="1.0", tier="full", dirty=False,
                    benchmark_git_rev="f" * 40, created="2026-12-21T00:00:00+00:00",
                    repo_root=self.src)
        args.update(kw)
        return save_bundle(**args)

    def bdir(self):
        return self.results / "bundles/toy/toycaller/1.0"

    def manifest(self):
        return json.loads((self.bdir() / "manifest.json").read_text())

    def test_without_failed_samples_the_run_is_still_refused(self):
        with self.assertRaisesRegex(BenchError, "incomplete run"):
            self.save()

    def test_incomplete_bundle_is_saved_scored_and_flagged(self):
        self.save(failed_samples=self.failed())
        m = self.manifest()
        self.assertEqual(validate_manifest(m), [])
        self.assertIs(m["incomplete"], True)
        self.assertEqual(m["samples"], [DONE, FAILED])          # scored, not dropped
        f = m["failed_samples"][FAILED]
        self.assertEqual((f["cause_class"], f["cause"]), ("tool_crash",
                                                          "TLDR segfault in consensus"))
        self.assertEqual(f["log"], str(self.log))
        # zero calls for the failed sample
        calls = read_content(self.bdir() / f"calls/{FAILED}.tsv.gz").decode()
        self.assertEqual(calls, "\t".join(NORMALIZED_HEADER) + "\n")
        # its log tail is kept, checksummed
        tail = read_content(self.bdir() / f"failed/{FAILED}.log.gz")
        self.assertEqual(sha256_bytes(tail), f["log_tail_sha256"])
        self.assertTrue(tail.decode().endswith("Segmentation fault\n"))
        self.assertLessEqual(len(tail.decode().splitlines()), 200)
        self.assertEqual(kept_file_errors(self.bdir(), m), [])

    def test_failed_sample_scores_zero_recall_and_completed_view_exists(self):
        self.save(failed_samples=self.failed())
        _, prec = parse_tsv((self.bdir() / "scores/precision.tsv").read_bytes())
        by = {r["sample"]: r for r in prec}
        self.assertEqual(by[FAILED]["total_calls"], "0")
        _, corr = parse_tsv((self.bdir() / "scores/correctness.tsv").read_bytes())
        failed_rows = [r for r in corr if r["sample"] == FAILED]
        self.assertTrue(failed_rows)
        self.assertTrue(all(r["detected_events"] == "0" for r in failed_rows))
        # completed-samples-only view
        _, cprec = parse_tsv((self.bdir() / "scores/completed/precision.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in cprec], [DONE])
        meta = json.loads((self.bdir() / "scores/completed/scoring.json").read_text())
        self.assertEqual(meta["samples"], [DONE])
        self.assertEqual(meta["excluded_failed_samples"], [FAILED])
        self.assertEqual(rescore(self.results, check=True), [])

    def test_complete_bundle_has_no_incomplete_fields(self):
        (self.src / "runs/toy/toycaller" / FAILED / "calls.normalized.tsv").write_text(
            (self.src / "runs/toy/toycaller" / DONE / "calls.normalized.tsv").read_text()
            .replace(DONE, FAILED))
        self.save()
        m = self.manifest()
        self.assertNotIn("incomplete", m)
        self.assertNotIn("failed_samples", m)
        self.assertFalse((self.bdir() / "failed").exists())
        self.assertEqual(sorted(compute_scores(self.results, self.bdir())), sorted(SCORE_FILES))

    def test_setup_failure_classes_are_refused(self):
        for cls in ("setup", "adapter_bug", "", "scratch_full"):
            with self.subTest(cls=cls):
                with self.assertRaisesRegex(BenchError, "cause_class"):
                    self.save(failed_samples=self.failed(cause_class=cls), dry_run=True)

    def test_time_limit_class_accepted(self):
        self.save(failed_samples=self.failed(cause_class="time_limit"), dry_run=True)

    def test_refusals(self):
        with self.assertRaisesRegex(BenchError, "not a registered sample"):
            self.save(failed_samples={"nope": self.failed()[FAILED]}, dry_run=True)
        with self.assertRaisesRegex(BenchError, "cause"):
            self.save(failed_samples=self.failed(cause=" "), dry_run=True)
        with self.assertRaisesRegex(BenchError, "log"):
            self.save(failed_samples=self.failed(log=str(self.log) + ".missing"), dry_run=True)
        with self.assertRaisesRegex(BenchError, "has calls"):
            self.save(failed_samples={DONE: self.failed()[FAILED]}, dry_run=True)
        (self.src / "runs/toy/toycaller" / FAILED / ".run_complete").write_text("x")
        with self.assertRaisesRegex(BenchError, "run_complete"):
            self.save(failed_samples=self.failed(), dry_run=True)

    def test_tampered_log_tail_is_reported(self):
        self.save(failed_samples=self.failed())
        import gzip
        (self.bdir() / f"failed/{FAILED}.log.gz").write_bytes(gzip.compress(b"edited\n"))
        self.assertTrue(any("failed/" in e for e in kept_file_errors(self.bdir(),
                                                                     self.manifest())))

    def test_manifest_validation_of_incomplete_fields(self):
        self.save(failed_samples=self.failed())
        m = self.manifest()
        for bad in ({**m, "incomplete": "yes"},
                    {**m, "failed_samples": {}},
                    {k: v for k, v in m.items() if k != "failed_samples"},
                    {**m, "failed_samples": {"other": m["failed_samples"][FAILED]}}):
            with self.subTest(bad=sorted(set(bad) ^ set(m))):
                self.assertNotEqual(validate_manifest(bad), [])


class FailedSamplesFileTest(unittest.TestCase):
    def test_reads_tsv(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "failed.tsv"
            p.write_text("sample\tcause_class\tcause\tlog\n"
                         "s1\ttime_limit\tno result within 72 h\t/x/log1\n")
            self.assertEqual(read_failed_samples(p), {
                "s1": {"cause_class": "time_limit", "cause": "no result within 72 h",
                       "log": "/x/log1"}})
            p.write_text("sample\tcause\n")
            with self.assertRaisesRegex(BenchError, "columns"):
                read_failed_samples(p)

    def test_cli_option(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                cli.main(["save", "--help"])
        self.assertIn("--failed-samples", out.getvalue())


if __name__ == "__main__":
    unittest.main()
