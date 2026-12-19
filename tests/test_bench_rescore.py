# tests/test_bench_rescore.py
import hashlib
import inspect
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source
import bench.rescore
from bench.bundle import save_bundle
from bench.datasets import load_dataset, register_dataset
from bench.io import BenchError, gz_bytes, json_bytes, parse_tsv, sha256_bytes
from bench.manifest import SCHEMA_VERSION
from bench.rescore import compute_scores, rescore, scoring_version
from lib.config import load_config
from scoring import combine_reports, score_calls


def hand_bundle(results, src, caller="toycaller"):
    ds = load_dataset(results, "toy")
    bdir = results / "bundles/toy" / caller / "1.0"
    calls = {}
    for s in sorted(ds["truth"]):
        data = (src / f"runs/toy/{caller}/{s}/calls.normalized.tsv").read_bytes()
        calls[s] = sha256_bytes(data)
        (bdir / "calls").mkdir(parents=True, exist_ok=True)
        (bdir / "calls" / f"{s}.tsv.gz").write_bytes(gz_bytes(data))
    (bdir / "manifest.json").write_bytes(json_bytes({
        "schema_version": SCHEMA_VERSION, "bundle_id": f"toy/{caller}/1.0",
        "dataset": "toy", "caller": caller, "version": "1.0", "tier": "full",
        "dirty": False, "caller_git_rev": None, "benchmark_git_rev": "f" * 40,
        "samples": sorted(ds["truth"]), "truth_sha256": dict(ds["truth"]),
        "calls_sha256": calls, "created": "2026-12-17T00:00:00Z",
        "provenance": {}, "notes": ""}))
    return bdir


def edit_manifest(bdir, **changes):
    path = bdir / "manifest.json"
    m = json.loads(path.read_text())
    m.update(changes)
    path.write_bytes(json_bytes(m))


class ComputeScoresTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        register_dataset(load_config(make_source(self.src)), "toy", self.results, self.src)
        self.bdir = hand_bundle(self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def test_scores_match_expected_metrics(self):
        out = compute_scores(self.results, self.bdir)
        self.assertEqual(sorted(out), ["correctness.tsv", "locus/correctness.tsv",
                                       "locus/precision.tsv", "locus/scoring.json",
                                       "precision.tsv", "scoring.json"])
        _, prec = parse_tsv(out["precision.tsv"])
        self.assertEqual([(r["sample"], r["coverage"], r["overall_precision"]) for r in prec],
                         [("cov5x_rep1", "5", "0.5"), ("cov5x_rep2", "5", "0.5")])
        _, corr = parse_tsv(out["correctness.tsv"])
        recall = {(r["sample"], r["biological_class"]): r["detection_recall"] for r in corr}
        self.assertEqual(recall[("cov5x_rep1", "homozygous")], "1.0")
        self.assertEqual(recall[("cov5x_rep1", "heterozygous")], "0.0")
        meta = json.loads(out["scoring.json"])
        self.assertEqual(meta["coordinate_policy"], "tsd-interval")
        self.assertEqual(meta["scoring_version"], scoring_version())

    def test_deterministic(self):
        self.assertEqual(compute_scores(self.results, self.bdir),
                         compute_scores(self.results, self.bdir))

    def test_tampered_calls_refuse(self):
        (self.bdir / "calls/cov5x_rep1.tsv.gz").write_bytes(gz_bytes(b"chrom\n"))
        with self.assertRaisesRegex(BenchError, "checksum"):
            compute_scores(self.results, self.bdir)


    def test_scoring_version_hashes_imported_modules(self):
        digest = hashlib.sha256()
        for label, mod in (("scoring/score_calls.py", score_calls),
                           ("scoring/combine_reports.py", combine_reports)):
            digest.update(label.encode() + b"\0" + Path(mod.__file__).read_bytes() + b"\0")
        cwd = os.getcwd()
        os.chdir(self.tmp.name)  # must not depend on the working directory
        try:
            self.assertEqual(scoring_version(), digest.hexdigest()[:16])
        finally:
            os.chdir(cwd)

    def test_no_repo_root_parameter(self):
        self.assertEqual(list(inspect.signature(scoring_version).parameters), [])
        self.assertEqual(list(inspect.signature(compute_scores).parameters),
                         ["results_root", "bundle_dir"])

    def test_invalid_manifest_refuses(self):
        edit_manifest(self.bdir, tier="bogus")
        with self.assertRaisesRegex(BenchError, "tier"):
            compute_scores(self.results, self.bdir)

    def test_truth_mismatch_refuses(self):
        m = json.loads((self.bdir / "manifest.json").read_text())
        edit_manifest(self.bdir, truth_sha256={**m["truth_sha256"], "cov5x_rep1": "a" * 64})
        with self.assertRaisesRegex(BenchError, "truth for cov5x_rep1 differs"):
            compute_scores(self.results, self.bdir)

    def test_unsafe_caller_name_refuses(self):
        edit_manifest(self.bdir, caller="a/b")
        with self.assertRaises(BenchError):
            compute_scores(self.results, self.bdir)

    def test_missing_precision_rows_refuse(self):
        def header_only(report_root, samples_tsv, out_path):
            out_path.write_text("caller\tsample\n")

        with mock.patch.object(combine_reports, "_combine_precision", side_effect=header_only):
            with self.assertRaisesRegex(BenchError, "precision"):
                compute_scores(self.results, self.bdir)

    def test_matches_pipeline_cli(self):
        """compute_scores equals score_calls.py + combine_reports.py run as the pipeline does."""
        report = Path(self.tmp.name) / "cli_report"
        for s in ("cov5x_rep1", "cov5x_rep2"):
            score_calls.main([
                "--truth", str(self.src / f"truth/toy/per_sample/{s}.tsv"),
                "--calls", str(self.src / f"runs/toy/toycaller/{s}/calls.normalized.tsv"),
                "--sample", s, "--caller", "toycaller", "--window", "10",
                "--coordinate-policy", "tsd-interval",
                "--outdir", str(report / "per_sample/toycaller" / s)])
        combine_reports.main(["--report-root", str(report),
                              "--samples", str(self.src / "truth/toy/samples.tsv")])
        out = compute_scores(self.results, self.bdir)
        self.assertEqual(out["correctness.tsv"], (report / "correctness.tsv").read_bytes())
        self.assertEqual(out["precision.tsv"], (report / "precision.tsv").read_bytes())


class RescoreAllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        cfg = load_config(make_source(src))
        register_dataset(cfg, "toy", self.results, src)
        save_bundle(cfg=cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=src, version="1.0", dirty=False,
                    benchmark_git_rev="f" * 40, created="t", repo_root=src)
        self.scores = self.results / "bundles/toy/toycaller/1.0/scores"

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_bundles_are_current(self):
        self.assertEqual(rescore(self.results, check=True), [])

    def test_check_reports_stale_without_writing(self):
        (self.scores / "precision.tsv").write_text("stale\n")
        self.assertEqual(rescore(self.results, check=True), ["toy/toycaller/1.0"])
        self.assertEqual((self.scores / "precision.tsv").read_text(), "stale\n")

    def test_rescore_rewrites_stale(self):
        (self.scores / "precision.tsv").write_text("stale\n")
        self.assertEqual(rescore(self.results), ["toy/toycaller/1.0"])
        self.assertEqual(rescore(self.results, check=True), [])

    def test_staging_dirs_are_ignored(self):
        bundle = self.results / "bundles/toy/toycaller/1.0"
        for leftover in ("toy/toycaller/.1.0.tmp-x", "toy/.toycaller.tmp-x/1.0",
                         ".toy.tmp-x/toycaller/1.0"):
            stage = self.results / "bundles" / leftover
            stage.mkdir(parents=True)
            (stage / "manifest.json").write_bytes((bundle / "manifest.json").read_bytes())
        self.assertEqual(rescore(self.results, check=True), [])
        self.assertEqual(rescore(self.results), [])
        self.assertFalse((self.results / "bundles/toy/toycaller/.1.0.tmp-x/scores").exists())

    def test_rescore_replaces_each_file_atomically(self):
        for name in bench.rescore.SCORE_FILES:
            (self.scores / name).write_text("stale\n")
        with mock.patch.object(bench.rescore.os, "replace",
                               wraps=bench.rescore.os.replace) as replace:
            self.assertEqual(rescore(self.results), ["toy/toycaller/1.0"])
        self.assertEqual(sorted(Path(c.args[1]).relative_to(self.scores).as_posix()
                                for c in replace.call_args_list),
                         sorted(bench.rescore.SCORE_FILES))
        self.assertEqual(sorted(p.relative_to(self.scores).as_posix()
                                for p in self.scores.rglob("*") if p.is_file()),
                         sorted(bench.rescore.SCORE_FILES))
        self.assertEqual(rescore(self.results, check=True), [])

    def test_errors_name_the_bundle(self):
        edit_manifest(self.results / "bundles/toy/toycaller/1.0", tier="bogus")
        with self.assertRaisesRegex(BenchError, "^toy/toycaller/1.0: "):
            rescore(self.results, check=True)

    def test_failure_on_a_later_bundle_rewrites_nothing(self):
        # a second bundle (sorted after the first) whose calls fail their checksum
        second = self.results / "bundles/toy/toycaller/2.0"
        import shutil
        shutil.copytree(self.results / "bundles/toy/toycaller/1.0", second)
        edit_manifest(second, version="2.0", bundle_id="toy/toycaller/2.0")
        (second / "calls/cov5x_rep1.tsv.gz").write_bytes(gz_bytes(b"chrom\n"))
        (self.scores / "precision.tsv").write_text("stale\n")
        with self.assertRaisesRegex(BenchError, "toy/toycaller/2.0"):
            rescore(self.results)
        self.assertEqual((self.scores / "precision.tsv").read_text(), "stale\n")


class LocusWindowTest(unittest.TestCase):
    """Second, looser window (LOCUS_WINDOW_BP), reported beside the dataset's primary window."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        register_dataset(load_config(make_source(self.src)), "toy", self.results, self.src)
        # E2 (heterozygous, TSD interval 4998-5000) gets a call 50 bp off: a locus-level
        # hit, a miss at the primary 10 bp window.
        for s in ("cov5x_rep1", "cov5x_rep2"):
            path = self.src / f"runs/toy/toycaller/{s}/calls.normalized.tsv"
            path.write_text(path.read_text() + "\t".join(
                ["Chr1", "5050", "mPing", "TAA", "+", "heterozygous", "toycaller", s]) + "\n")
        self.bdir = hand_bundle(self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def test_window_is_100bp(self):
        self.assertEqual(bench.rescore.LOCUS_WINDOW_BP, 100)

    def test_call_50bp_off_counts_at_locus_window_only(self):
        out = compute_scores(self.results, self.bdir)
        _, corr = parse_tsv(out["correctness.tsv"])
        _, locus = parse_tsv(out["locus/correctness.tsv"])
        het = lambda rows: [r["detection_recall"] for r in rows
                            if r["biological_class"] == "heterozygous"]
        self.assertEqual(het(corr), ["0.0", "0.0"])
        self.assertEqual(het(locus), ["1.0", "1.0"])
        _, prec = parse_tsv(out["precision.tsv"])
        _, lprec = parse_tsv(out["locus/precision.tsv"])
        self.assertEqual([r["matched_calls"] for r in prec], ["1", "1"])
        self.assertEqual([r["matched_calls"] for r in lprec], ["2", "2"])

    def test_locus_scoring_json(self):
        out = compute_scores(self.results, self.bdir)
        meta = json.loads(out["locus/scoring.json"])
        self.assertEqual(meta, {"coordinate_policy": "tsd-interval", "match_window": 100,
                                "primary_match_window": 10, "role": "locus",
                                "scoring_version": scoring_version()})

    def test_primary_scores_unchanged(self):
        """The primary files are exactly what scoring at the dataset's window gives."""
        out = compute_scores(self.results, self.bdir)
        with mock.patch.object(bench.rescore, "LOCUS_WINDOW_BP", 10):
            same = compute_scores(self.results, self.bdir)
        for name in ("correctness.tsv", "precision.tsv"):
            self.assertEqual(out[name], same[name])
            self.assertEqual(same[f"locus/{name}"], same[name])
        self.assertEqual(json.loads(out["scoring.json"]),
                         {"coordinate_policy": "tsd-interval", "match_window": 10,
                          "scoring_version": scoring_version()})

    def test_save_writes_locus_scores(self):
        results = Path(self.tmp.name) / "results2"
        cfg = load_config(self.src / "benchmark.toml")
        register_dataset(cfg, "toy", results, self.src)
        save_bundle(cfg=cfg, dataset="toy", caller="toycaller", results_root=results,
                    source_root=self.src, version="1.0", dirty=False,
                    benchmark_git_rev="f" * 40, created="t", repo_root=self.src)
        scores = results / "bundles/toy/toycaller/1.0/scores"
        for name in bench.rescore.SCORE_FILES:
            self.assertTrue((scores / name).is_file(), name)
        self.assertEqual(rescore(results, check=True), [])

    def test_bundle_without_locus_scores_is_stale_and_rescore_adds_them(self):
        scores = self.bdir / "scores"
        out = compute_scores(self.results, self.bdir)
        for name in ("correctness.tsv", "precision.tsv", "scoring.json"):
            (scores / name).parent.mkdir(parents=True, exist_ok=True)
            (scores / name).write_bytes(out[name])
        primary = {n: (scores / n).read_bytes() for n in ("correctness.tsv",
                                                          "precision.tsv", "scoring.json")}
        self.assertEqual(rescore(self.results, check=True), ["toy/toycaller/1.0"])
        self.assertFalse((scores / "locus").exists())
        self.assertEqual(rescore(self.results), ["toy/toycaller/1.0"])
        self.assertEqual({n: (scores / n).read_bytes() for n in primary}, primary)
        self.assertTrue((scores / "locus/precision.tsv").is_file())
        self.assertEqual(rescore(self.results, check=True), [])


class TruthlessRescoreTest(unittest.TestCase):
    """rescore skips truthless bundles (they have no scores) and reports them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        make_source(self.src)
        self.cfg = load_config(add_truthless_dataset(self.src))
        for d in ("toy", "toyreal"):
            register_dataset(self.cfg, d, self.results, self.src)
            save_bundle(cfg=self.cfg, dataset=d, caller="toycaller", results_root=self.results,
                        source_root=self.src, version="1.0", tier="full", dirty=False,
                        benchmark_git_rev="f" * 40, created="2026-12-18T00:00:00+00:00",
                        repo_root=self.src)
        self.real = self.results / "bundles/toyreal/toycaller/1.0"

    def tearDown(self):
        self.tmp.cleanup()

    def test_check_skips_truthless_and_reports_it(self):
        skipped = []
        self.assertEqual(rescore(self.results, check=True, skipped=skipped.append), [])
        self.assertEqual(skipped, ["toyreal/toycaller/1.0"])

    def test_rescore_writes_no_scores_for_truthless(self):
        (self.results / "bundles/toy/toycaller/1.0/scores/precision.tsv").write_text("stale\n")
        self.assertEqual(rescore(self.results), ["toy/toycaller/1.0"])
        self.assertFalse((self.real / "scores").exists())

    def test_bad_manifest_json_names_the_bundle(self):
        (self.real / "manifest.json").write_text("{not json")
        with self.assertRaisesRegex(BenchError, "^toyreal/toycaller/1.0: .*not valid JSON"):
            rescore(self.results, check=True)

    def test_only_truthless_true_is_skipped(self):
        path = self.real / "manifest.json"
        m = json.loads(path.read_text())
        m["truthless"] = "yes"
        path.write_text(json.dumps(m))
        skipped = []
        with self.assertRaisesRegex(BenchError, "truthless must be true"):
            rescore(self.results, check=True, skipped=skipped.append)
        self.assertEqual(skipped, [])

    def test_compute_scores_refuses_truthless(self):
        with self.assertRaisesRegex(BenchError, "truthless"):
            compute_scores(self.results, self.real)


if __name__ == "__main__":
    unittest.main()
