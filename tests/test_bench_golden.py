# tests/test_bench_golden.py
"""Imported bundles must reproduce the frozen reports they were imported from."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bench.io import parse_tsv  # noqa: E402


def golden_bundles():
    for mpath in sorted((ROOT / "results").glob("bundles/*/*/*/manifest.json")):
        m = json.loads(mpath.read_text())
        golden = m["provenance"].get("golden_report")
        if golden:
            yield mpath.parent, m, ROOT / golden


class GoldenTest(unittest.TestCase):
    def test_bundles_reproduce_frozen_reports(self):
        bundles = list(golden_bundles())
        if not bundles:
            self.skipTest("no imported bundles with a golden_report yet")
        for bdir, m, gdir in bundles:
            for name in ("correctness.tsv", "precision.tsv"):
                with self.subTest(bundle=m["bundle_id"], table=name):
                    _, got = parse_tsv((bdir / "scores" / name).read_bytes())
                    _, want = parse_tsv((gdir / name).read_bytes())
                    want = [r for r in want if r["caller"] == m["caller"]]
                    # Row order is compared too, on purpose: bundles must reproduce the
                    # frozen reports exactly, including their row order.
                    self.assertTrue(want, f"golden report has no rows for {m['caller']}")
                    self.assertEqual(got, want)


if __name__ == "__main__":
    unittest.main()
