# tests/test_bench_manifest.py
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench.io import BenchError
from bench.manifest import SCHEMA_VERSION, bundle_id, validate_manifest


def good():
    return {
        "schema_version": SCHEMA_VERSION, "bundle_id": "toy/relocate3/abc1234",
        "dataset": "toy", "caller": "relocate3", "version": "abc1234",
        "tier": "full", "dirty": False, "caller_git_rev": "abc1234ffff",
        "benchmark_git_rev": "0" * 40, "samples": ["s1", "s2"],
        "truth_sha256": {"s1": "a", "s2": "b"}, "calls_sha256": {"s1": "c", "s2": "d"},
        "created": "2026-12-17T00:00:00+00:00", "provenance": {}, "notes": "",
    }


class BundleIdTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(bundle_id("ricetelib", "relocate2", "2.0.1"), "ricetelib/relocate2/2.0.1")
        self.assertEqual(bundle_id("d", "c", "v0.3.0+abc1234-dirty"), "d/c/v0.3.0+abc1234-dirty")

    def test_rejects_slashes_and_empty(self):
        for args in (("a/b", "c", "v"), ("a", "", "v"), ("a", "c", "../x")):
            with self.assertRaises(BenchError):
                bundle_id(*args)


class ValidateTest(unittest.TestCase):
    def test_good_manifest_has_no_errors(self):
        self.assertEqual(validate_manifest(good()), [])

    def test_missing_field(self):
        m = good()
        del m["tier"]
        self.assertIn("missing field: tier", validate_manifest(m))

    def test_bad_tier(self):
        m = good()
        m["tier"] = "gold"
        self.assertTrue(any("tier" in e for e in validate_manifest(m)))

    def test_dirty_suffix_must_match(self):
        m = good()
        m["dirty"] = True
        self.assertTrue(any("-dirty" in e for e in validate_manifest(m)))

    def test_bundle_id_must_match_parts(self):
        m = good()
        m["bundle_id"] = "toy/relocate3/other"
        self.assertTrue(any("bundle_id" in e for e in validate_manifest(m)))

    def test_checksums_must_cover_samples(self):
        m = good()
        m["calls_sha256"] = {"s1": "c"}
        self.assertTrue(any("calls_sha256" in e for e in validate_manifest(m)))


if __name__ == "__main__":
    unittest.main()
