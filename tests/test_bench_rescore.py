# tests/test_bench_rescore.py
import json
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.datasets import load_dataset, register_dataset
from bench.io import BenchError, gz_bytes, json_bytes, parse_tsv, sha256_bytes
from bench.rescore import compute_scores, scoring_version
from lib.config import load_config

ROOT = Path(__file__).resolve().parents[1]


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
        "bundle_id": f"toy/{caller}/1.0", "dataset": "toy", "caller": caller,
        "samples": sorted(ds["truth"]), "truth_sha256": dict(ds["truth"]),
        "calls_sha256": calls}))
    return bdir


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
        out = compute_scores(self.results, self.bdir, ROOT)
        self.assertEqual(sorted(out), ["correctness.tsv", "precision.tsv", "scoring.json"])
        _, prec = parse_tsv(out["precision.tsv"])
        self.assertEqual([(r["sample"], r["coverage"], r["overall_precision"]) for r in prec],
                         [("cov5x_rep1", "5", "0.5"), ("cov5x_rep2", "5", "0.5")])
        _, corr = parse_tsv(out["correctness.tsv"])
        recall = {(r["sample"], r["biological_class"]): r["detection_recall"] for r in corr}
        self.assertEqual(recall[("cov5x_rep1", "homozygous")], "1.0")
        self.assertEqual(recall[("cov5x_rep1", "heterozygous")], "0.0")
        meta = json.loads(out["scoring.json"])
        self.assertEqual(meta["coordinate_policy"], "tsd-interval")
        self.assertEqual(meta["scoring_version"], scoring_version(ROOT))

    def test_deterministic(self):
        self.assertEqual(compute_scores(self.results, self.bdir, ROOT),
                         compute_scores(self.results, self.bdir, ROOT))

    def test_tampered_calls_refuse(self):
        (self.bdir / "calls/cov5x_rep1.tsv.gz").write_bytes(gz_bytes(b"chrom\n"))
        with self.assertRaisesRegex(BenchError, "checksum"):
            compute_scores(self.results, self.bdir, ROOT)


if __name__ == "__main__":
    unittest.main()
