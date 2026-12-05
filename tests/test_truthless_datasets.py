"""Truthless datasets and read-type index checks (Task 3 of the long-read benchmark).

A dataset with ``truth = false`` (real reads, no simulated truth) runs the
caller, normalize and ``time -v`` resources but is never scored. The shell
scripts are never run whole here: their functions are extracted from the
script text and run alone (as tests/test_submit_te_index.py does), with
``PY`` pointed at a stub that records its arguments.
"""
import csv
import importlib.util
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from dashboard.data.loaders import load_report_suite  # noqa: E402
from dashboard.data.validation import ReportValidationError  # noqa: E402
from scoring.combine_reports import main as combine_main  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "config_env", REPO_ROOT / "pipeline" / "config_env.py"
)
config_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config_env)

ARRAY = REPO_ROOT / "pipeline" / "run_benchmark_array.sh"
SUBMIT = REPO_ROOT / "pipeline" / "submit_benchmark.sh"
AGGREGATE = REPO_ROOT / "pipeline" / "aggregate.sh"
GOLDEN = REPO_ROOT / "tests" / "fixtures" / "combine_truth_golden"
DASHBOARD_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "dashboard_reports"
PROFILES = (
    "benchmark",
    "benchmark.checkpoint-213a0df",
    "benchmark.dev",
    "benchmark.bisect",
    "benchmark.chr3fixes",
    "benchmark.full-aligners",
)

SHORT = (
    "sample\tcoverage\treplicate\tr1\tr2\n"
    "s1\t5\t1\treads/s1/R1.fastq\treads/s1/R2.fastq\n"
)
FIXED_LONG = (
    "sample\tcoverage\treplicate\treads\n"
    "NB\t0\t1\treads/NB.fastq.gz\n"
    "A123\t0\t1\treads/A123.fastq.gz\n"
)


def _function(path: Path, name: str) -> str:
    text = path.read_text()
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.S | re.M)
    if match is None:
        raise AssertionError(f"{name}() not defined in {path}")
    return match.group(0)


def _stub_py(tmp: Path) -> tuple[Path, Path]:
    """A PY stand-in that appends its argument list (one line) to a log."""
    log = tmp / "py_calls.txt"
    stub = tmp / "py_stub"
    stub.write_text(f'#!/usr/bin/bash\nprintf "%s\\n" "$*" >> "{log}"\n')
    stub.chmod(0o755)
    return stub, log


def _calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def _write_config(tmp: Path) -> Path:
    for name, text in (("sim", SHORT), ("real", FIXED_LONG), ("real_sr", SHORT)):
        panel = tmp / name
        panel.mkdir()
        (panel / "panel_manifest.tsv").write_text(text)
    cfg = tmp / "benchmark.toml"
    cfg.write_text(
        f"""
[benchmark]
default_dataset = "sim"

[datasets.sim]
panel_root   = "{tmp / 'sim'}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
callers      = ["c1"]

[datasets.real]
panel_root   = "{tmp / 'real'}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
read_type    = "ont-hq"
truth        = false
callers      = ["c2"]

[datasets.real_sr]
panel_root   = "{tmp / 'real_sr'}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
truth        = false
callers      = ["c1"]

[run]
work_root = "runs"
threads   = 2

[scoring]
match_window = 10

[callers.c1]
enabled = true
adapter = "callers/relocate3"

[callers.c2]
enabled = true
adapter = "callers/relocate3"

[callers.c3]
enabled = true
adapter = "callers/relocate3"
"""
    )
    return cfg


class TmpCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()


# --------------------------------------------------------------------------
# config_env.py
# --------------------------------------------------------------------------
class DatasetEnvTruthTest(TmpCase):
    def test_truth_flag_defaults_to_one(self):
        cfg = _write_config(self.tmp)
        out = config_env.run(["--config", str(cfg), "dataset-env", "sim"])
        self.assertIn("DATASET_TRUTH='1'\n", out)

    def test_truth_false_gives_zero(self):
        cfg = _write_config(self.tmp)
        out = config_env.run(["--config", str(cfg), "dataset-env", "real"])
        self.assertIn("DATASET_TRUTH='0'\n", out)


class CallersForSelectionTest(TmpCase):
    def test_callers_restricted_to_selected_datasets(self):
        cfg = _write_config(self.tmp)
        run = lambda sel: config_env.run(["--config", str(cfg), "--dataset", sel, "callers"])
        self.assertEqual(run("sim"), "c1\n")
        self.assertEqual(run("real"), "c2\n")
        self.assertEqual(run("sim,real"), "c1\nc2\n")
        # c3 is enabled but no dataset lists it.
        self.assertEqual(run("full"), "c1\nc2\n")

    def test_callers_without_selection_is_every_enabled_caller(self):
        cfg = _write_config(self.tmp)
        self.assertEqual(config_env.run(["--config", str(cfg), "callers"]), "c1\nc2\nc3\n")

    def test_labels_restricted_to_selected_datasets(self):
        cfg = _write_config(self.tmp)
        out = config_env.run(["--config", str(cfg), "--dataset", "real", "labels"])
        self.assertEqual([ln.split("\t")[0] for ln in out.splitlines()], ["c2"])

    def test_existing_profiles_callers_unchanged_by_selection(self):
        for profile in PROFILES:
            cfg = str(REPO_ROOT / "config" / f"{profile}.toml")
            baseline = config_env.run(["--config", cfg, "callers"])
            for sel in ("full", config_env._default_dataset(
                    config_env.load_config(Path(cfg)))):
                with self.subTest(profile=profile, selection=sel):
                    self.assertEqual(
                        config_env.run(["--config", cfg, "--dataset", sel, "callers"]),
                        baseline,
                    )


# --------------------------------------------------------------------------
# submit_benchmark.sh
# --------------------------------------------------------------------------
def _indexes(reference: str, read_type: str) -> list[str]:
    script = (
        "set -euo pipefail\n"
        + _function(SUBMIT, "required_reference_indexes")
        + 'required_reference_indexes "$1" "$2"\n'
    )
    result = subprocess.run(["bash", "-c", script, "_", reference, read_type],
                            capture_output=True, text=True, check=True)
    return result.stdout.splitlines()


class SubmitIndexByReadTypeTest(unittest.TestCase):
    def test_short_requires_bwa_and_minimap2_indexes_in_today_order(self):
        self.assertEqual(
            _indexes("/g/ref.fa", "short"),
            [f"/g/ref.fa{s}" for s in (".fai", ".mmi", ".amb", ".ann", ".bwt", ".pac", ".sa")],
        )

    def test_long_read_types_require_fai_and_mmi_only(self):
        for read_type in ("long", "ont", "ont-hq", "hifi", "clr"):
            with self.subTest(read_type=read_type):
                self.assertEqual(_indexes("/g/ref.fa", read_type),
                                 ["/g/ref.fa.fai", "/g/ref.fa.mmi"])

    def test_index_loop_uses_dataset_read_type(self):
        text = SUBMIT.read_text()
        self.assertIn(
            'required_reference_indexes "$REFERENCE" "$DATASET_READ_TYPE"', text
        )
        self.assertNotIn('"${REFERENCE}.amb"', text)


class SubmitTruthExportTest(TmpCase):
    def _run(self, truth: str, complete: bool) -> tuple[subprocess.CompletedProcess, list[str]]:
        stub, log = _stub_py(self.tmp)
        truth_root = self.tmp / "truth" / "ds"
        if complete:
            (truth_root / "per_sample").mkdir(parents=True)
            (truth_root / ".complete").touch()
        script = (
            "set -euo pipefail\n"
            + _function(SUBMIT, "export_dataset_truth")
            + f'PY=("{stub}")\n'
            + f"DATASET_TRUTH='{truth}'\n"
            + f"DATASET_TRUTH_ROOT='{truth_root}'\n"
            + "PANEL_ROOT=/panel DATASET_READ_TYPE=ont-hq dataset=ds label=DS\n"
            + "export_dataset_truth\n"
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        return result, _calls(log)

    def test_truthless_dataset_skips_export(self):
        result, calls = self._run("0", complete=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        self.assertIn("truth = false", result.stdout)

    def test_truth_dataset_exports(self):
        result, calls = self._run("1", complete=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("scoring/export_truth.py --panel-root /panel"))
        self.assertIn("--read-type ont-hq", calls[0])

    def test_truth_dataset_already_exported_is_skipped(self):
        result, calls = self._run("1", complete=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        self.assertIn("truth already exported", result.stdout)

    def test_submit_calls_export_dataset_truth(self):
        self.assertIn("\n  export_dataset_truth\n", SUBMIT.read_text())


class SubmitTeIndexCallersTest(unittest.TestCase):
    def test_te_aligner_loop_reads_callers_of_selected_datasets(self):
        text = SUBMIT.read_text()
        self.assertIn(
            '"${PY[@]}" pipeline/config_env.py --config "$CONFIG" --dataset "$dataset" callers\n',
            text,
        )
        self.assertNotIn('pipeline/config_env.py --config "$CONFIG" callers)', text)


# --------------------------------------------------------------------------
# run_benchmark_array.sh
# --------------------------------------------------------------------------
class ArrayTruthlessTest(TmpCase):
    def _script(self, truth: str, body: str, py: str | None = None,
                caller: str = "c2") -> tuple[subprocess.CompletedProcess, list[str]]:
        stub, log = _stub_py(self.tmp)
        script = (
            "set -euo pipefail\n"
            + _function(ARRAY, "require_sample_truth")
            + _function(ARRAY, "score_or_publish_calls")
            + f"PY='{py or stub}'\n"
            + f"DATASET_TRUTH='{truth}'\n"
            + f"DATASET_TRUTH_ROOT='{self.tmp / 'truth'}'\n"
            + f"OUTDIR='{self.tmp / 'work'}'\n"
            + f"REPORT_DIR='{self.tmp / 'report'}'\n"
            + f"SAMPLE=NB CALLER={caller} MATCH_WINDOW=10 SCORING_COORDINATE_POLICY=legacy\n"
            + body
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                cwd=REPO_ROOT)
        return result, _calls(log)

    def test_truthless_needs_no_truth_file(self):
        result, _ = self._script("0", 'require_sample_truth\necho "truth=[$SAMPLE_TRUTH]"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("truth=[]", result.stdout)

    def test_truth_dataset_still_requires_truth_file(self):
        result, _ = self._script("1", "require_sample_truth\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("exported sample truth missing or empty", result.stderr)

    def test_truth_dataset_with_truth_file_passes(self):
        per_sample = self.tmp / "truth" / "per_sample"
        per_sample.mkdir(parents=True)
        (per_sample / "NB.tsv").write_text("event_id\nE1\n")
        result, _ = self._script("1", 'require_sample_truth\necho "truth=[$SAMPLE_TRUTH]"\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"truth=[{per_sample / 'NB.tsv'}]", result.stdout)

    def test_truthless_publishes_calls_under_the_caller_key(self):
        # The relocate3 adapter's normalize.py writes caller = "relocate3"
        # whatever the caller key; combine_reports.py drops rows whose caller
        # differs from their directory, so the publish step must rewrite it.
        work = self.tmp / "work"
        work.mkdir()
        (work / "calls.normalized.tsv").write_text(
            "chrom\tposition\tte_family\ttsd\tstrand\tstatus\tcaller\tsample\n"
            "Chr1\t100\tmPing\tTAA\t+\tNA\trelocate3\tNB\n"
            "Chr2\t5\tPing\tTAA\t-\tNA\trelocate3\tNB\n"
        )
        result, _ = self._script("0", "score_or_publish_calls\n",
                                 py=sys.executable, caller="relocate3-x")
        self.assertEqual(result.returncode, 0, result.stderr)
        published = self.tmp / "report" / "calls.normalized.tsv"
        self.assertEqual(
            published.read_text(),
            "chrom\tposition\tte_family\ttsd\tstrand\tstatus\tcaller\tsample\n"
            "Chr1\t100\tmPing\tTAA\t+\tNA\trelocate3-x\tNB\n"
            "Chr2\t5\tPing\tTAA\t-\tNA\trelocate3-x\tNB\n",
        )
        self.assertFalse((self.tmp / "report" / "correctness.tsv").exists())
        self.assertEqual(sorted(p.name for p in published.parent.iterdir()),
                         ["calls.normalized.tsv"])

    def test_truthless_published_calls_reach_combined_calls(self):
        work = self.tmp / "work"
        work.mkdir()
        (work / "calls.normalized.tsv").write_text(
            "\t".join(CALL_HEADER) + "\n"
            "Chr1\t100\tmPing\tTAA\t+\tNA\trelocate3\tNB\n"
        )
        report_root = self.tmp / "dsreport"
        report_dir = report_root / "per_sample" / "relocate3-x" / "NB"
        stub, _ = _stub_py(self.tmp)
        script = (
            "set -euo pipefail\n"
            + _function(ARRAY, "score_or_publish_calls")
            + f"PY='{sys.executable}' DATASET_TRUTH=0 OUTDIR='{work}' REPORT_DIR='{report_dir}'\n"
            + "SAMPLE=NB CALLER=relocate3-x\nscore_or_publish_calls\n"
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                cwd=REPO_ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        panel = self.tmp / "panel"
        panel.mkdir()
        (panel / "panel_manifest.tsv").write_text(FIXED_LONG)
        combine_main(["--report-root", str(report_root), "--no-truth",
                      "--panel-root", str(panel), "--read-type", "ont-hq"])
        rows = _read(report_root / "calls.tsv")
        self.assertEqual([(r["caller"], r["position"]) for r in rows], [("relocate3-x", "100")])

    def test_truthless_missing_calls_fails(self):
        result, _ = self._script("0", "score_or_publish_calls\n", py=sys.executable)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.tmp / "report" / "calls.normalized.tsv").exists())

    def test_truth_dataset_scores(self):
        result, py_calls = self._script(
            "1", f"SAMPLE_TRUTH='{self.tmp}/t.tsv'\nscore_or_publish_calls\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(py_calls), 1)
        self.assertTrue(py_calls[0].startswith(f"scoring/score_calls.py --truth {self.tmp}/t.tsv"))
        self.assertIn(f"--outdir {self.tmp / 'report'}", py_calls[0])

    def test_main_body_uses_both_functions_and_always_parses_resources(self):
        text = ARRAY.read_text()
        body = text[text.index("\nparse_task_line \"$LINE\"\n"):]
        self.assertIn("\nrequire_sample_truth\n", body)
        self.assertIn("\nscore_or_publish_calls\n", body)
        self.assertLess(body.index("\nscore_or_publish_calls\n"),
                        body.index("scoring/parse_time_v.py"))
        self.assertNotIn("scoring/score_calls.py", body)


# --------------------------------------------------------------------------
# combine_reports.py
# --------------------------------------------------------------------------
RES_HEADER = ["caller", "sample", "coverage", "replicate", "wall_seconds", "max_rss_kb"]
CALL_HEADER = ["chrom", "position", "te_family", "tsd", "strand", "status", "caller", "sample"]


def _tsv(path: Path, header: list[str], rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\t".join(header) + "\n" + "".join("\t".join(r) + "\n" for r in rows))


def _read(path: Path) -> list[dict]:
    with open(path) as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def _truthless_report(tmp: Path) -> tuple[Path, Path]:
    report = tmp / "reports" / "datasets" / "real"
    panel = tmp / "panel"
    panel.mkdir()
    (panel / "panel_manifest.tsv").write_text(FIXED_LONG)
    for caller in ("c2", "c1"):
        for sample in ("NB", "A123"):
            _tsv(report / "resources" / caller / f"{sample}.tsv", RES_HEADER,
                 [[caller, sample, "0", "1", "60", "1000"]])
    _tsv(report / "per_sample" / "c2" / "NB" / "calls.normalized.tsv", CALL_HEADER,
         [["Chr2", "50", "mPing", "TAA", "+", "NA", "c2", "NB"],
          ["Chr1", "900", "mPing", "TAA", "-", "NA", "c2", "NB"],
          ["Chr1", "100", "mPing", "TAA", "+", "NA", "c2", "NB"]])
    _tsv(report / "per_sample" / "c2" / "A123" / "calls.normalized.tsv", CALL_HEADER, [])
    _tsv(report / "per_sample" / "c1" / "NB" / "calls.normalized.tsv", CALL_HEADER,
         [["Chr3", "7", "Ping", "TAA", "+", "NA", "c1", "NB"]])
    # An archived/renamed caller directory must be ignored, as for correctness.
    _tsv(report / "per_sample" / "c1.old" / "NB" / "calls.normalized.tsv", CALL_HEADER,
         [["Chr9", "1", "mPing", "TAA", "+", "NA", "c1", "NB"]])
    return report, panel


class CombineTruthlessTest(TmpCase):
    def _combine(self):
        report, panel = _truthless_report(self.tmp)
        rc = combine_main(["--report-root", str(report), "--no-truth",
                           "--panel-root", str(panel), "--read-type", "ont-hq"])
        self.assertEqual(rc, 0)
        return report

    def test_writes_resources_calls_and_samples_only(self):
        report = self._combine()
        self.assertTrue((report / "resources.tsv").is_file())
        self.assertTrue((report / "calls.tsv").is_file())
        self.assertTrue((report / "samples.tsv").is_file())
        for name in ("correctness.tsv", "precision.tsv", "head_to_head.tsv"):
            self.assertFalse((report / name).exists(), name)

    def test_calls_table_one_row_per_call_sorted(self):
        rows = _read(self._combine() / "calls.tsv")
        self.assertEqual(
            [(r["caller"], r["sample"], r["chrom"], r["position"]) for r in rows],
            [("c1", "NB", "Chr3", "7"),
             ("c2", "NB", "Chr1", "100"), ("c2", "NB", "Chr1", "900"),
             ("c2", "NB", "Chr2", "50")],
        )
        self.assertEqual({r["read_type"] for r in rows}, {"ont-hq"})

    def test_samples_table_from_panel_manifest(self):
        rows = _read(self._combine() / "samples.tsv")
        self.assertEqual([r["sample"] for r in rows], ["NB", "A123"])
        self.assertEqual({r["read_type"] for r in rows}, {"ont-hq"})
        self.assertEqual({r["platform"] for r in rows}, {"ont-hq"})
        self.assertNotIn("truth_tsv", rows[0])

    def test_fixed_long_tables_carry_platform(self):
        # real_ont (read_type ont-hq) tables say their platform, as long-read
        # simulated tables do.
        report = self._combine()
        for name in ("calls.tsv", "resources.tsv"):
            with self.subTest(table=name):
                self.assertEqual({r["platform"] for r in _read(report / name)}, {"ont-hq"})

    def test_resources_carry_read_type(self):
        rows = _read(self._combine() / "resources.tsv")
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["read_type"] for r in rows}, {"ont-hq"})

    def test_no_truth_requires_panel_root(self):
        report, _ = _truthless_report(self.tmp)
        with self.assertRaises(SystemExit):
            combine_main(["--report-root", str(report), "--no-truth"])

    def test_truth_mode_requires_samples(self):
        report, _ = _truthless_report(self.tmp)
        with self.assertRaises(SystemExit):
            combine_main(["--report-root", str(report)])


def _truth_report(tmp: Path) -> tuple[Path, Path]:
    """Toy truth-dataset report tree; tests/fixtures/combine_truth_golden holds
    the outputs combine_reports.py wrote for it before truthless mode existed."""
    report = tmp / "report"
    corr = ["caller", "sample", "biological_class", "truth_events",
            "detected_events", "detection_recall"]
    prec = ["caller", "sample", "total_calls", "matched_calls", "precision"]
    for caller in ("rB", "rA"):
        for sample, cov, rep in (("s15_r2", "15", "2"), ("s5_r1", "5", "1")):
            d = report / "per_sample" / caller / sample
            _tsv(d / "correctness.tsv", corr,
                 [[caller, sample, "homozygous", "10", "9", "0.9"],
                  [caller, sample, "heterozygous", "10", "7", "0.7"]])
            _tsv(d / "precision.tsv", prec, [[caller, sample, "20", "16", "0.8"]])
            _tsv(report / "resources" / caller / f"{sample}.tsv", RES_HEADER,
                 [[caller, sample, cov, rep, "61", "2048"]])
    samples = tmp / "samples.tsv"
    _tsv(samples, ["sample", "coverage", "replicate", "r1", "r2", "truth_tsv"],
         [["s5_r1", "5", "1", "a", "b", "truth_events.tsv"],
          ["s15_r2", "15", "2", "c", "d", "truth_events.tsv"]])
    return report, samples


class PublishCallsTest(TmpCase):
    def test_rewrites_caller_column_only(self):
        from scoring.publish_calls import main as publish_main
        src = self.tmp / "in.tsv"
        src.write_text("\t".join(CALL_HEADER) + "\n"
                       "Chr1\t1\tmPing\tTAA\t+\tNA\trelocate3\tNB\n")
        out = self.tmp / "out" / "calls.normalized.tsv"
        self.assertEqual(publish_main(["--calls", str(src), "--caller", "relocate3-x",
                                       "--out", str(out)]), 0)
        self.assertEqual(out.read_text(), "\t".join(CALL_HEADER) + "\n"
                         "Chr1\t1\tmPing\tTAA\t+\tNA\trelocate3-x\tNB\n")
        self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["calls.normalized.tsv"])

    def test_header_only_calls_stay_header_only(self):
        from scoring.publish_calls import main as publish_main
        src = self.tmp / "in.tsv"
        src.write_text("\t".join(CALL_HEADER) + "\n")
        out = self.tmp / "out.tsv"
        publish_main(["--calls", str(src), "--caller", "relocate3-x", "--out", str(out)])
        self.assertEqual(out.read_text(), "\t".join(CALL_HEADER) + "\n")

    def test_missing_caller_column_is_error(self):
        from scoring.publish_calls import main as publish_main
        src = self.tmp / "in.tsv"
        src.write_text("chrom\tposition\nChr1\t1\n")
        with self.assertRaisesRegex(ValueError, "caller"):
            publish_main(["--calls", str(src), "--caller", "x", "--out", str(self.tmp / "o")])


class CombineTruthlessEdgeTest(TmpCase):
    def _panel(self, text: str) -> Path:
        panel = self.tmp / "panel"
        panel.mkdir()
        (panel / "panel_manifest.tsv").write_text(text)
        return panel

    def test_no_calls_warns(self):
        report = self.tmp / "rep"
        _tsv(report / "per_sample" / "c1" / "NB" / "calls.normalized.tsv", CALL_HEADER, [])
        _tsv(report / "resources" / "c1" / "NB.tsv", RES_HEADER,
             [["c1", "NB", "0", "1", "60", "1000"]])
        panel = self._panel(FIXED_LONG)
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            combine_main(["--report-root", str(report), "--no-truth",
                          "--panel-root", str(panel), "--read-type", "ont-hq"])
        self.assertIn("no normalized calls", err.getvalue())
        # Header kept so the table still has its schema.
        self.assertEqual(_read(report / "calls.tsv"), [])
        self.assertTrue((report / "calls.tsv").read_text().startswith("chrom\t"))

    def test_no_calls_files_warns_and_writes_empty(self):
        report = self.tmp / "rep"
        _tsv(report / "resources" / "c1" / "s1.tsv", RES_HEADER,
             [["c1", "s1", "5", "1", "60", "1000"]])
        panel = self._panel(SHORT)
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            combine_main(["--report-root", str(report), "--no-truth",
                          "--panel-root", str(panel), "--read-type", "short"])
        self.assertIn("no normalized calls", err.getvalue())
        self.assertEqual((report / "calls.tsv").read_text(), "")

    def test_truthless_short_rows_get_read_type_short_and_illumina(self):
        report = self.tmp / "rep"
        _tsv(report / "resources" / "c1" / "s1.tsv", RES_HEADER,
             [["c1", "s1", "5", "1", "60", "1000"]])
        _tsv(report / "per_sample" / "c1" / "s1" / "calls.normalized.tsv", CALL_HEADER,
             [["Chr1", "1", "mPing", "TAA", "+", "NA", "c1", "s1"]])
        panel = self._panel(SHORT)
        combine_main(["--report-root", str(report), "--no-truth",
                      "--panel-root", str(panel), "--read-type", "short"])
        for name in ("samples.tsv", "resources.tsv", "calls.tsv"):
            with self.subTest(table=name):
                rows = _read(report / name)
                self.assertEqual({(r["read_type"], r["platform"]) for r in rows},
                                 {("short", "illumina")})

    def test_truthless_long_fixed_rows_platform_is_read_type(self):
        # A fixed long read type is every row's platform (lib/panel.py), so
        # real_ont tables carry platform=ont-hq like simulated long-read tables.
        report = self.tmp / "rep"
        _tsv(report / "resources" / "c1" / "NB.tsv", RES_HEADER,
             [["c1", "NB", "0", "1", "60", "1000"]])
        panel = self._panel(FIXED_LONG)
        combine_main(["--report-root", str(report), "--no-truth",
                      "--panel-root", str(panel), "--read-type", "ont-hq"])
        rows = _read(report / "samples.tsv")
        self.assertEqual({r["read_type"] for r in rows}, {"ont-hq"})
        self.assertEqual({r["platform"] for r in rows}, {"ont-hq"})


class CombineTruthOutputsUnchangedTest(TmpCase):
    def test_truth_dataset_outputs_byte_identical(self):
        report, samples = _truth_report(self.tmp)
        self.assertEqual(combine_main(["--report-root", str(report),
                                       "--samples", str(samples)]), 0)
        for name in ("correctness.tsv", "precision.tsv", "resources.tsv"):
            with self.subTest(table=name):
                self.assertEqual((report / name).read_bytes(),
                                 (GOLDEN / name).read_bytes())
        self.assertFalse((report / "calls.tsv").exists())
        self.assertFalse((report / "samples.tsv").exists())


# --------------------------------------------------------------------------
# aggregate.sh
# --------------------------------------------------------------------------
class AggregateManifestTest(TmpCase):
    def _row(self, dataset: str, truth: str) -> str:
        script = (
            "set -euo pipefail\n"
            + _function(AGGREGATE, "dataset_manifest_row")
            + f"REPORT_ROOT='{self.tmp}'\n"
            + f'dataset_manifest_row {dataset} "Label {dataset}" {truth}\n'
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True,
                                text=True, check=True)
        return result.stdout

    def _files(self, dataset: str, names: tuple[str, ...]) -> None:
        d = self.tmp / "datasets" / dataset
        d.mkdir(parents=True)
        for name in names:
            (d / name).write_text("x\n")

    def test_complete_truth_dataset_row(self):
        self._files("sim", ("correctness.tsv", "precision.tsv",
                            "head_to_head.tsv", "resources.tsv"))
        self.assertEqual(self._row("sim", "1"), "sim\tLabel sim\tdatasets/sim\ttrue\n")

    def test_incomplete_truth_dataset_is_left_out(self):
        self._files("sim", ("resources.tsv",))
        self.assertEqual(self._row("sim", "1"), "")

    def test_truthless_dataset_with_resources_row(self):
        self._files("real", ("resources.tsv", "calls.tsv"))
        self.assertEqual(self._row("real", "0"), "real\tLabel real\tdatasets/real\tfalse\n")

    def test_truthless_dataset_without_resources_is_left_out(self):
        self._files("real", ("calls.tsv",))
        self.assertEqual(self._row("real", "0"), "")

    def test_manifest_header_has_truth_column(self):
        self.assertIn(r"printf 'dataset\tlabel\treport_dir\ttruth\n'", AGGREGATE.read_text())


class AggregateDatasetTest(TmpCase):
    def _run(self, truth: str) -> tuple[subprocess.CompletedProcess, list[str]]:
        stub, log = _stub_py(self.tmp)
        script = (
            "set -euo pipefail\n"
            + _function(AGGREGATE, "aggregate_dataset")
            + f'make_pdf_report() {{ echo "PDF $*" >> "{log}"; }}\n'
            + f'PY=("{stub}")\n'
            + f"DATASET_TRUTH='{truth}'\n"
            + f"DATASET_REPORT_ROOT='{self.tmp / 'rep'}'\n"
            + "DATASET_TRUTH_ROOT=/truth PANEL_ROOT=/panel DATASET_READ_TYPE=ont-hq\n"
            + "dataset=ds label=DS\n"
            + "aggregate_dataset\n"
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        return result, _calls(log)

    def test_truthless_combines_without_correctness_steps(self):
        result, calls = self._run("0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            calls,
            [f"scoring/combine_reports.py --report-root {self.tmp / 'rep'} --no-truth "
             "--panel-root /panel --read-type ont-hq"],
        )

    def test_truth_dataset_runs_combine_compare_and_pdf(self):
        result, calls = self._run("1")
        self.assertEqual(result.returncode, 0, result.stderr)
        rep = self.tmp / "rep"
        self.assertEqual(calls, [
            f"scoring/combine_reports.py --report-root {rep} --samples /truth/samples.tsv",
            f"scoring/compare_callers.py --correctness {rep}/correctness.tsv --outdir {rep}",
            f"PDF {rep} {rep}/benchmark_report.pdf",
        ])


class DatasetEnvEvalGuardTest(unittest.TestCase):
    def test_aggregate_never_evals_an_unchecked_substitution(self):
        text = AGGREGATE.read_text()
        self.assertNotIn('eval "$(', text)
        lines = text.splitlines()
        evals = [i for i, ln in enumerate(lines) if ln.strip().startswith('eval "$')]
        self.assertGreaterEqual(len(evals), 3)
        for i in evals:
            with self.subTest(line=lines[i]):
                self.assertTrue(lines[i - 1].endswith(")\" || exit 1"), lines[i - 1])

    def test_migrate_script_writes_truth_column(self):
        text = (REPO_ROOT / "scripts" / "migrate_legacy_mping_reports.sh").read_text()
        self.assertIn(r"printf 'dataset\tlabel\treport_dir\ttruth\n'", text)
        self.assertIn(r"printf '%s\t%s\tdatasets/%s\ttrue\n'", text)


def _write_aligner_config(tmp: Path) -> Path:
    for name in ("sr", "lr"):
        panel = tmp / name
        panel.mkdir(exist_ok=True)
        (panel / "panel_manifest.tsv").write_text(SHORT)
    cfg = tmp / "benchmark.toml"
    datasets = "".join(
        f"""
[datasets.{name}]
panel_root   = "{tmp / name}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
callers      = {callers}
"""
        for name, callers in (("sr", '["c_bwa", "c_blat"]'), ("lr", '["c_mm2"]'))
    )
    callers = "".join(
        f"""
[callers.{name}]
enabled    = true
adapter    = "callers/relocate3"
te_aligner = "{aligner}"
"""
        for name, aligner in (("c_bwa", "bwa"), ("c_blat", "blat"), ("c_mm2", "minimap2"),
                              ("c_bt2", "bowtie2"))
    )
    cfg.write_text(
        f"""
[benchmark]
default_dataset = "sr"
{datasets}
[run]
work_root = "runs"
threads   = 2

[scoring]
match_window = 10
{callers}"""
    )
    return cfg


class SubmitPerDatasetTeIndexTest(TmpCase):
    def _aligners(self, dataset: str, filter_caller: str = "") -> list[str]:
        cfg = _write_aligner_config(self.tmp)
        script = (
            "set -euo pipefail\n"
            + _function(SUBMIT, "_csv_has")
            + _function(SUBMIT, "te_aligners_needing_index")
            + _function(SUBMIT, "dataset_te_aligners")
            + f"PY=('{sys.executable}')\nCONFIG='{cfg}'\nFILTER_CALLER='{filter_caller}'\n"
            + f"dataset_te_aligners {dataset}\n"
        )
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                cwd=REPO_ROOT, check=True)
        return result.stdout.split()

    def test_each_dataset_gets_only_its_callers_aligners(self):
        self.assertEqual(self._aligners("sr"), ["bwa"])
        self.assertEqual(self._aligners("lr"), ["minimap2"])

    def test_caller_filter_applies(self):
        self.assertEqual(self._aligners("sr", "c_blat"), [])
        self.assertEqual(self._aligners("sr", "c_bwa,c_mm2"), ["bwa"])

    def test_index_loop_is_per_dataset(self):
        text = SUBMIT.read_text()
        self.assertIn('mapfile -t INDEX_ALIGNERS < <(dataset_te_aligners "$dataset")', text)


# --------------------------------------------------------------------------
# dashboard
# --------------------------------------------------------------------------
class DashboardTruthColumnTest(TmpCase):
    def _suite_root(self, manifest: str) -> Path:
        root = self.tmp / "reports"
        (root / "datasets").mkdir(parents=True)
        shutil.copytree(DASHBOARD_FIXTURE, root / "datasets" / "mping")
        # A truthless dataset dir holds only resources/calls/samples.
        real = root / "datasets" / "real"
        real.mkdir()
        shutil.copy(DASHBOARD_FIXTURE / "resources.tsv", real / "resources.tsv")
        (root / "datasets.tsv").write_text(manifest)
        return root

    def test_truthless_rows_are_skipped(self):
        root = self._suite_root(
            "dataset\tlabel\treport_dir\ttruth\n"
            "mping\tmPing only\tdatasets/mping\ttrue\n"
            "real\tReal ONT\tdatasets/real\tfalse\n"
        )
        suite = load_report_suite(root)
        self.assertEqual([b.dataset_key for b in suite.datasets], ["mping"])

    def test_manifest_without_truth_column_still_loads(self):
        root = self._suite_root(
            "dataset\tlabel\treport_dir\nmping\tmPing only\tdatasets/mping\n"
        )
        self.assertEqual([b.dataset_key for b in load_report_suite(root).datasets], ["mping"])

    def test_only_truthless_rows_is_actionable_error(self):
        root = self._suite_root(
            "dataset\tlabel\treport_dir\ttruth\nreal\tReal ONT\tdatasets/real\tfalse\n"
        )
        with self.assertRaisesRegex(ReportValidationError, "truth"):
            load_report_suite(root)

    def test_invalid_truth_value_is_rejected(self):
        root = self._suite_root(
            "dataset\tlabel\treport_dir\ttruth\nmping\tmPing only\tdatasets/mping\tmaybe\n"
        )
        with self.assertRaisesRegex(ReportValidationError, "truth"):
            load_report_suite(root)


if __name__ == "__main__":
    unittest.main()
