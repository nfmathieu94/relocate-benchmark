import csv, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scoring.compare_callers import main


HEADER = [
    "caller", "sample", "coverage", "replicate", "biological_class",
    "cellular_fraction", "expected_vaf",
    "truth_events", "detected_events", "detection_recall",
    "status_correct_events", "status_accuracy_given_detected",
    "tsd_exact_events", "false_positive_calls", "class_call_share",
]


def _row(caller, cls, recall, cell_frac="1.0"):
    return {
        "caller": caller, "sample": "cov5x_rep1", "coverage": "5", "replicate": "1",
        "biological_class": cls, "cellular_fraction": cell_frac, "expected_vaf": "1.0",
        "truth_events": "10", "detected_events": "5",
        "detection_recall": recall, "status_correct_events": "5",
        "status_accuracy_given_detected": "1.0", "tsd_exact_events": "5",
        "false_positive_calls": "2", "class_call_share": "0.7",
    }


class TestCompareCallers(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.corr = self.d / "correctness.tsv"
        with open(self.corr, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=HEADER, delimiter="\t")
            w.writeheader()
            w.writerows([
                _row("relocate2", "homozygous", "0.5"),
                _row("relocate3", "homozygous", "0.9"),
                _row("relocate2", "heterozygous", "0.4"),
                _row("relocate3", "heterozygous", "0.6"),
            ])

    def test_pivot_and_delta(self):
        rc = main(["--correctness", str(self.corr), "--outdir", str(self.d)])
        self.assertEqual(rc, 0)
        out = self.d / "head_to_head.tsv"
        with open(out) as fh:
            rows = list(csv.DictReader(fh, delimiter="\t"))
        self.assertEqual(len(rows), 2)
        # output columns start with coverage, replicate, biological_class, cellular_fraction
        header = out.read_text().splitlines()[0].split("\t")
        self.assertEqual(header[:4], ["coverage", "replicate", "biological_class", "cellular_fraction"])
        by_class = {r["biological_class"]: r for r in rows}
        hom = by_class["homozygous"]
        self.assertEqual(hom["cellular_fraction"], "1.0")
        self.assertEqual(hom["relocate2_detection_recall"], "0.5")
        self.assertEqual(hom["relocate3_detection_recall"], "0.9")
        self.assertIn("relocate2_status_accuracy_given_detected", hom)
        # precision is no longer a per-class metric
        self.assertNotIn("relocate2_precision", hom)
        # delta column present (unordered pair, alpha order relocate2 < relocate3)
        delta_col = "relocate2_minus_relocate3_recall"
        self.assertIn(delta_col, hom)
        self.assertAlmostEqual(float(hom[delta_col]), 0.5 - 0.9, places=6)
        het = by_class["heterozygous"]
        self.assertAlmostEqual(float(het[delta_col]), 0.4 - 0.6, places=6)

    def test_cellular_fraction_keys_rows(self):
        # somatic events at two cellular fractions must yield SEPARATE pivot rows
        corr = self.d / "c_cf.tsv"
        with open(corr, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=HEADER, delimiter="\t")
            w.writeheader()
            w.writerows([
                _row("relocate2", "somatic_insertion", "0.2", cell_frac="0.1"),
                _row("relocate3", "somatic_insertion", "0.3", cell_frac="0.1"),
                _row("relocate2", "somatic_insertion", "0.6", cell_frac="0.4"),
                _row("relocate3", "somatic_insertion", "0.8", cell_frac="0.4"),
            ])
        rc = main(["--correctness", str(corr), "--outdir", str(self.d)])
        self.assertEqual(rc, 0)
        with open(self.d / "head_to_head.tsv") as fh:
            rows = list(csv.DictReader(fh, delimiter="\t"))
        self.assertEqual(len(rows), 2)
        by_cf = {r["cellular_fraction"]: r for r in rows}
        self.assertEqual(set(by_cf), {"0.1", "0.4"})
        self.assertEqual(by_cf["0.1"]["relocate2_detection_recall"], "0.2")
        self.assertEqual(by_cf["0.4"]["relocate3_detection_recall"], "0.8")

    def test_missing_cell_blank(self):
        # relocate3 missing for a class -> its columns blank, delta blank
        corr = self.d / "c2.tsv"
        with open(corr, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=HEADER, delimiter="\t")
            w.writeheader()
            w.writerows([
                _row("relocate2", "homozygous", "0.5"),
                _row("relocate3", "heterozygous", "0.6"),
            ])
        rc = main(["--correctness", str(corr), "--outdir", str(self.d)])
        self.assertEqual(rc, 0)
        with open(self.d / "head_to_head.tsv") as fh:
            rows = list(csv.DictReader(fh, delimiter="\t"))
        by_class = {r["biological_class"]: r for r in rows}
        self.assertEqual(by_class["homozygous"]["relocate3_detection_recall"], "")
        self.assertEqual(by_class["homozygous"]["relocate2_minus_relocate3_recall"], "")

    def test_te_group_is_part_of_the_pivot_key(self):
        corr = self.d / "c_te.tsv"
        header = HEADER + ["te_group", "te_class", "te_order", "te_superfamily"]
        rows = []
        for group, recall in (("LINE", "0.4"), ("SINE", "0.8")):
            for caller in ("relocate2", "relocate3"):
                row = _row(caller, "homozygous", recall)
                row.update(
                    te_group=group,
                    te_class="Class_I",
                    te_order=group,
                    te_superfamily=group,
                )
                rows.append(row)
        with open(corr, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=header, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
        self.assertEqual(
            main(["--correctness", str(corr), "--outdir", str(self.d)]), 0
        )
        with open(self.d / "head_to_head.tsv") as fh:
            result = list(csv.DictReader(fh, delimiter="\t"))
        self.assertEqual(len(result), 2)
        self.assertEqual({row["te_group"] for row in result}, {"LINE", "SINE"})

    def test_divergence_is_part_of_the_pivot_key(self):
        corr = self.d / "c_divergence.tsv"
        header = HEADER + ["divergence_percent", "divergence_replicate"]
        rows = []
        for divergence, recall in (("0", "0.9"), ("20", "0.3")):
            for caller in ("relocate2", "relocate3"):
                row = _row(caller, "homozygous", recall)
                row["divergence_percent"] = divergence
                row["divergence_replicate"] = "1"
                rows.append(row)
        with corr.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
        self.assertEqual(
            main(["--correctness", str(corr), "--outdir", str(self.d)]), 0
        )
        with (self.d / "head_to_head.tsv").open() as handle:
            result = list(csv.DictReader(handle, delimiter="\t"))
        self.assertEqual(len(result), 2)
        self.assertEqual(
            {row["divergence_percent"] for row in result}, {"0", "20"}
        )

    def test_platform_is_part_of_the_pivot_key(self):
        # Long-read tables mix ONT-HQ and HiFi at the same coverage/replicate:
        # both platforms must keep their own rows (no silent last-wins).
        corr = self.d / "c_platform.tsv"
        header = HEADER[:4] + ["platform", "read_type"] + HEADER[4:]
        rows = []
        for platform, recall in (("ont-hq", "0.8"), ("hifi", "0.95")):
            row = _row("relocate3-longread", "homozygous", recall)
            row["sample"] = f"{platform}_cov5x_rep1"
            row["platform"] = row["read_type"] = platform
            rows.append(row)
        with corr.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header, delimiter="\t")
            writer.writeheader()
            writer.writerows(rows)
        self.assertEqual(
            main(["--correctness", str(corr), "--outdir", str(self.d)]), 0
        )
        with (self.d / "head_to_head.tsv").open() as handle:
            result = list(csv.DictReader(handle, delimiter="\t"))
        self.assertEqual(len(result), 2)
        by_platform = {row["platform"]: row for row in result}
        self.assertEqual(set(by_platform), {"ont-hq", "hifi"})
        self.assertEqual(
            by_platform["hifi"]["relocate3-longread_detection_recall"], "0.95"
        )
        self.assertEqual(
            by_platform["ont-hq"]["relocate3-longread_detection_recall"], "0.8"
        )


class TestShortReadHeadToHeadUnchanged(unittest.TestCase):
    """Short-read tables have no platform column: output stays byte-identical."""

    ROOT = Path(__file__).resolve().parents[1] / "reports" / "checkpoint-213a0df" / "datasets"

    def test_checkpoint_head_to_head_byte_identical(self):
        for dataset in ("mping", "ricetelib", "ricetelib_divergence"):
            with self.subTest(dataset=dataset):
                src = self.ROOT / dataset
                with tempfile.TemporaryDirectory() as out:
                    self.assertEqual(main(["--correctness", str(src / "correctness.tsv"),
                                           "--outdir", out]), 0)
                    self.assertEqual((Path(out) / "head_to_head.tsv").read_bytes(),
                                     (src / "head_to_head.tsv").read_bytes())


if __name__ == "__main__":
    unittest.main()
