# tests/test_bench_datasets.py
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.datasets import load_dataset, register_dataset, truth_bytes
from bench.io import BenchError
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


if __name__ == "__main__":
    unittest.main()
