# tests/test_bench_bundle.py
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.bundle import BundleExists, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError, parse_tsv
from bench.manifest import validate_manifest
from lib.config import load_config

ROOT = Path(__file__).resolve().parents[1]


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src))
        register_dataset(self.cfg, "toy", self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=self.src, version="1.0", tier="full",
                    benchmark_git_rev="f" * 40, created="2026-12-17T00:00:00+00:00")
        args.update(kw)
        return save_bundle(**args)

    def bdir(self, bid):
        return self.results / "bundles" / bid

    def test_save_writes_complete_valid_bundle(self):
        bid = self.save()
        self.assertEqual(bid, "toy/toycaller/1.0")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(validate_manifest(m), [])
        self.assertEqual(m["samples"], ["cov5x_rep1", "cov5x_rep2"])
        self.assertEqual(len(list((self.bdir(bid) / "calls").iterdir())), 2)
        _, res = parse_tsv((self.bdir(bid) / "resources.tsv").read_bytes())
        self.assertEqual(len(res), 2)
        self.assertTrue((self.bdir(bid) / "scores/precision.tsv").is_file())

    def test_refuses_existing_bundle(self):
        self.save()
        with self.assertRaises(BundleExists):
            self.save()

    def test_refuses_incomplete_run(self):
        (self.src / "runs/toy/toycaller/cov5x_rep2/calls.normalized.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "incomplete run.*cov5x_rep2"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_refuses_truth_mismatch(self):
        p = self.src / "truth/toy/per_sample/cov5x_rep1.tsv"
        p.write_text(p.read_text().replace("5000", "5001"))
        with self.assertRaisesRegex(BenchError, "differs from registered"):
            self.save()

    def test_full_tier_needs_resources_dev_does_not(self):
        (self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "resource rows"):
            self.save()
        bid = self.save(tier="dev")
        _, res = parse_tsv((self.bdir(bid) / "resources.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in res], ["cov5x_rep2"])

    def test_requires_a_version(self):
        with self.assertRaisesRegex(BenchError, "--version"):
            self.save(version=None)

    def test_dirty_appends_suffix(self):
        self.assertEqual(self.save(dirty=True), "toy/toycaller/1.0-dirty")

    def test_recorded_caller_version_is_used(self):
        rec = {"caller": "toycaller", "version": "abc1234", "caller_git_rev": "abc1234" + "0" * 33,
               "dirty": False, "lock_sha256": {}}
        for s in ("cov5x_rep1", "cov5x_rep2"):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps(rec))
        bid = self.save(version=None)
        self.assertEqual(bid, "toy/toycaller/abc1234")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["caller_git_rev"], rec["caller_git_rev"])

    def test_mixed_recorded_versions_refuse(self):
        for s, v in (("cov5x_rep1", "aaa1111"), ("cov5x_rep2", "bbb2222")):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps({"version": v, "dirty": False}))
        with self.assertRaisesRegex(BenchError, "different caller versions"):
            self.save(version=None)

    def test_explicit_version_conflicting_with_record_refuses(self):
        for s in ("cov5x_rep1", "cov5x_rep2"):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps({"version": "abc1234", "dirty": False}))
        with self.assertRaisesRegex(BenchError, "conflicts"):
            self.save(version="9.9")

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.save(dry_run=True), "toy/toycaller/1.0")
        self.assertFalse((self.results / "bundles").exists())

    def test_unknown_caller_refuses(self):
        with self.assertRaisesRegex(BenchError, "not in the config"):
            self.save(caller="nope")

    def test_invalid_caller_version_json_refuses(self):
        path = self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.caller_version.json"
        for bad in ("{not json", "[1, 2]"):
            path.write_text(bad)
            with self.assertRaisesRegex(BenchError, "cov5x_rep1.caller_version.json"):
                self.save(version=None)

    def test_header_only_resources_count_as_missing(self):
        path = self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.tsv"
        path.write_text(path.read_text().splitlines()[0] + "\n")
        with self.assertRaisesRegex(BenchError, "resource rows.*cov5x_rep1"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())


if __name__ == "__main__":
    unittest.main()
