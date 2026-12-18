# tests/test_bench_datasets.py
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source, write_tsv
from bench.datasets import load_dataset, register_dataset, scoring_params, truth_bytes
from bench.io import BenchError, parse_tsv, sha256_bytes
from lib.config import load_config


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src))

    def tearDown(self):
        self.tmp.cleanup()

    def test_register_writes_truth_samples_and_scoring(self):
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "registered")
        root = self.results / "datasets/toy"
        meta = json.loads((root / "dataset.json").read_text())
        self.assertEqual(meta["scoring"], {"match_window": 10, "coordinate_policy": "tsd-interval"})
        self.assertIsNone(meta["doi"])
        # identical per-sample truth is stored once
        self.assertEqual(len(list((root / "truth").iterdir())), 1)
        # read paths are dropped from samples.tsv
        self.assertEqual((root / "samples.tsv").read_text().splitlines()[0], "sample\tcoverage\treplicate")

    def test_reregister_identical_is_unchanged(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "unchanged")

    def test_reregister_with_hand_edited_doi_is_unchanged(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        p = self.results / "datasets/toy/dataset.json"
        meta = json.loads(p.read_text())
        meta["doi"] = "10.5281/zenodo.1"
        p.write_text(json.dumps(meta))
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "unchanged")

    def test_reregister_with_different_scoring_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        self.cfg["scoring"]["coordinate_policy"] = "legacy"
        with self.assertRaisesRegex(BenchError, "scoring"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_reregister_with_changed_truth_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        p = self.src / "truth/toy/per_sample/cov5x_rep1.tsv"
        p.write_text(p.read_text() + "E3\tChr2\t1\tmPing\t\t\t\t\thomozygous\t1.0\t1.0\t+\tTTA\t3\n")
        with self.assertRaisesRegex(BenchError, "different"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_missing_truth_refuses(self):
        (self.src / "truth/toy/per_sample/cov5x_rep2.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "per-sample truth"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_load_and_truth_bytes(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        ds = load_dataset(self.results, "toy")
        self.assertEqual(sorted(ds["truth"]), ["cov5x_rep1", "cov5x_rep2"])
        self.assertEqual(truth_bytes(ds, "cov5x_rep1"),
                         (self.src / "truth/toy/per_sample/cov5x_rep1.tsv").read_bytes())

    def test_load_unregistered_refuses(self):
        with self.assertRaisesRegex(BenchError, "dataset-add"):
            load_dataset(self.results, "toy")


    def _refuses_scoring(self, scoring, pattern):
        self.cfg["scoring"] = scoring
        with self.assertRaisesRegex(BenchError, pattern):
            register_dataset(self.cfg, "toy", self.results, self.src)
        self.assertFalse((self.results / "datasets/toy").exists())

    def test_invalid_coordinate_policy_refuses(self):
        self._refuses_scoring({"match_window": 10, "coordinate_policy": "fuzzy"},
                              "coordinate_policy")

    def test_invalid_match_window_refuses(self):
        for bad in (-1, True, "10", 10.0):
            with self.subTest(match_window=bad):
                self._refuses_scoring({"match_window": bad, "coordinate_policy": "legacy"},
                                      "match_window")

    def test_missing_match_window_refuses(self):
        self._refuses_scoring({"coordinate_policy": "legacy"}, "match_window")

    def test_missing_coordinate_policy_refuses(self):
        # registration fixes scoring forever: the policy must be stated, not defaulted
        self._refuses_scoring({"match_window": 0}, "coordinate_policy")

    def test_repo_default_config_states_tsd_interval(self):
        cfg = load_config(Path(__file__).resolve().parents[1] / "config/benchmark.toml")
        self.assertEqual(scoring_params(cfg),
                         {"match_window": 10, "coordinate_policy": "tsd-interval"})

    def test_missing_truth_root_defaults_to_truth(self):
        del self.cfg["run"]["truth_root"]
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "registered")

    def test_non_bool_truth_flag_refuses(self):
        self.cfg["datasets"]["toy"]["truth"] = "yes"
        with self.assertRaisesRegex(BenchError, "truth must be"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_empty_truth_file_refuses(self):
        (self.src / "truth/toy/per_sample/cov5x_rep2.tsv").write_bytes(b"")
        with self.assertRaisesRegex(BenchError, "empty"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_corrupt_dataset_json_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        (self.results / "datasets/toy/dataset.json").write_text("{not json")
        with self.assertRaisesRegex(BenchError, "dataset.json"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_different_truths_stored_separately(self):
        p = self.src / "truth/toy/per_sample/cov5x_rep2.tsv"
        p.write_text(p.read_text() + "E3\tChr2\t100\tmPing\t\t\t\t\thomozygous\t1.0\t1.0\t+\tTTA\t3\n")
        register_dataset(self.cfg, "toy", self.results, self.src)
        root = self.results / "datasets/toy"
        self.assertEqual(len(list((root / "truth").iterdir())), 2)
        ds = load_dataset(self.results, "toy")
        for s in ("cov5x_rep1", "cov5x_rep2"):
            src = (self.src / f"truth/toy/per_sample/{s}.tsv").read_bytes()
            self.assertEqual(ds["truth"][s], sha256_bytes(src))
            self.assertEqual(truth_bytes(ds, s), src)

    def test_digest_prefix_collision_refuses(self):
        p = self.src / "truth/toy/per_sample/cov5x_rep2.tsv"
        p.write_text(p.read_text() + "E3\tChr2\t100\tmPing\t\t\t\t\thomozygous\t1.0\t1.0\t+\tTTA\t3\n")

        def colliding(data):
            return "0" * 16 + sha256_bytes(data)[16:]

        with mock.patch("bench.datasets.sha256_bytes", side_effect=colliding):
            with self.assertRaisesRegex(BenchError, "prefix"):
                register_dataset(self.cfg, "toy", self.results, self.src)


class TruthlessRegisterTest(unittest.TestCase):
    """truth = false datasets: samples from the panel manifest, no truth, no scoring."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        make_source(self.src)
        self.cfg = load_config(add_truthless_dataset(self.src))
        self.root = self.results / "datasets/toyreal"

    def tearDown(self):
        self.tmp.cleanup()

    def register(self):
        return register_dataset(self.cfg, "toyreal", self.results, self.src)

    def test_register_writes_samples_only(self):
        self.assertEqual(self.register(), "registered")
        meta = json.loads((self.root / "dataset.json").read_text())
        self.assertIs(meta["truth"], False)
        self.assertIsNone(meta["scoring"])
        self.assertEqual(meta["read_type"], "short")
        self.assertEqual(meta["source_panel_root"], "panels/toyreal")
        # short-read rows get read_type/platform filled as combine_reports --no-truth does
        self.assertEqual((self.root / "samples.tsv").read_text(),
                         "sample\tcoverage\treplicate\tplatform\tread_type\n"
                         "LINE_A\t0\t1\tillumina\tshort\nLINE_B\t0\t1\tillumina\tshort\n")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()),
                         ["dataset.json", "samples.tsv"])

    def test_relative_panel_root_resolves_against_source_root(self):
        # the cwd is not the source root: a cwd-relative read would fail
        self.assertNotEqual(Path.cwd().resolve(), self.src.resolve())
        self.assertEqual(self.register(), "registered")

    def test_absolute_panel_root(self):
        self.cfg["datasets"]["toyreal"]["panel_root"] = str(self.src / "panels/toyreal")
        self.assertEqual(self.register(), "registered")

    def test_long_read_keeps_platform_and_read_type(self):
        cfg = load_config(add_truthless_dataset(self.src, dataset="toyont", read_type="ont-hq"))
        register_dataset(cfg, "toyont", self.results, self.src)
        header = (self.results / "datasets/toyont/samples.tsv").read_text().splitlines()[0]
        self.assertEqual(header, "sample\tcoverage\treplicate\tplatform\tread_type")

    def test_no_scoring_needed(self):
        del self.cfg["scoring"]
        self.assertEqual(self.register(), "registered")

    def test_reregister_identical_is_unchanged(self):
        self.register()
        self.assertEqual(self.register(), "unchanged")

    def test_changed_sample_list_refuses(self):
        self.register()
        panel = self.src / "panels/toyreal/panel_manifest.tsv"
        panel.write_text(panel.read_text() + "LINE_C\t0\t1\tr1.fq\tr2.fq\n")
        with self.assertRaisesRegex(BenchError, "different samples.tsv"):
            self.register()

    def test_flip_truth_to_truthless_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        self.cfg["datasets"]["toy"].update(truth=False, panel_root="panels/toyreal")
        with self.assertRaisesRegex(BenchError, "truth = true"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_flip_truthless_to_truth_refuses(self):
        self.register()
        self.cfg["datasets"]["toyreal"]["truth"] = True
        tdir = self.src / "truth/toyreal"
        write_tsv(tdir / "samples.tsv", ["sample", "coverage", "replicate"],
                  [["LINE_A", "0", "1"], ["LINE_B", "0", "1"]])
        for s in ("LINE_A", "LINE_B"):
            write_tsv(tdir / f"per_sample/{s}.tsv", ["event_id"], [["E1"]])
        with self.assertRaisesRegex(BenchError, "truth = false"):
            self.register()

    def test_missing_panel_manifest_refuses(self):
        (self.src / "panels/toyreal/panel_manifest.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "panel manifest"):
            self.register()
        self.assertFalse(self.root.exists())

    def test_missing_panel_root_refuses(self):
        del self.cfg["datasets"]["toyreal"]["panel_root"]
        with self.assertRaisesRegex(BenchError, "panel_root"):
            self.register()

    def test_invalid_panel_manifest_refuses(self):
        (self.src / "panels/toyreal/panel_manifest.tsv").write_text(
            "sample\tcoverage\treplicate\tr1\tr2\nLINE_A\t0\t1\t\t\n")
        with self.assertRaisesRegex(BenchError, "r1"):
            self.register()

    def test_short_read_fill_matches_combine_reports(self):
        from scoring.combine_reports import _write_truthless_samples
        self.register()
        out = Path(self.tmp.name) / "combined_samples.tsv"
        _write_truthless_samples(self.src / "panels/toyreal", "short", out)
        _, pipeline = parse_tsv(out.read_bytes())
        _, registered = parse_tsv((self.root / "samples.tsv").read_bytes())
        by_sample = {r["sample"]: r for r in pipeline}
        for row in registered:
            for field, value in row.items():
                self.assertEqual(by_sample[row["sample"]][field], value, field)

    def test_short_read_fill_keeps_stated_platform(self):
        panel = self.src / "panels/toyreal/panel_manifest.tsv"
        lines = panel.read_text().splitlines()
        panel.write_text("\n".join([lines[0] + "\tplatform"]
                                   + [line + "\tbgiseq" for line in lines[1:]]) + "\n")
        self.register()
        _, rows = parse_tsv((self.root / "samples.tsv").read_bytes())
        self.assertEqual({r["platform"] for r in rows}, {"bgiseq"})

    def test_missing_dataset_json_named(self):
        self.register()
        (self.root / "dataset.json").unlink()
        with self.assertRaisesRegex(BenchError, "dataset.json is missing"):
            self.register()

    def test_panel_manifest_provenance_recorded_not_compared(self):
        self.register()
        panel = self.src / "panels/toyreal/panel_manifest.tsv"
        meta = json.loads((self.root / "dataset.json").read_text())
        self.assertEqual(meta["source_panel_manifest"], str(panel.resolve()))
        self.assertEqual(meta["source_panel_manifest_sha256"],
                         sha256_bytes(panel.read_bytes()))
        # a read path changes (same samples): provenance differs, registration unchanged
        panel.write_text(panel.read_text().replace("reads/LINE_A", "moved/LINE_A"))
        self.assertEqual(self.register(), "unchanged")

    def test_load_dataset_shape(self):
        self.register()
        ds = load_dataset(self.results, "toyreal")
        self.assertEqual(ds["truth"], {})
        self.assertIs(ds["truthless"], True)
        self.assertEqual(ds["samples"], ["LINE_A", "LINE_B"])
        self.assertIsNone(ds["meta"]["scoring"])

    def test_truth_dataset_load_shape_unchanged(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        ds = load_dataset(self.results, "toy")
        self.assertIs(ds["truthless"], False)
        self.assertEqual(ds["samples"], ["cov5x_rep1", "cov5x_rep2"])
        self.assertEqual(sorted(ds["truth"]), ds["samples"])


if __name__ == "__main__":
    unittest.main()
