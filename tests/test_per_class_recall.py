"""Per-class recall analysis (read-only; scripts/per_class_recall.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.per_class_recall import (class_of, gap_decomposition, pooled_by,
                                      rank_changes)


def row(sample, cls, cf, truth, det, platform="hifi", cov="5"):
    return {"sample": sample, "biological_class": cls, "cellular_fraction": cf,
            "truth_events": str(truth), "detected_events": str(det),
            "platform": platform, "coverage": cov}


class ClassTest(unittest.TestCase):
    def test_class_labels(self):
        self.assertEqual(class_of(row("s", "homozygous", "1.0", 1, 1)), "homozygous")
        self.assertEqual(class_of(row("s", "heterozygous", "1.0", 1, 1)), "heterozygous")
        self.assertEqual(class_of(row("s", "somatic_insertion", "0.1", 1, 1)),
                         "somatic_cf0.1")
        with self.assertRaises(ValueError):
            class_of(row("s", "mystery", "1.0", 1, 1))


class PooledTest(unittest.TestCase):
    rows = [row("a", "homozygous", "1.0", 10, 9), row("a", "somatic_insertion", "0.1", 10, 1),
            row("b", "homozygous", "1.0", 10, 7), row("b", "somatic_insertion", "0.1", 10, 3)]

    def test_pooled_and_median_by_class(self):
        out = pooled_by(self.rows, lambda r: class_of(r))
        self.assertEqual(out["homozygous"], {"truth": 20, "tp": 16, "recall": 0.8,
                                             "median_sample_recall": 0.8})
        self.assertEqual(out["somatic_cf0.1"]["tp"], 4)
        self.assertAlmostEqual(out["somatic_cf0.1"]["median_sample_recall"], 0.2)

    def test_group_somatic_vs_germline(self):
        out = pooled_by(self.rows, lambda r: "somatic" if class_of(r).startswith("somatic")
                        else "germline")
        self.assertEqual((out["germline"]["truth"], out["somatic"]["tp"]), (20, 4))


class GapTest(unittest.TestCase):
    def test_gap_shares_sum_to_one(self):
        ref = {"germline": {"truth": 100, "tp": 90}, "somatic": {"truth": 100, "tp": 50}}
        other = {"germline": {"truth": 100, "tp": 80}, "somatic": {"truth": 100, "tp": 10}}
        g = gap_decomposition(ref, other)
        self.assertAlmostEqual(g["total_gap"], 0.25)            # (140-90)/200
        self.assertAlmostEqual(g["share"]["somatic"], 0.8)       # 40 of 50 missed TPs
        self.assertAlmostEqual(sum(g["share"].values()), 1.0)


class RankTest(unittest.TestCase):
    def test_rank_change_flagged(self):
        pooled = {"A": 0.8, "B": 0.5, "C": 0.3}
        cells = {"homozygous": {"A": 0.9, "B": 0.95, "C": 0.2},
                 "heterozygous": {"A": 0.9, "B": 0.6, "C": 0.1}}
        ch = rank_changes(pooled, cells)
        self.assertEqual(list(ch), ["homozygous"])
        self.assertEqual(ch["homozygous"], ["B", "A", "C"])

    def test_ties_are_not_rank_changes(self):
        # pooled order B > A, but A is listed first: a tie must not be read as A > B
        pooled = {"A": 0.670, "B": 0.671, "C": 0.3}
        cells = {"tie": {"A": 0.99, "B": 0.99, "C": 0.5},
                 "swap": {"A": 0.20, "B": 0.10, "C": 0.0}}
        self.assertEqual(list(rank_changes(pooled, cells)), ["swap"])


class BootstrapTest(unittest.TestCase):
    rows = [row(s, "homozygous", "1.0", 10, d) for s, d in
            (("a", 10), ("b", 8), ("c", 6), ("d", 9))]

    def test_sample_bootstrap_brackets_pooled_and_is_seeded(self):
        from scripts.per_class_recall import bootstrap_recall
        lo, hi = bootstrap_recall(self.rows, n=500, seed=1)
        self.assertLessEqual(lo, 33 / 40)
        self.assertGreaterEqual(hi, 33 / 40)
        self.assertEqual((lo, hi), bootstrap_recall(self.rows, n=500, seed=1))

    def test_identical_samples_give_zero_width(self):
        from scripts.per_class_recall import bootstrap_recall
        same = [row(s, "homozygous", "1.0", 10, 7) for s in "abcd"]
        self.assertEqual(bootstrap_recall(same, n=200, seed=1), (0.7, 0.7))

    def test_paired_difference(self):
        from scripts.per_class_recall import bootstrap_diff
        other = [dict(r, detected_events=str(int(r["detected_events"]) - 1)) for r in self.rows]
        self.assertEqual(bootstrap_diff(self.rows, self.rows, n=200, seed=1), (0.0, 0.0))
        lo, hi = bootstrap_diff(self.rows, other, n=200, seed=1)   # always +1 per sample
        self.assertAlmostEqual(lo, 0.1)
        self.assertAlmostEqual(hi, 0.1)


if __name__ == "__main__":
    unittest.main()
