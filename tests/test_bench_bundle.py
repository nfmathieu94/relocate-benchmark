# tests/test_bench_bundle.py
import contextlib
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source
import bench.bundle
from bench.bundle import BundleExists, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError, gz_bytes, parse_tsv, read_content, sha256_bytes
from bench.manifest import kept_file_errors, native_errors, validate_manifest
from bench.rescore import rescore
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
                    source_root=self.src, version="1.0", tier="full", dirty=False,
                    benchmark_git_rev="f" * 40, created="2026-12-17T00:00:00+00:00",
                    repo_root=self.src)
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

    def record(self, rec):
        for s in ("cov5x_rep1", "cov5x_rep2"):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps(rec))

    def resources(self, sample):
        return self.src / f"reports/datasets/toy/resources/toycaller/{sample}.tsv"

    # 1. explicit caller_git_rev must agree with the recorded one
    def test_explicit_git_rev_conflicting_with_record_refuses(self):
        self.record({"version": "abc1234", "dirty": False, "caller_git_rev": "a" * 40})
        with self.assertRaisesRegex(BenchError, "caller_git_rev .* conflicts with recorded"):
            self.save(version=None, caller_git_rev="b" * 40)

    # 2. full tier needs an explicit clean/dirty decision when nothing was recorded
    def test_full_tier_without_record_needs_explicit_dirty(self):
        with self.assertRaisesRegex(BenchError, "no caller_version.json recorded.*--clean or "
                                                "--dirty.*--tier dev"):
            self.save(dirty=None)
        self.assertFalse((self.results / "bundles").exists())

    def test_dev_tier_without_record_defaults_to_clean(self):
        bid = self.save(tier="dev", dirty=None)
        self.assertEqual(bid, "toy/toycaller/1.0")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertFalse(m["dirty"])

    # 3. recorded field types are validated
    def test_recorded_field_types_are_checked(self):
        for bad in ({"version": 7}, {"version": "abc1234", "dirty": "no"},
                    {"version": "abc1234", "caller_git_rev": 5}):
            self.record(bad)
            with self.assertRaisesRegex(BenchError, "caller_version.json"):
                self.save(version=None)

    def test_empty_record_needs_explicit_dirty_at_full_tier(self):
        self.record({})
        with self.assertRaisesRegex(BenchError, "--version"):
            self.save(version=None, dirty=False)
        # the record has no "dirty" key: git was not checked, so full tier needs a choice
        with self.assertRaisesRegex(BenchError, "did not check git.*--clean or --dirty"
                                                ".*--tier dev"):
            self.save(dirty=None)
        self.assertFalse((self.results / "bundles").exists())
        bid = self.save(dirty=False)
        self.assertEqual(bid, "toy/toycaller/1.0")

    def test_record_without_dirty_key_needs_explicit_choice(self):
        self.record({"caller": "toycaller", "version": "2.0", "version_source": "config"})
        with self.assertRaisesRegex(BenchError, "did not check git"):
            self.save(version=None, dirty=None)
        bid = self.save(version=None, dirty=True)
        self.assertEqual(bid, "toy/toycaller/2.0-dirty")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertTrue(m["dirty"])

    def test_record_without_dirty_key_dev_tier_defaults_to_clean(self):
        self.record({"version": "2.0", "version_source": "unknown"})
        bid = self.save(version=None, dirty=None, tier="dev")
        self.assertEqual(bid, "toy/toycaller/2.0")

    def test_record_with_dirty_key_is_used(self):
        self.record({"version": "2.0", "dirty": True, "version_source": "git"})
        bid = self.save(version=None, dirty=None)
        self.assertEqual(bid, "toy/toycaller/2.0-dirty")

    def test_version_source_type_is_checked(self):
        for good in ("git", None):
            with self.subTest(good=good):
                self.record({"version": f"v-{good}", "dirty": False, "version_source": good})
                self.save(version=None)
        self.record({"version": "abc1234", "dirty": False, "version_source": 5})
        with self.assertRaisesRegex(BenchError, "version_source has wrong type"):
            self.save(version=None)

    # 4. recorded caller must match
    def test_recorded_caller_mismatch_refuses(self):
        self.record({"caller": "othercaller", "version": "abc1234", "dirty": False})
        with self.assertRaisesRegex(BenchError, "othercaller"):
            self.save(version=None)

    # 5. a -dirty version implies dirty
    def test_dirty_version_infers_dirty(self):
        bid = self.save(version="1.0-dirty", dirty=None)
        self.assertEqual(bid, "toy/toycaller/1.0-dirty")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertTrue(m["dirty"])

    def test_dirty_version_with_clean_flag_refuses(self):
        with self.assertRaisesRegex(BenchError, "ends with '-dirty'"):
            self.save(version="1.0-dirty", dirty=False)

    # 6. user provenance cannot replace reserved keys
    def test_reserved_provenance_keys_refuse(self):
        with self.assertRaisesRegex(BenchError, "work_dir"):
            self.save(provenance={"work_dir": "/elsewhere", "legacy_report": "x"})
        bid = self.save(provenance={"legacy_report": "x"})
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["provenance"]["legacy_report"], "x")

    # 7. dry run scores the staged files
    def test_dry_run_runs_scoring(self):
        with mock.patch.object(bench.bundle, "compute_scores",
                               side_effect=BenchError("scoring broke")):
            with self.assertRaisesRegex(BenchError, "scoring broke"):
                self.save(dry_run=True)
        self.assertFalse((self.results / "bundles").exists())

    # 8. resource rows must belong to their file
    def test_resource_row_for_wrong_sample_refuses(self):
        p = self.resources("cov5x_rep1")
        p.write_text(p.read_text().replace("cov5x_rep1", "cov5x_rep2"))
        with self.assertRaisesRegex(BenchError, "cov5x_rep1.tsv"):
            self.save()

    def test_resource_row_for_wrong_caller_refuses(self):
        p = self.resources("cov5x_rep1")
        p.write_text(p.read_text().replace("toycaller", "other"))
        with self.assertRaisesRegex(BenchError, "cov5x_rep1.tsv"):
            self.save()

    def test_resource_file_with_two_rows_refuses(self):
        p = self.resources("cov5x_rep1")
        p.write_text(p.read_text() + p.read_text().splitlines()[1] + "\n")
        with self.assertRaisesRegex(BenchError, "cov5x_rep1.tsv"):
            self.save()

    # 10. a bundle appearing while staging is reported as BundleExists
    def test_concurrent_save_raises_bundle_exists(self):
        real = bench.bundle.compute_scores
        target = self.bdir("toy/toycaller/1.0")

        def racing(results_root, bundle_dir):
            out = real(results_root, bundle_dir)
            if Path(bundle_dir).parent == target.parent:  # the real staging dir
                target.mkdir(parents=True)
                (target / "manifest.json").write_text("{}")
            return out

        with mock.patch.object(bench.bundle, "compute_scores", side_effect=racing):
            with self.assertRaises(BundleExists):
                self.save()

    # 8. recorded exceptions for samples without resource rows
    def test_missing_resources_exception_allows_full_tier(self):
        self.resources("cov5x_rep1").unlink()
        bid = self.save(missing_resources={"cov5x_rep1": "timings excluded (recovered run)"})
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["tier"], "full")
        self.assertEqual(m["provenance"]["missing_resources"],
                         {"cov5x_rep1": "timings excluded (recovered run)"})
        _, res = parse_tsv((self.bdir(bid) / "resources.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in res], ["cov5x_rep2"])

    def test_missing_resources_is_sorted(self):
        self.resources("cov5x_rep1").unlink()
        self.resources("cov5x_rep2").unlink()
        bid = self.save(missing_resources={"cov5x_rep2": "b", "cov5x_rep1": "a"})
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(list(m["provenance"]["missing_resources"]), ["cov5x_rep1", "cov5x_rep2"])
        self.assertFalse((self.bdir(bid) / "resources.tsv").exists())

    def test_missing_resources_unknown_sample_refuses(self):
        self.resources("cov5x_rep1").unlink()
        with self.assertRaisesRegex(BenchError, "not a registered sample.*cov5x_rep9"):
            self.save(missing_resources={"cov5x_rep1": "r", "cov5x_rep9": "r"})

    def test_missing_resources_stale_exception_refuses(self):
        with self.assertRaisesRegex(BenchError, "stale exception: cov5x_rep1 has resources"):
            self.save(missing_resources={"cov5x_rep1": "r"})
        self.assertFalse((self.results / "bundles").exists())

    def test_unlisted_missing_sample_still_refuses_full(self):
        self.resources("cov5x_rep1").unlink()
        self.resources("cov5x_rep2").unlink()
        with self.assertRaisesRegex(BenchError, "full tier needs resource rows; missing for: cov5x_rep2$"):
            self.save(missing_resources={"cov5x_rep1": "r"})

    def test_missing_resources_reason_must_be_nonempty_string(self):
        self.resources("cov5x_rep1").unlink()
        for bad in ("", "   ", None, 3):
            with self.subTest(reason=bad):
                with self.assertRaisesRegex(BenchError, "reason"):
                    self.save(missing_resources={"cov5x_rep1": bad})

    def test_missing_resources_recorded_for_dev_tier(self):
        self.resources("cov5x_rep1").unlink()
        bid = self.save(tier="dev", missing_resources={"cov5x_rep1": "r"})
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["provenance"]["missing_resources"], {"cov5x_rep1": "r"})

    def test_no_missing_resources_key_when_empty(self):
        for value in (None, {}):
            with self.subTest(value=value):
                bid = self.save(version=f"v{len(str(value))}", missing_resources=value)
                m = json.loads((self.bdir(bid) / "manifest.json").read_text())
                self.assertNotIn("missing_resources", m["provenance"])

    def test_missing_resources_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*missing_resources"):
            self.save(provenance={"missing_resources": {"cov5x_rep1": "r"}})

    # config [scoring] differing from the dataset's registered scoring warns, does not refuse
    def save_warnings(self, **kw):
        warnings = []
        bid = self.save(warn=warnings.append, **kw)
        return bid, warnings

    def test_matching_scoring_does_not_warn(self):
        self.assertEqual(self.save_warnings(), ("toy/toycaller/1.0", []))

    def test_different_match_window_warns_and_saves(self):
        self.cfg["scoring"]["match_window"] = 25
        bid, warnings = self.save_warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("match_window", warnings[0])
        self.assertIn("pipeline report", warnings[0])
        scoring = json.loads((self.bdir(bid) / "scores/scoring.json").read_text())
        self.assertEqual(scoring["match_window"], 10)  # scored with the dataset's rules

    def test_config_without_policy_counts_as_legacy_and_warns(self):
        # the pipeline defaults a missing coordinate_policy to "legacy"
        del self.cfg["scoring"]["coordinate_policy"]
        _, warnings = self.save_warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("coordinate_policy", warnings[0])
        self.assertIn("legacy", warnings[0])

    def test_default_warn_prints_to_stderr(self):
        self.cfg["scoring"]["match_window"] = 25
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.save()
        self.assertIn("WARNING: ", err.getvalue())

    # replay / frozen runs measure replays or copies: never full tier
    def test_replay_config_refuses_full_tier(self):
        self.cfg["callers"]["toycaller"]["replay_manifest"] = "config/replay/x.json"
        with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())
        self.assertEqual(self.save(tier="dev"), "toy/toycaller/1.0")

    def test_frozen_adapter_refuses_full_tier(self):
        self.cfg["callers"]["toycaller"]["adapter"] = "callers/frozen"
        with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
            self.save()
        self.assertEqual(self.save(tier="dev"), "toy/toycaller/1.0")

    def test_recorded_non_run_mode_refuses_full_tier(self):
        for mode in ("replay", "frozen"):
            with self.subTest(mode=mode):
                self.record({"version": "abc1234", "dirty": False, "mode": mode})
                with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
                    self.save(version=None)
        self.assertFalse((self.results / "bundles").exists())
        self.assertEqual(self.save(version=None, tier="dev"), "toy/toycaller/abc1234")

    def test_recorded_run_mode_is_full_tier(self):
        self.record({"version": "abc1234", "dirty": False, "mode": "run"})
        self.assertEqual(self.save(version=None), "toy/toycaller/abc1234")

    def test_recorded_mode_type_is_checked(self):
        self.record({"version": "abc1234", "dirty": False, "mode": 1})
        with self.assertRaisesRegex(BenchError, "mode has wrong type"):
            self.save(version=None, tier="dev")

    # Task 4: provenance paths, clean/dirty contradictions, run_date, benchmark_dirty
    def manifest(self, bid):
        return json.loads((self.bdir(bid) / "manifest.json").read_text())

    def test_work_dir_and_source_root_are_absolute_resolved(self):
        rel = Path("rel-src")
        cwd = Path.cwd()
        import os
        os.chdir(self.tmp.name)
        try:
            (Path(self.tmp.name) / rel).symlink_to(self.src)
            bid = self.save(source_root=rel)
        finally:
            os.chdir(cwd)
        prov = self.manifest(bid)["provenance"]
        self.assertEqual(prov["source_root"], str(self.src.resolve()))
        self.assertEqual(prov["work_dir"], str((self.src / "runs/toy/toycaller").resolve()))
        self.assertTrue(Path(prov["work_dir"]).is_absolute())

    def test_source_root_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*source_root"):
            self.save(provenance={"source_root": "/x"})

    def test_explicit_dirty_contradicting_record_refuses(self):
        for recorded, explicit in ((False, True), (True, False)):
            with self.subTest(recorded=recorded):
                self.record({"version": "abc1234", "dirty": recorded})
                with self.assertRaisesRegex(BenchError, "contradicts the recorded"):
                    self.save(version=None, dirty=explicit)
        self.assertFalse((self.results / "bundles").exists())

    def test_explicit_dirty_agreeing_with_record_is_fine(self):
        self.record({"version": "abc1234", "dirty": False})
        self.assertEqual(self.save(version=None, dirty=False), "toy/toycaller/abc1234")

    def test_run_date_from_earliest_recorded_at(self):
        base = {"caller": "toycaller", "version": "abc1234", "dirty": False, "mode": "run"}
        for s, stamp in (("cov5x_rep1", "2026-12-02T01:00:00+00:00"),
                         ("cov5x_rep2", "2026-12-01T23:30:00+00:00")):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps({**base, "recorded_at": stamp}))
        bid = self.save(version=None)  # differing recorded_at is not a different version
        m = self.manifest(bid)
        self.assertEqual(m["run_date"], "2026-12-01")
        self.assertNotIn("recorded_at", m["provenance"]["recorded_caller_version"])

    def test_recorded_at_is_converted_to_utc_date(self):
        self.record({"version": "abc1234", "dirty": False,
                     "recorded_at": "2026-12-01T20:00:00-08:00"})
        self.assertEqual(self.manifest(self.save(version=None))["run_date"], "2026-12-02")

    def test_bad_recorded_at_refuses(self):
        for bad in ("yesterday", "2026-12-01T00:00:00", 5):
            with self.subTest(bad=bad):
                self.record({"version": "abc1234", "dirty": False, "recorded_at": bad})
                with self.assertRaisesRegex(BenchError, "recorded_at"):
                    self.save(version=None)

    def test_run_date_explicit_when_nothing_recorded(self):
        self.assertEqual(self.manifest(self.save(run_date="2026-10-07"))["run_date"],
                         "2026-10-07")

    def test_no_run_date_key_when_unknown(self):
        self.assertNotIn("run_date", self.manifest(self.save()))

    def test_bad_explicit_run_date_refuses(self):
        for bad in ("2026-10-7", "2026-02-30", "today"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(BenchError, "run_date"):
                    self.save(run_date=bad)
        self.assertFalse((self.results / "bundles").exists())

    def test_explicit_run_date_conflicting_with_record_refuses(self):
        self.record({"version": "abc1234", "dirty": False,
                     "recorded_at": "2026-12-01T10:00:00+00:00"})
        with self.assertRaisesRegex(BenchError, "run_date 2026-10-07 conflicts"):
            self.save(version=None, run_date="2026-10-07")
        self.assertEqual(self.save(version=None, run_date="2026-12-01"),
                         "toy/toycaller/abc1234")

    def test_benchmark_dirty_recorded(self):
        for value, version in ((True, "a"), (False, "b"), (None, "c")):
            with self.subTest(value=value):
                bid = self.save(version=version, benchmark_dirty=value)
                self.assertIs(self.manifest(bid)["provenance"]["benchmark_dirty"], value)

    def test_benchmark_dirty_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*benchmark_dirty"):
            self.save(provenance={"benchmark_dirty": False})

    # Task 5: one parameter set per caller name
    def with_caller(self, **block):
        import copy
        cfg = copy.deepcopy(self.cfg)
        cfg["callers"]["toycaller"].update(block)
        return cfg

    def test_params_sha256_recorded_and_excludes_non_parameter_keys(self):
        import hashlib
        cfg = self.with_caller(size=250, repo="/a", label="L", enabled=True,
                               adapter_type="x", version="v")
        prov = self.manifest(self.save(cfg=cfg))["provenance"]
        canonical = json.dumps({"size": 250}, sort_keys=True, separators=(",", ":"))
        self.assertEqual(prov["params_sha256"], hashlib.sha256(canonical.encode()).hexdigest())

    def test_same_params_different_version_is_fine(self):
        self.save(cfg=self.with_caller(size=250), version="1.0")
        self.assertEqual(self.save(cfg=self.with_caller(size=250), version="2.0"),
                         "toy/toycaller/2.0")

    def test_different_params_refused(self):
        self.save(cfg=self.with_caller(size=250, mismatch=2), version="1.0")
        for block in ({"size": 300, "mismatch": 2}, {"size": 250},
                      {"size": 250, "mismatch": 2, "extra": 1}):
            with self.subTest(block=block):
                cfg = self.with_caller()
                cfg["callers"]["toycaller"] = {"adapter": "callers/toycaller", **block}
                with self.assertRaisesRegex(BenchError,
                                            "caller name toycaller was saved with different "
                                            "parameters .*new caller name"):
                    self.save(cfg=cfg, version="2.0")
                with self.assertRaises(BenchError):
                    self.save(cfg=cfg, version="2.0", dry_run=True)
        self.assertFalse(self.bdir("toy/toycaller/2.0").exists())

    def test_refusal_names_differing_keys(self):
        self.save(cfg=self.with_caller(size=250, mismatch=2), version="1.0")
        with self.assertRaisesRegex(BenchError, r"\(size\)"):
            self.save(cfg=self.with_caller(size=300, mismatch=2), version="2.0")

    def test_non_parameter_key_differences_are_fine(self):
        (self.src / "callers/other").mkdir(parents=True)
        (self.src / "callers/other/keep.txt").write_text("# none\n")
        self.save(cfg=self.with_caller(size=250, repo="/a", label="A"), version="1.0")
        self.assertEqual(self.save(cfg=self.with_caller(size=250, repo="/b", label="B",
                                                        adapter="callers/other"),
                                   version="2.0"), "toy/toycaller/2.0")

    def test_params_sha256_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*params_sha256"):
            self.save(provenance={"params_sha256": "x"})

    # pipeline adapter rule (config_env.py) for frozen callers; mode is not version identity
    def test_frozen_adapter_type_refuses_full_tier(self):
        self.cfg["callers"]["toycaller"].update(adapter_type="frozen",
                                                adapter="callers/frozen-v2")
        with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_caller_named_frozen_without_adapter_refuses_full_tier(self):
        make_source(self.src, caller="frozen")
        self.cfg["callers"]["frozen"] = {}
        with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
            self.save(caller="frozen")
        self.assertEqual(self.save(caller="frozen", tier="dev"), "toy/frozen/1.0")

    def write_records(self, *records):
        for s, rec in zip(("cov5x_rep1", "cov5x_rep2"), records):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps(rec))

    def test_missing_mode_and_run_mode_are_consistent(self):
        base = {"caller": "toycaller", "version": "abc1234", "dirty": False}
        self.write_records(base, {**base, "mode": "run"})
        bid = self.save(version=None)
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["provenance"]["recorded_caller_version"]["mode"], "run")

    def test_records_without_mode_have_no_mode(self):
        base = {"caller": "toycaller", "version": "abc1234", "dirty": False}
        self.write_records(base, base)
        bid = self.save(version=None)
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertNotIn("mode", m["provenance"]["recorded_caller_version"])

    def test_any_non_run_mode_refuses_full_tier(self):
        base = {"caller": "toycaller", "version": "abc1234", "dirty": False}
        replay = {**base, "mode": "replay"}
        for first in ({**base, "mode": "run"}, base):  # run + replay, missing + replay
            with self.subTest(first=first):
                self.write_records(first, replay)
                with self.assertRaisesRegex(BenchError, "replay/frozen runs.*--tier dev"):
                    self.save(version=None)
        self.assertFalse((self.results / "bundles").exists())
        self.assertEqual(self.save(version=None, tier="dev"), "toy/toycaller/abc1234")

    def test_run_date_conflict_message_says_utc(self):
        self.record({"version": "abc1234", "dirty": False,
                     "recorded_at": "2026-12-01T10:00:00+00:00"})
        with self.assertRaisesRegex(BenchError, r"recorded run date 2026-12-01 \(UTC\)"):
            self.save(version=None, run_date="2026-10-07")

    def test_adapter_defaults_fill_absent_parameters(self):
        from bench.manifest import caller_params
        stated = {"adapter": "callers/relocate3-checkpoint-213a0df", "adapter_type": "relocate3",
                  "te_aligner": "blat", "genome_aligner": "bwa", "tsd": "UNK",
                  "require_both_junctions": 1}
        omitted = {k: v for k, v in stated.items() if k != "require_both_junctions"}
        self.assertEqual(caller_params(omitted, "x"), caller_params(stated, "x"))
        no_type = {k: v for k, v in omitted.items() if k != "adapter_type"}
        self.assertEqual(caller_params(no_type, "x")["require_both_junctions"], 1)
        self.assertEqual(caller_params({}, "relocate2"),
                         {"aligner": "blat", "size": 250, "mismatch": 2})
        self.assertEqual(caller_params({"adapter": "callers/relocate3"}, "x")["tsd"], "...")
        # stated values are kept, never replaced by a default
        self.assertEqual(caller_params({"size": 300}, "relocate2")["size"], 300)
        # the aligner fallback depends on the submitting shell (RT3_ALIGNER): no default
        self.assertNotIn("te_aligner", caller_params({"adapter": "callers/relocate3"}, "x"))
        self.assertEqual(caller_params({"adapter": "callers/toycaller"}, "toycaller"), {})

    def test_omitted_default_is_not_a_different_parameter_set(self):
        self.save(cfg=self.with_caller(adapter_type="relocate3", require_both_junctions=1),
                  version="1.0")
        self.assertEqual(self.save(cfg=self.with_caller(adapter_type="relocate3"),
                                   version="2.0"), "toy/toycaller/2.0")
        with self.assertRaisesRegex(BenchError, "require_both_junctions"):
            self.save(cfg=self.with_caller(adapter_type="relocate3", require_both_junctions=0),
                      version="3.0")


class NativeKeepTest(unittest.TestCase):
    """Task 7: keep-list files (native outputs + logs) and time -v files go into bundles."""

    KEEP = "# native tables\n\nraw/results/*.characTErized.txt\ndriver.log\n"
    SAMPLES = ("cov5x_rep1", "cov5x_rep2")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.repo = Path(self.tmp.name) / "repo"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src, keep=None))
        self.write_keep(self.KEEP)
        for s in self.SAMPLES:
            self.native(s, "raw/results/ALL.mPing.characTErized.txt", f"table {s}\n")
            self.native(s, "driver.log", f"log {s}\n")
        register_dataset(self.cfg, "toy", self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def write_keep(self, text, adapter="callers/toycaller"):
        path = self.repo / adapter / "keep.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def sample_dir(self, sample):
        return self.src / "runs/toy/toycaller" / sample

    def native(self, sample, rel, text):
        path = self.sample_dir(sample) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=self.src, version="1.0", tier="full", dirty=False,
                    benchmark_git_rev="f" * 40, created="2026-12-17T00:00:00+00:00",
                    repo_root=self.repo)
        args.update(kw)
        return save_bundle(**args)

    def save_warnings(self, **kw):
        warnings = []
        bid = self.save(warn=warnings.append, **kw)
        return bid, warnings

    def bdir(self, bid="toy/toycaller/1.0"):
        return self.results / "bundles" / bid

    def manifest(self, bid="toy/toycaller/1.0"):
        return json.loads((self.bdir(bid) / "manifest.json").read_text())

    def native_files(self, bid="toy/toycaller/1.0"):
        root = self.bdir(bid) / "native"
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    def test_keep_list_files_stored_gzipped_with_sha256(self):
        self.save()
        self.assertEqual(self.native_files(), [
            "cov5x_rep1/driver.log.gz", "cov5x_rep1/raw/results/ALL.mPing.characTErized.txt.gz",
            "cov5x_rep2/driver.log.gz", "cov5x_rep2/raw/results/ALL.mPing.characTErized.txt.gz"])
        stored = self.bdir() / "native/cov5x_rep1/raw/results/ALL.mPing.characTErized.txt.gz"
        self.assertEqual(stored.read_bytes(), gz_bytes(b"table cov5x_rep1\n"))  # deterministic
        m = self.manifest()
        self.assertEqual(validate_manifest(m), [])
        self.assertEqual(m["provenance"]["native_sha256"], {
            s: {"driver.log": sha256_bytes(f"log {s}\n".encode()),
                "raw/results/ALL.mPing.characTErized.txt": sha256_bytes(f"table {s}\n".encode())}
            for s in self.SAMPLES})

    def test_symlinked_file_is_skipped(self):
        outside = Path(self.tmp.name) / "outside.log"
        outside.write_text("not mine\n")
        self.write_keep(self.KEEP + "*.extra.log\n")
        for s in self.SAMPLES:
            (self.sample_dir(s) / "a.extra.log").symlink_to(outside)
            self.native(s, "b.extra.log", "real\n")
        self.save()
        files = self.native_files()
        self.assertIn("cov5x_rep1/b.extra.log.gz", files)
        self.assertNotIn("cov5x_rep1/a.extra.log.gz", files)
        self.assertNotIn("a.extra.log", self.manifest()["provenance"]["native_sha256"]["cov5x_rep1"])

    def test_symlinked_directory_is_not_followed(self):
        outside = Path(self.tmp.name) / "outside"
        (outside / "results").mkdir(parents=True)
        (outside / "results/X.characTErized.txt").write_text("outside\n")
        self.write_keep(self.KEEP + "linked/results/*.characTErized.txt\n")
        for s in self.SAMPLES:
            (self.sample_dir(s) / "linked").symlink_to(outside)
        bid, warnings = self.save_warnings(tier="dev")
        self.assertFalse(any(f.split("/", 1)[1].startswith("linked/") for f in self.native_files()))
        self.assertTrue(any("linked/results" in w for w in warnings))

    def test_only_symlink_matches_counts_as_no_match_at_full_tier(self):
        outside = Path(self.tmp.name) / "outside.log"
        outside.write_text("x\n")
        self.write_keep(self.KEEP + "only.link\n")
        for s in self.SAMPLES:
            (self.sample_dir(s) / "only.link").symlink_to(outside)
        with self.assertRaisesRegex(BenchError, "only.link"):
            self.save()

    def test_oversize_file_refused_naming_it(self):
        big = self.native("cov5x_rep2", "driver.log", "x" * 101)
        with mock.patch.object(bench.bundle, "NATIVE_MAX_BYTES", 100):
            with self.assertRaisesRegex(BenchError, re.escape(str(big))):
                self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_default_cap_is_50_mb(self):
        self.assertEqual(bench.bundle.NATIVE_MAX_BYTES, 50 * 1024 * 1024)

    def test_glob_escaping_sample_dir_refused(self):
        for glob in ("../cov5x_rep2/driver.log", "/etc/passwd", "raw/../../x"):
            with self.subTest(glob=glob):
                self.write_keep(self.KEEP + glob + "\n")
                with self.assertRaisesRegex(BenchError, "escape|outside"):
                    self.save(tier="dev")
        self.assertFalse((self.results / "bundles").exists())

    def test_glob_matching_nothing_refused_at_full_tier(self):
        self.write_keep(self.KEEP + "raw/missing.*\n")
        with self.assertRaisesRegex(BenchError, r"cov5x_rep1.*raw/missing\.\*|"
                                                r"raw/missing\.\*.*cov5x_rep1"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_glob_matching_nothing_for_one_sample_names_it(self):
        (self.sample_dir("cov5x_rep2") / "driver.log").unlink()
        with self.assertRaisesRegex(BenchError, "cov5x_rep2") as cm:
            self.save()
        self.assertIn("driver.log", str(cm.exception))
        self.assertNotIn("cov5x_rep1", str(cm.exception))

    def test_glob_matching_nothing_warns_below_full_tier(self):
        (self.sample_dir("cov5x_rep2") / "driver.log").unlink()
        for tier in ("dev", "legacy"):
            with self.subTest(tier=tier):
                bid, warnings = self.save_warnings(tier=tier, version=f"1.{tier}")
                self.assertEqual(len(warnings), 1)
                self.assertIn("cov5x_rep2", warnings[0])
                self.assertIn("driver.log", warnings[0])
                self.assertNotIn("driver.log", self.manifest(bid)["provenance"]["native_sha256"]
                                 ["cov5x_rep2"])

    def test_optional_glob_matching_nothing_only_warns_at_full_tier(self):
        self.write_keep("raw/results/*.characTErized.txt\n?driver.log\n")
        (self.sample_dir("cov5x_rep2") / "driver.log").unlink()
        bid, warnings = self.save_warnings()
        self.assertEqual(len(warnings), 1)
        self.assertIn("cov5x_rep2", warnings[0])
        self.assertIn("driver.log", warnings[0])
        self.assertNotIn("cov5x_rep1", warnings[0])
        native = self.manifest(bid)["provenance"]["native_sha256"]
        self.assertIn("driver.log", native["cov5x_rep1"])
        self.assertNotIn("driver.log", native["cov5x_rep2"])

    def test_optional_glob_present_is_kept_without_warning(self):
        self.write_keep("raw/results/*.characTErized.txt\n? driver.log\n")
        bid, warnings = self.save_warnings()
        self.assertEqual(warnings, [])
        self.assertIn("cov5x_rep2/driver.log.gz", self.native_files(bid))

    def test_required_glob_still_refused_next_to_optional(self):
        self.write_keep("?driver.log\nraw/missing.*\n")
        with self.assertRaisesRegex(BenchError, "raw/missing") as cm:
            self.save()
        self.assertNotIn("driver.log", str(cm.exception))

    def test_optional_glob_escaping_sample_dir_refused(self):
        self.write_keep(self.KEEP + "?../x\n")
        with self.assertRaisesRegex(BenchError, "escape"):
            self.save(tier="dev")

    def keep_globs(self, text):
        path = self.repo / "parse.keep.txt"
        path.write_text(text)
        return bench.bundle.read_keep_list(path)

    def test_bare_dot_line_refused(self):
        for line in (".", "./", "?.", "? ./"):
            with self.subTest(line=line):
                with self.assertRaisesRegex(BenchError, "sample run dir"):
                    self.keep_globs(f"driver.log\n{line}\n")

    def test_inline_comments_stripped(self):
        self.assertEqual(self.keep_globs("driver.log  # the driver log\n"
                                         "?x.txt\t# optional\n# whole line\n"),
                         [("driver.log", False), ("x.txt", True)])

    def test_hash_without_preceding_space_is_part_of_glob(self):
        self.assertEqual(self.keep_globs("a#b.txt\n"), [("a#b.txt", False)])

    def test_recursive_glob_refused(self):
        for line in ("**/x.txt", "raw/**", "?raw/**/y"):
            with self.subTest(line=line):
                with self.assertRaisesRegex(BenchError, r"\*\*"):
                    self.keep_globs(line + "\n")

    def test_dot_line_refused_at_save_not_index_error(self):
        self.write_keep(self.KEEP + ".\n")
        with self.assertRaisesRegex(BenchError, "keep glob"):
            self.save(tier="dev")

    def test_missing_keep_list_refused_at_full_tier(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()
        with self.assertRaisesRegex(BenchError, "keep.txt"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_missing_keep_list_warns_and_keeps_nothing(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()
        bid, warnings = self.save_warnings(tier="dev")
        self.assertEqual(len(warnings), 1)
        self.assertIn("keep.txt", warnings[0])
        self.assertFalse((self.bdir(bid) / "native").exists())
        self.assertNotIn("native_sha256", self.manifest(bid)["provenance"])

    def test_keep_list_read_from_repo_root_not_source_root(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()
        (self.src / "callers/toycaller").mkdir(parents=True)
        (self.src / "callers/toycaller/keep.txt").write_text(self.KEEP)
        bid, warnings = self.save_warnings(tier="dev")
        self.assertTrue(any("keep.txt" in w for w in warnings))
        self.assertFalse((self.bdir(bid) / "native").exists())

    def test_keep_list_follows_config_adapter(self):
        self.cfg["callers"]["toycaller"]["adapter"] = "callers/other-adapter"
        (self.repo / "callers/toycaller/keep.txt").unlink()
        self.write_keep("driver.log\n", adapter="callers/other-adapter")
        self.save()
        self.assertEqual(self.native_files(), ["cov5x_rep1/driver.log.gz",
                                               "cov5x_rep2/driver.log.gz"])

    def test_keep_list_default_adapter_is_callers_caller(self):
        del self.cfg["callers"]["toycaller"]["adapter"]
        self.save()
        self.assertIn("cov5x_rep1/driver.log.gz", self.native_files())

    def test_comment_only_keep_list_records_empty_native(self):
        self.write_keep("# nothing native\n\n")
        _, warnings = self.save_warnings()
        self.assertEqual(warnings, [])
        self.assertFalse((self.bdir() / "native").exists())
        self.assertEqual(self.manifest()["provenance"]["native_sha256"],
                         {s: {} for s in self.SAMPLES})

    def test_overlapping_globs_store_a_file_once(self):
        self.write_keep(self.KEEP + "driver.*\n")
        self.save()
        self.assertEqual(self.native_files().count("cov5x_rep1/driver.log.gz"), 1)

    def test_directories_matched_by_a_glob_are_not_files(self):
        self.write_keep("raw/*\n")
        with self.assertRaisesRegex(BenchError, "raw/\\*"):
            self.save()

    # native_keep provenance + native integrity (Task 7 review)
    def test_native_keep_recorded(self):
        self.write_keep("raw/results/*.characTErized.txt  # tables\n?driver.log\n?absent.txt\n")
        (self.sample_dir("cov5x_rep2") / "driver.log").unlink()
        keep_bytes = (self.repo / "callers/toycaller/keep.txt").read_bytes()
        self.save()
        self.assertEqual(self.manifest()["provenance"]["native_keep"], {
            "keep_list": "callers/toycaller/keep.txt",
            "sha256": sha256_bytes(keep_bytes),
            "globs": ["raw/results/*.characTErized.txt", "?driver.log", "?absent.txt"],
            "unmatched": {"cov5x_rep1": ["?absent.txt"],
                          "cov5x_rep2": ["?driver.log", "?absent.txt"]}})

    def test_native_keep_records_required_misses_below_full(self):
        self.write_keep("driver.log\n")
        (self.sample_dir("cov5x_rep2") / "driver.log").unlink()
        self.save(tier="dev")
        self.assertEqual(self.manifest()["provenance"]["native_keep"]["unmatched"],
                         {"cov5x_rep1": [], "cov5x_rep2": ["driver.log"]})

    def test_no_native_keep_without_keep_list(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()
        self.save(tier="dev")
        self.assertNotIn("native_keep", self.manifest()["provenance"])

    def test_native_keep_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*native_keep"):
            self.save(provenance={"native_keep": {}})

    def test_native_errors_clean_bundle(self):
        self.save()
        self.assertEqual(native_errors(self.bdir(), self.manifest()), [])

    def test_native_errors_flag_corrupt_missing_and_unlisted(self):
        self.save()
        native = self.bdir() / "native"
        (native / "cov5x_rep1/driver.log.gz").write_bytes(gz_bytes(b"tampered\n"))
        (native / "cov5x_rep2/driver.log.gz").unlink()
        (native / "cov5x_rep2/extra.txt.gz").write_bytes(gz_bytes(b"x\n"))
        (native / "cov5x_rep2/not_gz").write_bytes(b"x\n")
        errors = native_errors(self.bdir(), self.manifest())
        text = "\n".join(errors)
        self.assertEqual(len(errors), 4, errors)
        self.assertIn("cov5x_rep1/driver.log", text)
        self.assertIn("cov5x_rep2/driver.log", text)
        self.assertIn("cov5x_rep2/extra.txt.gz", text)
        self.assertIn("cov5x_rep2/not_gz", text)

    def test_native_errors_report_unreadable_gz(self):
        self.save()
        (self.bdir() / "native/cov5x_rep1/driver.log.gz").write_bytes(b"not gzip")
        path = self.bdir() / "native/cov5x_rep2/driver.log.gz"
        path.write_bytes(path.read_bytes()[:-12])
        errors = native_errors(self.bdir(), self.manifest())
        self.assertEqual(len(errors), 2, errors)
        self.assertTrue(all("unreadable" in e for e in errors), errors)

    def test_time_v_errors_report_unreadable_gz(self):
        (self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.time-v.txt"
         ).write_text("Elapsed: 1\n")
        self.save()
        (self.bdir() / "resources/time-v/cov5x_rep1.txt.gz").write_bytes(b"not gzip")
        errors = kept_file_errors(self.bdir(), self.manifest())
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("unreadable", errors[0])

    def test_native_errors_files_without_native_sha256(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()
        self.save(tier="dev")
        self.assertEqual(native_errors(self.bdir(), self.manifest()), [])
        (self.bdir() / "native/cov5x_rep1").mkdir(parents=True)
        (self.bdir() / "native/cov5x_rep1/x.gz").write_bytes(gz_bytes(b"x"))
        self.assertEqual(len(native_errors(self.bdir(), self.manifest())), 1)

    def test_native_errors_bad_shape(self):
        self.save()
        m = self.manifest()
        for bad in ("x", {"cov5x_rep1": "x"}, {"nosuch": {}}, {"cov5x_rep1": {"../x": "a" * 64}},
                    {"cov5x_rep1": {"driver.log": "nothex"}}):
            with self.subTest(bad=bad):
                m["provenance"]["native_sha256"] = bad
                self.assertTrue(native_errors(self.bdir(), m))

    def test_bench_check_reports_native_errors(self):
        from bench import runs
        runs.new_run(self.results, "2026-12-17-x", title="x", created="t")
        md = self.results / "runs/2026-12-17-x/run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "x"))
        self.save(run_id="2026-12-17-x")
        self.assertEqual(runs.check_runs(self.results), [])
        (self.bdir() / "native/cov5x_rep1/driver.log.gz").write_bytes(gz_bytes(b"bad\n"))
        errors = runs.check_runs(self.results)
        self.assertEqual(len(errors), 1)
        self.assertIn("cov5x_rep1/driver.log", errors[0])

    def test_time_v_copied_when_present(self):
        res = self.src / "reports/datasets/toy/resources/toycaller"
        (res / "cov5x_rep1.time-v.txt").write_text("Maximum resident set size (kbytes): 1\n")
        self.save()
        files = sorted(p.name for p in (self.bdir() / "resources/time-v").iterdir())
        self.assertEqual(files, ["cov5x_rep1.txt.gz"])
        self.assertEqual(read_content(self.bdir() / "resources/time-v/cov5x_rep1.txt.gz"),
                         b"Maximum resident set size (kbytes): 1\n")

    def write_time_v(self, sample, text):
        res = self.src / "reports/datasets/toy/resources/toycaller"
        (res / f"{sample}.time-v.txt").write_text(text)

    def test_time_v_sha256_recorded(self):
        self.write_time_v("cov5x_rep1", "rss 1\n")
        self.save()
        self.assertEqual(self.manifest()["provenance"]["time_v_sha256"],
                         {"cov5x_rep1": sha256_bytes(b"rss 1\n")})
        self.assertEqual(kept_file_errors(self.bdir(), self.manifest()), [])

    def test_time_v_sha256_empty_without_files(self):
        self.save()
        self.assertEqual(self.manifest()["provenance"]["time_v_sha256"], {})

    def test_time_v_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*time_v_sha256"):
            self.save(provenance={"time_v_sha256": {}})

    def test_time_v_errors(self):
        self.write_time_v("cov5x_rep1", "rss 1\n")
        self.write_time_v("cov5x_rep2", "rss 2\n")
        self.save()
        tv = self.bdir() / "resources/time-v"
        (tv / "cov5x_rep1.txt.gz").write_bytes(gz_bytes(b"tampered\n"))
        (tv / "cov5x_rep2.txt.gz").unlink()
        (tv / "extra.txt.gz").write_bytes(gz_bytes(b"x"))
        errors = kept_file_errors(self.bdir(), self.manifest())
        text = "\n".join(errors)
        self.assertEqual(len(errors), 3, errors)
        for name in ("cov5x_rep1.txt.gz", "cov5x_rep2.txt.gz", "extra.txt.gz"):
            self.assertIn(name, text)

    def test_time_v_absent_key_accepted(self):
        self.write_time_v("cov5x_rep1", "rss 1\n")
        self.save()
        m = self.manifest()
        del m["provenance"]["time_v_sha256"]
        self.assertEqual(kept_file_errors(self.bdir(), m), [])

    def test_bench_check_reports_time_v_errors(self):
        from bench import runs
        runs.new_run(self.results, "2026-12-17-x", title="x", created="t")
        md = self.results / "runs/2026-12-17-x/run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "x"))
        self.write_time_v("cov5x_rep1", "rss 1\n")
        self.save(run_id="2026-12-17-x")
        (self.bdir() / "resources/time-v/cov5x_rep1.txt.gz").write_bytes(gz_bytes(b"bad"))
        errors = runs.check_runs(self.results)
        self.assertEqual(len(errors), 1)
        self.assertIn("time-v", errors[0])

    def test_no_time_v_dir_without_time_v_files(self):
        self.save()
        self.assertFalse((self.bdir() / "resources").exists())

    def test_dry_run_checks_and_writes_nothing(self):
        self.assertEqual(self.save(dry_run=True), "toy/toycaller/1.0")
        self.assertFalse((self.results / "bundles").exists())
        self.write_keep(self.KEEP + "raw/missing.*\n")
        with self.assertRaisesRegex(BenchError, "raw/missing"):
            self.save(dry_run=True)

    def test_native_sha256_is_reserved_provenance(self):
        with self.assertRaisesRegex(BenchError, "reserved.*native_sha256"):
            self.save(provenance={"native_sha256": {}})

    def test_rescore_ignores_native_files(self):
        self.save()
        self.assertEqual(rescore(self.results, check=True), [])



class RepoKeepListsTest(unittest.TestCase):
    """The adapters that write native tables ship a parseable keep list."""

    def test_adapter_keep_lists_parse(self):
        for adapter in ("relocate2", "relocate3", "relocate3-checkpoint-213a0df",
                        "relocate3-longread", "relocate3-replay"):
            with self.subTest(adapter=adapter):
                globs = bench.bundle.read_keep_list(ROOT / "callers" / adapter / "keep.txt")
                self.assertTrue(any(("characTErized.txt" in g or g.endswith("characTErized.*"))
                                    and not optional for g, optional in globs), globs)

    def keep(self, adapter):
        return dict(bench.bundle.read_keep_list(ROOT / "callers" / adapter / "keep.txt"))

    def test_replay_keeps_replay_source(self):
        self.assertIs(self.keep("relocate3-replay")["replay_source.txt"], False)

    def test_frozen_keeps_frozen_source(self):
        self.assertEqual(self.keep("frozen"), {"frozen_source.tsv": False})

    def test_longread_optional_timing_and_ref_absence(self):
        globs = self.keep("relocate3-longread")
        self.assertIs(globs["raw/results/timing.tsv"], True)
        self.assertIs(globs["raw/results/ALL.*.ref_absence.txt"], True)
        self.assertIs(globs["raw/results/ALL.*.all_nonref_insert.characTErized.*"], False)

    def test_relocate2_driver_log_optional_tables_required(self):
        globs = dict(bench.bundle.read_keep_list(ROOT / "callers/relocate2/keep.txt"))
        self.assertIs(globs["relocate2.driver.log"], True)
        tables = [g for g in globs if "results/" in g]
        self.assertTrue(tables)
        self.assertTrue(all(globs[g] is False for g in tables), globs)


class TruthlessSaveTest(unittest.TestCase):
    """Bundles of truth = false datasets: calls, resources and native files, no scores."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        make_source(self.src)
        self.cfg = load_config(add_truthless_dataset(self.src))
        register_dataset(self.cfg, "toyreal", self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toyreal", caller="toycaller",
                    results_root=self.results, source_root=self.src, version="1.0",
                    tier="full", dirty=False, benchmark_git_rev="f" * 40,
                    created="2026-12-18T00:00:00+00:00", repo_root=self.src)
        args.update(kw)
        return save_bundle(**args)

    def bdir(self, bid="toyreal/toycaller/1.0"):
        return self.results / "bundles" / bid

    def test_save_writes_truthless_bundle_without_scores(self):
        bid = self.save()
        self.assertEqual(bid, "toyreal/toycaller/1.0")
        m = json.loads((self.bdir() / "manifest.json").read_text())
        self.assertEqual(validate_manifest(m), [])
        self.assertIs(m["truthless"], True)
        self.assertEqual(m["truth_sha256"], {})
        self.assertEqual(m["samples"], ["LINE_A", "LINE_B"])
        self.assertEqual(sorted(p.name for p in (self.bdir() / "calls").iterdir()),
                         ["LINE_A.tsv.gz", "LINE_B.tsv.gz"])
        self.assertEqual(read_content(self.bdir() / "calls/LINE_A.tsv.gz"),
                         (self.src / "runs/toyreal/toycaller/LINE_A/calls.normalized.tsv"
                          ).read_bytes())
        _, res = parse_tsv((self.bdir() / "resources.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in res], ["LINE_A", "LINE_B"])
        self.assertFalse((self.bdir() / "scores").exists())
        self.assertEqual(m["provenance"]["native_sha256"], {"LINE_A": {}, "LINE_B": {}})
        self.assertEqual(kept_file_errors(self.bdir(), m), [])

    def test_truth_dataset_bundle_has_no_truthless_key(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        m = json.loads((self.bdir(self.save(dataset="toy")) / "manifest.json").read_text())
        self.assertNotIn("truthless", m)

    def test_missing_sample_refused(self):
        (self.src / "runs/toyreal/toycaller/LINE_B/calls.normalized.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "incomplete run.*LINE_B"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_full_tier_needs_resources_dev_does_not(self):
        (self.src / "reports/datasets/toyreal/resources/toycaller/LINE_A.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "resource rows"):
            self.save()
        _, res = parse_tsv((self.bdir(self.save(tier="dev")) / "resources.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in res], ["LINE_B"])

    def test_full_tier_needs_keep_list(self):
        (self.src / "callers/toycaller/keep.txt").unlink()
        with self.assertRaisesRegex(BenchError, "keep list"):
            self.save()

    def test_time_v_files_kept(self):
        tv = self.src / "reports/datasets/toyreal/resources/toycaller/LINE_A.time-v.txt"
        tv.write_text("Maximum resident set size (kbytes): 2000\n")
        m = json.loads((self.bdir(self.save()) / "manifest.json").read_text())
        self.assertEqual(m["provenance"]["time_v_sha256"],
                         {"LINE_A": sha256_bytes(tv.read_bytes())})

    def test_needs_no_scoring_config(self):
        del self.cfg["scoring"]
        warnings = []
        self.save(warn=warnings.append)
        self.assertEqual(warnings, [])

    def test_replay_refused_at_full_tier(self):
        self.cfg["callers"]["toycaller"]["replay_manifest"] = "replay.tsv"
        with self.assertRaisesRegex(BenchError, "replay"):
            self.save()

    def test_dry_run_writes_nothing(self):
        with mock.patch("bench.bundle.compute_scores") as scores:
            self.assertEqual(self.save(dry_run=True), "toyreal/toycaller/1.0")
        scores.assert_not_called()
        self.assertFalse((self.results / "bundles").exists())


if __name__ == "__main__":
    unittest.main()
