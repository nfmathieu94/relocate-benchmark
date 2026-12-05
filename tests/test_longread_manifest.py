"""Single-file long-read panel manifests (Task 2 of the long-read benchmark).

Covers lib/panel.py parsing, the ``tasks`` line format emitted by
pipeline/config_env.py, export_truth sample ids, and the task-line handling in
pipeline/run_benchmark_array.sh / pipeline/submit_benchmark.sh. The shell
scripts are never run whole here: their task-line functions are extracted from
the script text and run alone (as tests/test_submit_te_index.py does).
"""
import importlib.util
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from lib.panel import read_panel_manifest  # noqa: E402
from scoring import export_truth  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "config_env", REPO_ROOT / "pipeline" / "config_env.py"
)
config_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config_env)

ARRAY = REPO_ROOT / "pipeline" / "run_benchmark_array.sh"
SUBMIT = REPO_ROOT / "pipeline" / "submit_benchmark.sh"

MIXED = (
    "sample\tcoverage\treplicate\tplatform\treads\n"
    "cov5x_rep1\t5\t1\tont-hq\treads/ont/cov5x_rep1.fastq.gz\n"
    "cov5x_rep1\t5\t1\thifi\treads/hifi/cov5x_rep1.fastq.gz\n"
)
FIXED = (
    "sample\tcoverage\treplicate\treads\n"
    "line1\t0\t1\treads/line1.fastq.gz\n"
    "line2\t0\t1\treads/line2.fastq.gz\n"
)
SHORT = (
    "sample\tcoverage\treplicate\tr1\tr2\n"
    "s1\t5\t1\treads/s1/R1.fastq\treads/s1/R2.fastq\n"
)


def _panel(tmp: Path, text: str, name: str = "panel") -> Path:
    panel = tmp / name
    panel.mkdir()
    (panel / "panel_manifest.tsv").write_text(text)
    return panel


class PanelManifestTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_short_default_unchanged(self):
        rows = read_panel_manifest(_panel(self.tmp, SHORT))
        self.assertEqual(rows[0]["sample"], "s1")
        self.assertEqual(rows[0]["r1"], "reads/s1/R1.fastq")
        self.assertNotIn("read_type", rows[0])

    def test_short_still_requires_r2(self):
        panel = _panel(self.tmp, "sample\tcoverage\treplicate\tr1\ns1\t5\t1\ta.fq\n")
        with self.assertRaisesRegex(ValueError, "r2"):
            read_panel_manifest(panel, read_type="short")

    def test_mixed_platform_ids_are_platform_prefixed(self):
        rows = read_panel_manifest(_panel(self.tmp, MIXED), read_type="long")
        self.assertEqual(
            [r["sample"] for r in rows], ["ont-hq_cov5x_rep1", "hifi_cov5x_rep1"]
        )
        self.assertEqual([r["read_type"] for r in rows], ["ont-hq", "hifi"])
        self.assertEqual(rows[1]["reads"], "reads/hifi/cov5x_rep1.fastq.gz")

    def test_fixed_long_type_keeps_sample_name(self):
        rows = read_panel_manifest(_panel(self.tmp, FIXED), read_type="ont-hq")
        self.assertEqual([r["sample"] for r in rows], ["line1", "line2"])
        self.assertEqual({r["read_type"] for r in rows}, {"ont-hq"})

    def test_fixed_long_type_sets_platform(self):
        for read_type in ("ont", "ont-hq", "hifi", "clr"):
            with self.subTest(read_type=read_type):
                rows = read_panel_manifest(
                    _panel(self.tmp, FIXED, name=f"p_{read_type}"), read_type=read_type
                )
                self.assertEqual({r["platform"] for r in rows}, {read_type})

    def test_fixed_long_type_conflicting_platform_is_error(self):
        text = ("sample\tcoverage\treplicate\tplatform\treads\n"
                "line1\t0\t1\thifi\treads/line1.fastq.gz\n")
        with self.assertRaisesRegex(ValueError, "platform"):
            read_panel_manifest(_panel(self.tmp, text), read_type="ont-hq")

    def test_short_rows_gain_no_platform(self):
        rows = read_panel_manifest(_panel(self.tmp, SHORT))
        self.assertNotIn("platform", rows[0])

    def test_mixed_platform_rows_unchanged(self):
        rows = read_panel_manifest(_panel(self.tmp, MIXED), read_type="long")
        self.assertEqual([r["platform"] for r in rows], ["ont-hq", "hifi"])
        self.assertEqual([r["sample"] for r in rows],
                         ["ont-hq_cov5x_rep1", "hifi_cov5x_rep1"])

    def test_long_rows_do_not_need_r1_r2(self):
        rows = read_panel_manifest(_panel(self.tmp, FIXED), read_type="hifi")
        self.assertEqual(len(rows), 2)

    def test_missing_reads_is_error(self):
        panel = _panel(self.tmp, "sample\tcoverage\treplicate\treads\nx\t0\t1\t\n")
        with self.assertRaisesRegex(ValueError, "reads"):
            read_panel_manifest(panel, read_type="ont")

    def test_missing_platform_is_error_for_long(self):
        with self.assertRaisesRegex(ValueError, "platform"):
            read_panel_manifest(_panel(self.tmp, FIXED), read_type="long")

    def test_bad_platform_is_error(self):
        text = MIXED.replace("\thifi\t", "\tnanopore\t")
        with self.assertRaisesRegex(ValueError, "platform"):
            read_panel_manifest(_panel(self.tmp, text), read_type="long")

    def test_platform_long_and_short_are_not_valid_platforms(self):
        for bad in ("long", "short"):
            with self.subTest(bad=bad):
                text = MIXED.replace("\thifi\t", f"\t{bad}\t")
                with self.assertRaisesRegex(ValueError, "platform"):
                    read_panel_manifest(
                        _panel(self.tmp, text, name=f"p_{bad}"), read_type="long"
                    )

    def test_duplicate_ids_are_error(self):
        text = MIXED.replace("\thifi\t", "\tont-hq\t")
        with self.assertRaisesRegex(ValueError, "not unique"):
            read_panel_manifest(_panel(self.tmp, text), read_type="long")

    def test_fixed_long_duplicate_ids_are_error(self):
        text = FIXED.replace("line2", "line1")
        with self.assertRaisesRegex(ValueError, "not unique"):
            read_panel_manifest(_panel(self.tmp, text), read_type="ont")

    def test_unknown_read_type_is_error(self):
        with self.assertRaisesRegex(ValueError, "read_type"):
            read_panel_manifest(_panel(self.tmp, SHORT), read_type="nanopore")


def _config(tmp: Path, panel: Path, read_type: str) -> Path:
    cfg = tmp / "benchmark.toml"
    cfg.write_text(
        f"""
[benchmark]
default_dataset = "lr"

[datasets.lr]
panel_root   = "{panel}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
read_type    = "{read_type}"

[run]
work_root = "runs"
threads   = 2

[scoring]
match_window = 10

[callers.c1]
enabled = true
adapter = "callers/relocate3"
"""
    )
    return cfg


class LongReadTaskLineTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_mixed_long_task_lines(self):
        panel = _panel(self.tmp, MIXED)
        cfg = _config(self.tmp, panel, "long")
        lines = config_env.run(["--config", str(cfg), "tasks"]).splitlines()
        self.assertEqual(
            [ln.split("\t") for ln in lines],
            [
                ["lr", "c1", "ont-hq_cov5x_rep1", "5", "1",
                 str(panel / "reads/ont/cov5x_rep1.fastq.gz"), "-", "ont-hq"],
                ["lr", "c1", "hifi_cov5x_rep1", "5", "1",
                 str(panel / "reads/hifi/cov5x_rep1.fastq.gz"), "-", "hifi"],
            ],
        )

    def test_fixed_long_task_lines_carry_read_type(self):
        panel = _panel(self.tmp, FIXED)
        cfg = _config(self.tmp, panel, "ont-hq")
        lines = config_env.run(["--config", str(cfg), "tasks"]).splitlines()
        self.assertEqual([ln.split("\t")[-1] for ln in lines], ["ont-hq", "ont-hq"])
        self.assertEqual([ln.split("\t")[2] for ln in lines], ["line1", "line2"])

    def test_short_task_line_has_seven_fields(self):
        panel = _panel(self.tmp, SHORT)
        cfg = _config(self.tmp, panel, "short")
        out = config_env.run(["--config", str(cfg), "tasks"])
        self.assertEqual(
            out,
            "\t".join(["lr", "c1", "s1", "5", "1",
                       str(panel / "reads/s1/R1.fastq"),
                       str(panel / "reads/s1/R2.fastq")]) + "\n",
        )

    def test_reads_path_still_refuses_absolute_and_parent(self):
        for bad in ("/abs/reads.fq.gz", "../reads.fq.gz"):
            with self.subTest(bad=bad):
                sub = self.tmp / ("abs" if bad.startswith("/") else "dotdot")
                sub.mkdir()
                panel = _panel(sub, f"sample\tcoverage\treplicate\treads\nx\t0\t1\t{bad}\n")
                cfg = _config(sub, panel, "ont")
                with self.assertRaisesRegex(ValueError, "relative and contained"):
                    config_env.run(["--config", str(cfg), "tasks"])

    def test_dataset_env_exports_dataset_read_type(self):
        panel = _panel(self.tmp, MIXED)
        cfg = _config(self.tmp, panel, "long")
        out = config_env.run(["--config", str(cfg), "dataset-env", "lr"])
        self.assertIn("DATASET_READ_TYPE='long'", out)


class ReviewFixesTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    def test_short_manifest_with_extra_reads_column_gives_seven_fields(self):
        text = (
            "sample\tcoverage\treplicate\tr1\tr2\treads\tread_type\n"
            "s1\t5\t1\treads/s1/R1.fastq\treads/s1/R2.fastq\tjunk\thifi\n"
        )
        panel = _panel(self.tmp, text)
        cfg = _config(self.tmp, panel, "short")
        lines = config_env.run(["--config", str(cfg), "tasks"]).splitlines()
        self.assertEqual(
            [ln.split("\t") for ln in lines],
            [["lr", "c1", "s1", "5", "1", str(panel / "reads/s1/R1.fastq"),
              str(panel / "reads/s1/R2.fastq")]],
        )

    def test_read_type_lists_are_one_list(self):
        from lib import panel as panel_mod
        self.assertIs(config_env.READ_TYPES, panel_mod.PANEL_READ_TYPES)

    def _legacy(self, read_type: str) -> Path:
        panel = _panel(self.tmp, SHORT if read_type == "short" else FIXED)
        cfg = self.tmp / "legacy.toml"
        cfg.write_text(
            f"""
[dataset]
panel_root   = "{panel}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
read_type    = "{read_type}"

[run]
work_root = "runs"
threads   = 2

[scoring]
match_window = 10

[callers.c1]
enabled = true
adapter = "callers/relocate3"
"""
        )
        return cfg

    def test_legacy_single_table_rejects_long_read_type(self):
        cfg = self._legacy("ont")
        with self.assertRaisesRegex(ValueError, "read_type"):
            config_env.run(["--config", str(cfg), "tasks"])

    def test_legacy_single_table_short_still_works(self):
        cfg = self._legacy("short")
        out = config_env.run(["--config", str(cfg), "tasks"])
        self.assertEqual(len(out.splitlines()[0].split("\t")), 6)

    def test_export_task_reads_short_branch_clears_stray_reads(self):
        env = _array_env(
            "ds\tc\ts1\t5\t1\t/p/R1.fq\t/p/R2.fq",
            preset="export READS=/stray.fq READ_TYPE=ont\n",
        )
        self.assertEqual((env["READS"], env["READ_TYPE"]), ("UNSET", "UNSET"))


def _combine(tmp: Path, sample_rows: list[dict], header: list[str]) -> list[dict]:
    import csv
    from scoring.combine_reports import main as combine_main
    report = tmp / "reports"
    corr = ["caller", "sample", "biological_class", "truth_events",
            "detected_events", "detection_recall"]
    prec = ["caller", "sample", "total_calls", "matched_calls"]
    for row in sample_rows:
        d = report / "per_sample" / "c1" / row["sample"]
        d.mkdir(parents=True)
        (d / "correctness.tsv").write_text(
            "\t".join(corr) + "\n"
            + "\t".join(["c1", row["sample"], "homozygous", "1", "1", "1.0"]) + "\n"
        )
        (d / "precision.tsv").write_text(
            "\t".join(prec) + "\n" + "\t".join(["c1", row["sample"], "1", "1"]) + "\n"
        )
    samples = tmp / "samples.tsv"
    samples.write_text(
        "\t".join(header) + "\n"
        + "".join("\t".join(r.get(h, "") for h in header) + "\n" for r in sample_rows)
    )
    combine_main(["--report-root", str(report), "--samples", str(samples)])
    out = {}
    for name in ("correctness", "precision"):
        with open(report / f"{name}.tsv") as fh:
            out[name] = list(csv.DictReader(fh, delimiter="\t"))
    return out


class CombinedTablesPlatformTest(unittest.TestCase):
    def test_platform_and_read_type_reach_combined_tables(self):
        with tempfile.TemporaryDirectory() as td:
            header = ["sample", "coverage", "replicate", "platform", "reads", "read_type"]
            rows = [
                {"sample": "ont-hq_cov5x_rep1", "coverage": "5", "replicate": "1",
                 "platform": "ont-hq", "reads": "a.fq.gz", "read_type": "ont-hq"},
                {"sample": "hifi_cov5x_rep1", "coverage": "5", "replicate": "1",
                 "platform": "hifi", "reads": "b.fq.gz", "read_type": "hifi"},
            ]
            out = _combine(Path(td), rows, header)
            for name in ("correctness", "precision"):
                with self.subTest(table=name):
                    got = {(r["sample"], r["platform"], r["read_type"]) for r in out[name]}
                    self.assertEqual(got, {
                        ("ont-hq_cov5x_rep1", "ont-hq", "ont-hq"),
                        ("hifi_cov5x_rep1", "hifi", "hifi"),
                    })

    def test_short_tables_gain_no_platform_columns(self):
        with tempfile.TemporaryDirectory() as td:
            header = ["sample", "coverage", "replicate", "r1", "r2"]
            rows = [{"sample": "s1", "coverage": "5", "replicate": "1",
                     "r1": "a", "r2": "b"}]
            out = _combine(Path(td), rows, header)
            for name in ("correctness", "precision"):
                self.assertNotIn("platform", out[name][0])
                self.assertNotIn("read_type", out[name][0])


class ExportTruthLongReadTest(unittest.TestCase):
    def test_per_sample_truth_uses_platform_prefixed_ids(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            panel = _panel(tmp, MIXED)
            (panel / "truth_events.tsv").write_text(
                "event_id\tchrom\tposition\tte_id\tte_family\tbiological_class\t"
                "cellular_fraction\texpected_vaf\tstrand\ttsd\n"
                "E1\tChr1\t100\tt1\tmPing\thomozygous\t1.0\t1.0\t+\tTTA\n"
            )
            out = tmp / "truth"
            rc = export_truth.main([
                "--panel-root", str(panel), "--outdir", str(out),
                "--read-type", "long",
            ])
            self.assertEqual(rc, 0)
            self.assertEqual(
                sorted(p.name for p in (out / "per_sample").iterdir()),
                ["hifi_cov5x_rep1.tsv", "ont-hq_cov5x_rep1.tsv"],
            )


def _function(path: Path, name: str) -> str:
    text = path.read_text()
    match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.S | re.M)
    if match is None:
        raise AssertionError(f"{name}() not defined in {path}")
    return match.group(0)


def _array_env(line: str, preset: str = "") -> dict:
    script = (
        "set -euo pipefail\n"
        + _function(ARRAY, "parse_task_line")
        + _function(ARRAY, "export_task_reads")
        + preset
        + 'parse_task_line "$1"\nexport_task_reads\n'
        + 'printf "DATASET=%s\\nSAMPLE=%s\\n" "$DATASET" "$SAMPLE"\n'
        # Exported values only: what the adapter (a child process) sees.
        + "for v in R1 R2 READS READ_TYPE; do\n"
        + '  printf "%s=%s\\n" "$v" "$(bash -c "echo \\${$v-UNSET}")"\n'
        + "done\n"
    )
    result = subprocess.run(["bash", "-c", script, "_", line],
                            capture_output=True, text=True, check=True)
    return dict(ln.split("=", 1) for ln in result.stdout.splitlines())


class ArrayTaskLineTest(unittest.TestCase):
    def test_short_line_exports_r1_r2_only(self):
        env = _array_env("ds\tc\ts1\t5\t1\t/p/R1.fq\t/p/R2.fq")
        self.assertEqual(
            env,
            {"DATASET": "ds", "SAMPLE": "s1", "R1": "/p/R1.fq", "R2": "/p/R2.fq",
             "READS": "UNSET", "READ_TYPE": "UNSET"},
        )

    def test_long_line_exports_reads_and_read_type(self):
        env = _array_env("ds\tc\thifi_s1\t5\t1\t/p/s1.fq.gz\t-\thifi")
        self.assertEqual(
            env,
            {"DATASET": "ds", "SAMPLE": "hifi_s1", "R1": "UNSET", "R2": "UNSET",
             "READS": "/p/s1.fq.gz", "READ_TYPE": "hifi"},
        )

    def test_reads_and_read_type_are_caller_variables(self):
        text = ARRAY.read_text()
        match = re.search(r"^CALLER_VARIABLES=\((.*?)\)", text, re.S | re.M)
        names = set(match.group(1).replace("\\", " ").split())
        self.assertLessEqual({"READS", "READ_TYPE"}, names)

    def test_task_reads_are_exported_after_caller_variables_are_cleared(self):
        text = ARRAY.read_text()
        unset_at = text.find('unset "${CALLER_VARIABLES[@]}"')
        call_at = text.find("\nexport_task_reads\n")
        self.assertNotEqual(call_at, -1, "export_task_reads is never called")
        self.assertLess(unset_at, call_at)


def _validate(lines: list[str]) -> subprocess.CompletedProcess:
    script = (
        "set -euo pipefail\ndeclare -A VALIDATED_READS=()\n"
        + _function(SUBMIT, "validate_task_reads")
        + 'validate_task_reads < "$1"\necho "count=${#VALIDATED_READS[@]}"\n'
    )
    with tempfile.NamedTemporaryFile("w", suffix=".tsv", delete=False) as fh:
        fh.write("".join(ln + "\n" for ln in lines))
        tasks = fh.name
    try:
        return subprocess.run(["bash", "-c", script, "_", tasks],
                              capture_output=True, text=True)
    finally:
        Path(tasks).unlink()


class SubmitValidateReadsTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.gz = self.tmp / "reads.fq.gz"
        self.gz.write_bytes(b"\x1f\x8b\x08\x00rest")
        self.fq1 = self.tmp / "R1.fq"
        self.fq2 = self.tmp / "R2.fq"
        self.fq1.write_text("@r\nA\n+\nI\n")
        self.fq2.write_text("@r\nA\n+\nI\n")

    def tearDown(self):
        self._td.cleanup()

    def test_long_row_validates_only_reads(self):
        result = _validate([f"ds\tc\thifi_s\t5\t1\t{self.gz}\t-\thifi"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("count=1", result.stdout)

    def test_short_row_validates_both_files(self):
        result = _validate([f"ds\tc\ts\t5\t1\t{self.fq1}\t{self.fq2}"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("count=2", result.stdout)

    def test_short_row_missing_r2_fails(self):
        result = _validate([f"ds\tc\ts\t5\t1\t{self.fq1}\t{self.tmp / 'no.fq'}"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing or empty", result.stderr)

    def test_long_row_bad_gzip_fails(self):
        bad = self.tmp / "bad.fq.gz"
        bad.write_text("not gzip")
        result = _validate([f"ds\tc\tont_s\t5\t1\t{bad}\t-\tont"])
        self.assertEqual(result.returncode, 1)
        self.assertIn("gzip magic", result.stderr)


if __name__ == "__main__":
    unittest.main()
