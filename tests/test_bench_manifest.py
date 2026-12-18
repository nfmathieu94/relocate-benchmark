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
        "truth_sha256": {"s1": "a" * 64, "s2": "b" * 64},
        "calls_sha256": {"s1": "c" * 64, "s2": "d" * 64},
        "created": "2026-12-17T00:00:00+00:00", "provenance": {}, "notes": "",
    }


class BundleIdTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(bundle_id("ricetelib", "relocate2", "2.0.1"), "ricetelib/relocate2/2.0.1")
        self.assertEqual(bundle_id("d", "c", "v0.3.0+abc1234-dirty"), "d/c/v0.3.0+abc1234-dirty")

    def test_rejects_slashes_and_empty(self):
        for args in (("a/b", "c", "v"), ("a", "", "v"), ("a", "c", "../x"),
                     ("ds\n", "c", "v"), ("ds", "c\n", "v"), ("ds", "c", "v\n")):
            with self.assertRaises(BenchError):
                bundle_id(*args)


class ValidateTest(unittest.TestCase):
    def test_truthless_manifest_has_empty_truth(self):
        m = good()
        m.update(truthless=True, truth_sha256={})
        self.assertEqual(validate_manifest(m), [])

    def test_truthless_manifest_with_truth_refused(self):
        m = good()
        m["truthless"] = True
        self.assertIn("truth_sha256 must be empty for a truthless bundle",
                      validate_manifest(m))

    def test_truthless_must_be_true_when_present(self):
        for bad in (False, "yes", 1):
            with self.subTest(truthless=bad):
                m = good()
                m["truthless"] = bad
                self.assertTrue(any("truthless" in e for e in validate_manifest(m)))

    def test_truth_bundle_needs_truth_for_every_sample(self):
        m = good()
        m["truth_sha256"] = {}
        self.assertIn("truth_sha256 keys must equal samples", validate_manifest(m))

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
        m["calls_sha256"] = {"s1": "c" * 64}
        self.assertTrue(any("calls_sha256" in e for e in validate_manifest(m)))

    def test_checksums_must_be_sha256_hex(self):
        for bad in ("c", "C" * 64, "g" * 64, "c" * 64 + "\n", 5):
            m = good()
            m["truth_sha256"] = {"s1": "a" * 64, "s2": bad}
            self.assertTrue(any("truth_sha256" in e for e in validate_manifest(m)), bad)

    def test_sample_names_must_be_safe(self):
        for bad in ("../x", "a/b", "", ".hidden", "s\n"):
            m = good()
            m["samples"] = sorted(["s1", bad])
            m["truth_sha256"] = {"s1": "a" * 64, bad: "b" * 64}
            m["calls_sha256"] = {"s1": "c" * 64, bad: "d" * 64}
            self.assertIn(f"invalid sample name: {bad!r}", validate_manifest(m))

    def test_mixed_type_samples_do_not_crash(self):
        m = good()
        m["samples"] = ["s1", 2]
        self.assertIn("invalid sample name: 2", validate_manifest(m))

    def test_bool_schema_version_rejected(self):
        m = good()
        m["schema_version"] = True
        self.assertTrue(any("schema_version" in e for e in validate_manifest(m)))

    def test_optional_run_date_and_run_id_accepted(self):
        m = good()
        m["run_date"] = "2026-10-07"
        m["run_id"] = "2026-10-07-checkpoint-213a0df"
        self.assertEqual(validate_manifest(m), [])

    def test_bad_run_date_rejected(self):
        for bad in ("2026-13-01", "2026-1-07", "2026-10-07T00:00:00", "", 20261007, None):
            with self.subTest(bad=bad):
                m = good()
                m["run_date"] = bad
                self.assertTrue(any("run_date" in e for e in validate_manifest(m)))

    def test_bad_run_id_rejected(self):
        for bad in ("checkpoint", "2026-10-07-", "2026-10-07-Upper", "2026-10-07-a/b",
                    "../x", "", 5, None):
            with self.subTest(bad=bad):
                m = good()
                m["run_id"] = bad
                self.assertTrue(any("run_id" in e for e in validate_manifest(m)))


if __name__ == "__main__":
    unittest.main()
