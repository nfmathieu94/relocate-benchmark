"""bench concordance: real-line concordance from stored bundle calls (all in temp dirs).

The golden tests lay the same calls out as per-sample report files and RelocaTE2
characTErized TXT files and require byte-identical pairs.tsv/control.tsv from
scoring/concordance.py compute().
"""
import contextlib
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import CALL_FIELDS, make_source, write_tsv  # noqa: E402

from bench import runs  # noqa: E402
from bench.bundle import save_bundle  # noqa: E402
from bench.cli import main  # noqa: E402
from bench.concordance import run_concordance  # noqa: E402
from bench.datasets import register_dataset  # noqa: E402
from bench.io import BenchError, gz_bytes, sha256_bytes  # noqa: E402
from lib.calls import parse_characterized_txt, write_normalized  # noqa: E402
from lib.config import load_config  # noqa: E402
from scoring import concordance  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUN = "2026-12-18-concordance-test"
CREATED = "2026-12-18T00:00:00+00:00"
LONG, SHORT, R2 = "longcaller", "shortcaller", "relocate2"
LONG_ID, SHORT_ID, R2_ID = (f"toy_ont/{LONG}/1.0", f"toy_ill/{SHORT}/1.0",
                            f"toy_ill/{R2}/1.0")
R2_HEADER = "strain\tTE\tTSD\tchromosome.pos\tstrand\tavg_flankers\tspanners\tstatus\n"
# Lines in manifest order (not sorted); libraries sorted within each line, as in
# panels/real_illumina.
ONT_LINES = ("HEG4", "NB", "A123")
ILL_LIBS = ("HEG4_1", "HEG4_2", "A123_1", "A123_2", "NB_1", "EG4_1")
LONG_CALLS = {"HEG4": [("Chr1", 100, "homozygous"), ("Chr1", 1000, "homozygous"),
                       ("Chr1", 5000, "heterozygous")],
              "NB": [],
              "A123": [("Chr2", 300, "homozygous")]}
SHORT_CALLS = {"HEG4_1": [("Chr1", 104, "homozygous"), ("Chr1", 1050, "homozygous")],
               "HEG4_2": [("Chr1", 102, "heterozygous"), ("Chr1", 5200, "heterozygous")],
               "A123_1": [("Chr2", 305, "homozygous")],
               "A123_2": [],
               "NB_1": [("Chr3", 77, "homozygous")],
               "EG4_1": [("Chr1", 9, "homozygous")]}
R2_CALLS = {"HEG4_1": [("Chr1", 100, "homozygous"),
                       ("Chr1", 1000, "homozygous/excision_no_footprint")],
            "HEG4_2": [], "A123_1": [("Chr2", 301, "heterozygous")], "A123_2": [],
            "NB_1": [], "EG4_1": []}
CONFIG = """
[datasets.toy_ont]
read_type = "ont-hq"
truth = false
panel_root = "panels/toy_ont"
callers = ["longcaller"]

[datasets.toy_ill]
read_type = "short"
truth = false
panel_root = "panels/toy_ill"
callers = ["shortcaller", "relocate2"]

[callers.longcaller]
adapter = "callers/toycaller"

[callers.shortcaller]
adapter = "callers/toycaller"

[callers.relocate2]
adapter = "callers/toycaller"
"""


def _rows(caller, sample, calls):
    return [[chrom, str(pos), "mPing", "TAA", "+", status, caller, sample]
            for chrom, pos, status in calls]


class Fixture:
    """Two truthless datasets with long, short and RelocaTE2 bundles."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.src = self.base / "src"
        self.results = self.base / "results"
        cfg_path = make_source(self.src)
        with cfg_path.open("a") as fh:
            fh.write(CONFIG)
        write_tsv(self.src / "panels/toy_ont/panel_manifest.tsv",
                  ["sample", "coverage", "replicate", "reads"],
                  [[s, "0", "1", f"r/{s}.fq.gz"] for s in ONT_LINES])
        write_tsv(self.src / "panels/toy_ill/panel_manifest.tsv",
                  ["sample", "coverage", "replicate", "r1", "r2"],
                  [[s, "0", "1", "a", "b"] for s in ILL_LIBS])
        for s, calls in LONG_CALLS.items():
            self.run_calls("toy_ont", LONG, s, _rows(LONG, s, calls))
        for s, calls in SHORT_CALLS.items():
            self.run_calls("toy_ill", SHORT, s, _rows(SHORT, s, calls))
        for s, calls in R2_CALLS.items():
            txt = self.r2_txt(s)
            txt.parent.mkdir(parents=True, exist_ok=True)
            txt.write_text(R2_HEADER + "".join(
                f"{s}\tmPing\tTAA\t{chrom}:{pos}..{pos + 2}\t+\t3\t0\t{st}\n"
                for chrom, pos, st in calls))
            # the bundle's calls are the normalized characTErized TXT (Task 5 importer)
            write_normalized(list(parse_characterized_txt(txt, caller=R2, sample=s)),
                             self.src / f"runs/toy_ill/{R2}/{s}/calls.normalized.tsv")
        self.cfg = load_config(cfg_path)
        for d in ("toy_ont", "toy_ill"):
            register_dataset(self.cfg, d, self.results, self.src)
        runs.new_run(self.results, RUN, title="Concordance", created=CREATED)
        md = self.results / "runs" / RUN / "run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "Concordance test."))
        for dataset, caller in (("toy_ont", LONG), ("toy_ill", SHORT), ("toy_ill", R2)):
            self.save(dataset, caller)

    def tearDown(self):
        self.tmp.cleanup()

    def r2_txt(self, lib):
        return self.base / "r2" / lib / "ALL.all_nonref_insert.characTErized.txt"

    def run_calls(self, dataset, caller, sample, rows):
        write_tsv(self.src / f"runs/{dataset}/{caller}/{sample}/calls.normalized.tsv",
                  CALL_FIELDS, rows)

    def save(self, dataset, caller, version="1.0", run_id=RUN):
        return save_bundle(cfg=self.cfg, dataset=dataset, caller=caller,
                           results_root=self.results, source_root=self.src,
                           version=version, tier="dev", dirty=False,
                           benchmark_git_rev="f" * 40, created=CREATED, repo_root=self.src,
                           run_id=run_id, warn=lambda m: None)

    def concord(self, **kw):
        args = dict(long=LONG_ID, short=SHORT_ID, relocate2=R2_ID, windows=[10, 100],
                    control_lines=["NB"])
        args.update(kw)
        return run_concordance(self.results, **args)

    def default_out(self):
        return self.results / "runs" / RUN / "concordance" / LONG


class GoldenTest(Fixture, unittest.TestCase):
    """Equal to scoring/concordance.py compute() on the same calls as report files."""

    def golden(self, with_r2=True):
        report = self.base / "reports"
        for dataset, caller in (("toy_ont", LONG), ("toy_ill", SHORT)):
            src = self.src / "runs" / dataset / caller
            for sample_dir in src.iterdir():
                dest = report / "datasets" / dataset / "per_sample" / caller / sample_dir.name
                dest.mkdir(parents=True)
                shutil.copy(sample_dir / "calls.normalized.tsv", dest)
        template = (f"{self.base / 'r2'}/{{library}}/ALL.all_nonref_insert.characTErized.txt"
                    if with_r2 else f"{self.base / 'none'}/{{library}}.txt")
        cfg = load_config(self.src / "benchmark.toml")
        for d in ("toy_ont", "toy_ill"):
            cfg["datasets"][d]["panel_root"] = str(self.src / cfg["datasets"][d]["panel_root"])
        cfg["concordance"] = {"long_dataset": "toy_ont", "short_dataset": "toy_ill",
                              "long_caller": LONG, "short_caller": SHORT,
                              "relocate2_calls": template, "windows": [10, 100],
                              "control_lines": ["NB"]}
        with contextlib.redirect_stderr(io.StringIO()):
            pairs, control = concordance.compute(cfg, report)
        out = self.base / "golden"
        concordance._write_atomic(out / "pairs.tsv", concordance.PAIRS_FIELDS, pairs)
        concordance._write_atomic(out / "control.tsv", concordance.CONTROL_FIELDS, control)
        return out

    def assert_same(self, out, golden):
        for name in ("pairs.tsv", "control.tsv"):
            self.assertEqual((out / name).read_text(), (golden / name).read_text(), name)

    def test_equals_compute_with_relocate2(self):
        golden = self.golden()
        out, status = self.concord()
        self.assertEqual(status, "written")
        self.assert_same(out, golden)
        # the fixture exercises every comparison kind and the control rows
        text = (out / "pairs.tsv").read_text()
        for comp in ("long_vs_short\t", "long_vs_short_union", "long_vs_r2\t",
                     "long_vs_r2_union", "short_vs_r2", "short_vs_short"):
            self.assertIn(comp, text)
        self.assertEqual(len((out / "control.tsv").read_text().splitlines()), 1 + 1 + 1 + 1)

    def test_equals_compute_without_relocate2(self):
        golden = self.golden(with_r2=False)
        out, _ = self.concord(relocate2=None)
        self.assert_same(out, golden)
        self.assertNotIn("r2", (out / "pairs.tsv").read_text())


class ConcordanceTest(Fixture, unittest.TestCase):
    def test_default_out_and_inputs_json(self):
        out, _ = self.concord()
        self.assertEqual(out, self.default_out())
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         ["control.tsv", "inputs.json", "pairs.tsv"])
        inputs = json.loads((out / "inputs.json").read_text())
        self.assertEqual(inputs["windows"], [10, 100])
        self.assertEqual(inputs["control_lines"], ["NB"])
        for side, bid in (("long", LONG_ID), ("short", SHORT_ID), ("relocate2", R2_ID)):
            manifest = self.results / "bundles" / bid / "manifest.json"
            self.assertEqual(inputs[side]["bundle_id"], bid)
            self.assertEqual(inputs[side]["manifest_sha256"],
                             sha256_bytes(manifest.read_bytes()))
            self.assertEqual(inputs[side]["calls_sha256"],
                             json.loads(manifest.read_text())["calls_sha256"])
        self.assertRegex(inputs["concordance_version"], r"^[0-9a-f]{16}$")
        self.assertEqual(runs.check_runs(self.results), [])

    def test_without_relocate2_inputs_records_null(self):
        out, _ = self.concord(relocate2=None)
        self.assertIsNone(json.loads((out / "inputs.json").read_text())["relocate2"])

    def test_explicit_out(self):
        out, _ = self.concord(out=self.base / "elsewhere")
        self.assertEqual(out, self.base / "elsewhere")
        self.assertTrue((out / "pairs.tsv").is_file())
        self.assertFalse(self.default_out().exists())

    def test_rerun_identical_is_unchanged(self):
        self.concord()
        before = {p.name: p.read_bytes() for p in self.default_out().iterdir()}
        out, status = self.concord()
        self.assertEqual(status, "unchanged")
        self.assertEqual({p.name: p.read_bytes() for p in out.iterdir()}, before)

    def test_existing_different_out_refused(self):
        self.concord()
        before = {p.name: p.read_bytes() for p in self.default_out().iterdir()}
        with self.assertRaisesRegex(BenchError, "differs"):
            self.concord(windows=[10])
        self.assertEqual({p.name: p.read_bytes() for p in self.default_out().iterdir()},
                         before)

    def test_tampered_calls_refused(self):
        path = self.results / "bundles" / SHORT_ID / "calls/HEG4_1.tsv.gz"
        path.write_bytes(gz_bytes(b"chrom\tposition\n"))
        with self.assertRaisesRegex(BenchError, "HEG4_1.*calls_sha256"):
            self.concord()
        self.assertFalse(self.default_out().exists())

    def test_corrupt_calls_gz_refused(self):
        path = self.results / "bundles" / SHORT_ID / "calls/HEG4_1.tsv.gz"
        path.write_bytes(b"not gzip")
        with self.assertRaisesRegex(BenchError, "HEG4_1.tsv.gz is unreadable"):
            self.concord()

    def test_truncated_calls_gz_refused(self):
        path = self.results / "bundles" / SHORT_ID / "calls/HEG4_1.tsv.gz"
        path.write_bytes(path.read_bytes()[:-12])
        with self.assertRaisesRegex(BenchError, "HEG4_1.tsv.gz is unreadable"):
            self.concord()

    def test_symlinked_calls_refused(self):
        path = self.results / "bundles" / SHORT_ID / "calls/HEG4_1.tsv.gz"
        target = self.base / "HEG4_1.tsv.gz"
        path.rename(target)
        path.symlink_to(target)
        with self.assertRaisesRegex(BenchError, "HEG4_1.tsv.gz is a symlink"):
            self.concord()

    def test_long_and_short_on_one_dataset_refused(self):
        with self.assertRaisesRegex(BenchError, "same dataset"):
            self.concord(long=R2_ID)

    def test_long_bundle_on_a_short_read_dataset_refused(self):
        with self.assertRaisesRegex(BenchError, "read_type 'short'"):
            self.concord(long=SHORT_ID, short=LONG_ID)

    def test_concordance_version_covers_matching_modules(self):
        from bench import concordance as bc
        digest = hashlib.sha256()
        for label in ("scoring/concordance.py", "scoring/score_calls.py"):
            digest.update(label.encode() + b"\0" + (ROOT / label).read_bytes() + b"\0")
        self.assertEqual(bc.concordance_version(), digest.hexdigest()[:16])

    def test_unknown_bundle_refused(self):
        with self.assertRaisesRegex(BenchError, "no bundle"):
            self.concord(short="toy_ill/shortcaller/9.9")

    def test_relocate2_must_be_on_the_short_dataset(self):
        with self.assertRaisesRegex(BenchError, "relocate2.*toy_ill"):
            self.concord(relocate2=f"toy_ont/{LONG}/1.0")

    def test_calls_of_another_caller_refused(self):
        self.run_calls("toy_ill", "othercaller", "HEG4_1", _rows("x", "HEG4_1", [("Chr1", 1, "homozygous")]))
        for s in ILL_LIBS[1:]:
            self.run_calls("toy_ill", "othercaller", s, _rows("othercaller", s, []))
        self.cfg["callers"]["othercaller"] = {"adapter": "callers/toycaller"}
        bid = self.save("toy_ill", "othercaller")
        with self.assertRaisesRegex(BenchError, "caller 'x'"):
            self.concord(short=bid)

    def save_relabelled(self, dataset, caller, calls_by_sample, label_for, version):
        """Save another version of a bundle whose rows carry label_for(sample)."""
        for s, calls in calls_by_sample.items():
            self.run_calls(dataset, caller, s, _rows(label_for(s), s, calls))
        return self.save(dataset, caller, version=version)

    def test_adapter_labelled_rows_accepted_like_publish_calls(self):
        # Adapters label calls with their own name (toycaller here); the pipeline's
        # publish_calls.py relabels them to the caller key. Stored bundles keep the
        # adapter label, so concordance relabels in memory: same output as key labels.
        long2 = self.save_relabelled("toy_ont", LONG, LONG_CALLS, lambda s: "toycaller", "2.0")
        short2 = self.save_relabelled("toy_ill", SHORT, SHORT_CALLS,
                                      lambda s: "toycaller", "2.0")
        ref, _ = self.concord(out=self.base / "ref")
        got, _ = self.concord(long=long2, short=short2, out=self.base / "got")
        for name in ("pairs.tsv", "control.tsv"):
            self.assertEqual((got / name).read_bytes(), (ref / name).read_bytes(), name)

    def test_mixed_key_and_adapter_labels_accepted(self):
        short2 = self.save_relabelled(
            "toy_ill", SHORT, SHORT_CALLS,
            lambda s: "toycaller" if s.startswith("HEG4") else SHORT, "3.0")
        ref, _ = self.concord(out=self.base / "ref")
        got, _ = self.concord(short=short2, out=self.base / "got")
        self.assertEqual((got / "pairs.tsv").read_bytes(), (ref / "pairs.tsv").read_bytes())

    def test_foreign_label_still_refused_with_adapter_named(self):
        short2 = self.save_relabelled("toy_ill", SHORT, SHORT_CALLS,
                                      lambda s: "relocate3" if s == "NB_1" else "toycaller",
                                      "4.0")
        with self.assertRaisesRegex(BenchError, "caller 'relocate3'.*shortcaller.*toycaller"):
            self.concord(short=short2, out=self.base / "x")

    def test_bad_windows_refused(self):
        for bad in ([], [-1], [True], ["10"]):
            with self.subTest(windows=bad):
                with self.assertRaisesRegex(BenchError, "window"):
                    self.concord(windows=bad)

    def test_default_out_needs_a_run(self):
        bid = self.save("toy_ont", LONG, version="2.0", run_id=None)
        with self.assertRaisesRegex(BenchError, "--out"):
            self.concord(long=bid)

    def test_cli(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--results-root", str(self.results), "concordance",
                         "--long", LONG_ID, "--short", SHORT_ID, "--relocate2", R2_ID,
                         "--windows", "10,100", "--control", "NB"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn(str(self.default_out()), out.getvalue())
        self.assertEqual(json.loads((self.default_out() / "inputs.json").read_text())
                         ["windows"], [10, 100])

    def test_cli_bad_windows(self):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = main(["--results-root", str(self.results), "concordance",
                         "--long", LONG_ID, "--short", SHORT_ID, "--windows", "10,x"])
        self.assertEqual(code, 1)
        self.assertIn("window", err.getvalue())


if __name__ == "__main__":
    unittest.main()
