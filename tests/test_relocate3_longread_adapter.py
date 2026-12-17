"""callers/relocate3-longread: run.sh with stub tools, normalize.py, wiring."""
import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
ADAPTER = REPO_ROOT / "callers" / "relocate3-longread"
FIXTURE = (
    REPO_ROOT / "tests" / "fixtures" / "relocate3_longread"
    / "ALL.repeat.all_nonref_insert.characTErized.txt"
)


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


config_env = _load("config_env_lr", REPO_ROOT / "pipeline" / "config_env.py")

# Records argv as JSON; `run-all` writes the characterized table where the
# real long-read pipeline does (<-o>/results/<target>.<te-name>....txt).
STUB_RELOCATE3 = r'''#!{python}
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
if args[:1] in (["--version"], ["-V"]):
    print("relocaTE3 9.9.9-stub")
    sys.exit(0)
if args == ["run-all", "--help"]:
    print(os.environ.get("STUB_HELP", "usage: relocaTE3 run-all [--read-type {short,ont}]"))
    sys.exit(0)
if args[:1] == ["run-all"]:
    out = Path(args[args.index("-o") + 1]) / "results"
    out.mkdir(parents=True, exist_ok=True)
    te = args[args.index("--te-name") + 1]
    (out / f"ALL.{te}.all_nonref_insert.characTErized.txt").write_text(
        os.environ.get("STUB_CHAR_TEXT", ""))
'''
STUB_GIT = "#!/bin/sh\necho 0123456789abcdef0123456789abcdef01234567\n"
STUB_PIXI = "#!/bin/sh\necho 'export STUB_PIXI_ACTIVATED=1'\n"
STUB_NOOP = "#!/bin/sh\nexit 0\n"
CPU_AVX2 = "processor\t: 0\nflags\t\t: fpu sse4_2 avx avx2 fma\n"
CPU_NO_AVX2 = "processor\t: 0\nflags\t\t: fpu sse4_2 avx\n"


class LongReadAdapterRunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self._tmp.name)
        stub = root / "stub"
        stub.mkdir()
        for name, text in (
            ("relocaTE3", STUB_RELOCATE3.replace("{python}", sys.executable)),
            ("git", STUB_GIT),
            ("pixi", STUB_PIXI),
            ("minimap2", STUB_NOOP),
            ("samtools", STUB_NOOP),
            ("bcftools", STUB_NOOP),
        ):
            (stub / name).write_text(text)
            (stub / name).chmod(0o755)
        self.repo = root / "rt3"
        self.repo.mkdir()
        (self.repo / "pixi.toml").write_text("[workspace]\n")
        inputs = root / "in"
        inputs.mkdir()
        for name in ("reads.fq.gz", "ref.fa", "te.fa", "rm.out"):
            (inputs / name).write_text("x\n")
        self.cpuinfo = root / "cpuinfo"
        self.cpuinfo.write_text(CPU_AVX2)
        self.outdir = root / "work" / "LR1"
        self.log = root / "stub.log"
        self.env = {
            "PATH": f"{stub}:/usr/bin:/bin",
            "HOME": str(root),
            "STUB_LOG": str(self.log),
            "SAMPLE": "LR1",
            "READS": str(inputs / "reads.fq.gz"),
            "READ_TYPE": "ont",
            "REFERENCE": str(inputs / "ref.fa"),
            "TE_LIBRARY": str(inputs / "te.fa"),
            "REPEATMASKER": str(inputs / "rm.out"),
            "TE_NAME": "repeat",
            "OUTDIR": str(self.outdir),
            "THREADS": "4",
            "RT3_REPO": str(self.repo),
            "RT3_CPUINFO": str(self.cpuinfo),
            "ADAPTER_DIR": "callers/relocate3-longread",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def run_adapter(self, **overrides):
        env = dict(self.env)
        for key, value in overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return subprocess.run(
            ["bash", str(ADAPTER / "run.sh")],
            cwd=REPO_ROOT, env=env, capture_output=True, text=True,
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def run_all_calls(self):
        return [c for c in self.calls()
                if c[:1] == ["run-all"] and c != ["run-all", "--help"]]

    def test_run_all_argument_list_is_exact(self):
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        e = self.env
        self.assertEqual(self.run_all_calls(), [[
            "run-all", "--read-type", "ont", "-1", e["READS"],
            "-g", e["REFERENCE"], "-T", e["TE_LIBRARY"],
            "--repeatmasker", e["REPEATMASKER"],
            "--consensus-engine", "abpoa", "--te-name", "repeat",
            "-n", "LR1", "-o", f"{self.outdir}/raw", "--threads", "4",
        ]])
        self.assertTrue((self.outdir / ".run_complete").is_file())

    def test_optional_knobs_are_passed(self):
        result = self.run_adapter(
            RT3_CONSENSUS_ENGINE="spoa", RT3_MIN_DEPTH="3",
            RT3_FAMILY_MAP="/maps/fam.tsv", REPEATMASKER=None, TE_NAME="mPing",
            READ_TYPE="hifi", RT3_CPUINFO=str(self.root / "absent"),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        e = self.env
        self.assertEqual(self.run_all_calls(), [[
            "run-all", "--read-type", "hifi", "-1", e["READS"],
            "-g", e["REFERENCE"], "-T", e["TE_LIBRARY"],
            "--consensus-engine", "spoa", "--te-name", "mPing",
            "-n", "LR1", "-o", f"{self.outdir}/raw", "--threads", "4",
            "--min-depth", "3", "--family-map", "/maps/fam.tsv",
        ]])

    def test_te_name_defaults_to_repeat(self):
        result = self.run_adapter(TE_NAME=None)
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.run_all_calls()[0]
        self.assertEqual(argv[argv.index("--te-name") + 1], "repeat")

    def test_provenance_records_commit_and_version(self):
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        prov = (self.outdir / "provenance.txt").read_text()
        self.assertIn("0123456789abcdef0123456789abcdef01234567", prov)
        self.assertIn("relocaTE3 9.9.9-stub", prov)
        self.assertIn("0123456789abcdef0123456789abcdef01234567", result.stdout)

    def test_skips_when_run_complete(self):
        self.outdir.mkdir(parents=True)
        (self.outdir / ".run_complete").write_text("done\n")
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipping", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_refuses_incomplete_non_empty_run_dir(self):
        # A resumed run would be timed (time -v) for its remaining stages
        # only, and run-all would reuse stages made with other options.
        (self.outdir / "raw" / "longread").mkdir(parents=True)
        (self.outdir / "raw" / "longread" / "LR1.lr.bam").write_text("partial")
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing incomplete non-empty run dir", result.stderr)
        self.assertIn(str(self.outdir), result.stderr)
        self.assertEqual(self.run_all_calls(), [])
        self.assertFalse((self.outdir / "provenance.txt").exists())

    def test_empty_existing_run_dir_is_fine(self):
        self.outdir.mkdir(parents=True)
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.run_all_calls()), 1)

    def test_refuses_without_pixi(self):
        (self.root / "stub" / "pixi").unlink()
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pixi", result.stderr)
        self.assertEqual(self.run_all_calls(), [])

    def test_refuses_relocate3_without_long_read_support(self):
        result = self.run_adapter(
            STUB_HELP="usage: relocaTE3 run-all [-1 R1] [-2 R2] [--tsd TSD]")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("--read-type", result.stderr)
        self.assertEqual(self.run_all_calls(), [])
        self.assertFalse((self.outdir / ".run_complete").exists())

    def test_refuses_short_or_missing_read_type(self):
        for value in ("short", "", None):
            with self.subTest(read_type=value):
                result = self.run_adapter(READ_TYPE=value)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("READ_TYPE", result.stderr)
                self.assertEqual(self.run_all_calls(), [])

    def test_refuses_abpoa_without_avx2(self):
        self.cpuinfo.write_text(CPU_NO_AVX2)
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AVX2", result.stderr)
        self.assertEqual(self.run_all_calls(), [])
        self.assertFalse((self.outdir / ".run_complete").exists())

    def test_refuses_missing_rt3_pixi_env(self):
        (self.repo / "pixi.toml").unlink()
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pixi.toml", result.stderr)
        self.assertEqual(self.run_all_calls(), [])

    def test_fails_when_characterized_table_missing(self):
        stub = self.root / "stub" / "relocaTE3"
        stub.write_text(STUB_RELOCATE3.replace("{python}", sys.executable)
                        .replace("if args[:1] == [\"run-all\"]:", "if False:"))
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("characTErized", result.stderr)
        self.assertFalse((self.outdir / ".run_complete").exists())


class LongReadNormalizeTest(unittest.TestCase):
    def setUp(self):
        self.normalize = _load("lr_normalize", ADAPTER / "normalize.py")
        self._tmp = tempfile.TemporaryDirectory()
        self.outdir = Path(self._tmp.name) / "LR1"
        results = self.outdir / "raw" / "results"
        results.mkdir(parents=True)
        shutil.copy(FIXTURE, results / FIXTURE.name)

    def tearDown(self):
        self._tmp.cleanup()

    def rows(self):
        with open(self.outdir / "calls.normalized.tsv") as fh:
            return list(csv.DictReader(fh, delimiter="\t"))

    def test_normalizes_fixture_with_longread_caller(self):
        rc = self.normalize.main(
            ["--outdir", str(self.outdir), "--sample", "LR1", "--te-name", "repeat",
             "--target", "ALL"])
        self.assertEqual(rc, 0)
        rows = self.rows()
        self.assertEqual(len(rows), 3)
        self.assertEqual({r["caller"] for r in rows}, {"relocate3-longread"})
        self.assertEqual(
            [(r["chrom"], r["position"], r["te_family"], r["status"]) for r in rows],
            [("Chr3", "10001", "mPing", "homozygous"),
             ("Chr3", "250001", "Ping", "heterozygous"),
             ("Chr3", "500101", "mPing", "somatic_insertion")])

    def test_te_name_defaults_to_repeat(self):
        self.assertEqual(
            self.normalize.main(["--outdir", str(self.outdir), "--sample", "LR1"]), 0)
        self.assertEqual(len(self.rows()), 3)

    def test_caller_argument_overrides_name(self):
        self.normalize.main(["--outdir", str(self.outdir), "--sample", "LR1",
                             "--caller", "rt3-lr-x"])
        self.assertEqual({r["caller"] for r in self.rows()}, {"rt3-lr-x"})

    def test_missing_table_raises(self):
        (self.outdir / "raw" / "results" / FIXTURE.name).unlink()
        with self.assertRaises(FileNotFoundError):
            self.normalize.main(["--outdir", str(self.outdir), "--sample", "LR1"])


LR_CONFIG = """\
[run]
work_root = "runs"
threads = 8

[scoring]
match_window = 10

[datasets.d1]
panel_root   = "/panel"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"

[callers.relocate3-longread]
enabled          = true
adapter          = "callers/relocate3-longread"
repo             = "/pinned/rt3"
consensus_engine = "abpoa"
min_depth        = 3
family_map       = "/maps/fam.tsv"
"""


class LongReadWiringTest(unittest.TestCase):
    def test_caller_env_maps_config_keys(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "lr.toml"
            cfg.write_text(LR_CONFIG)
            out = config_env.run(
                ["--config", str(cfg), "caller-env", "relocate3-longread"])
        self.assertEqual(
            set(out.splitlines()),
            {"RT3_REPO='/pinned/rt3'", "RT3_CONSENSUS_ENGINE='abpoa'",
             "RT3_MIN_DEPTH='3'", "RT3_FAMILY_MAP='/maps/fam.tsv'"})

    def test_display_label(self):
        from dashboard.data.loaders import pretty_caller as dash_pretty
        for fn in (dash_pretty, config_env.pretty_caller):
            with self.subTest(fn=fn.__module__):
                self.assertEqual(fn("relocate3-longread"), "RelocaTE3 long-read")
                self.assertEqual(fn("relocate3"), "RelocaTE3")
                self.assertEqual(fn("relocate3-bwa-bwa"), "RelocaTE3-bwa/bwa")

    def test_l8_display_label(self):
        # config_env.py is hash-pinned (checkpoint-213a0df.source.json), so its
        # `labels` mode takes the L8 label from the profile's `label` key
        # (tests/test_longread_profile.py); the dashboard and R map the key.
        from dashboard.data.loaders import pretty_caller as dash_pretty
        self.assertEqual(dash_pretty("relocate3-longread-l8"), "RelocaTE3 long-read L8")

    @unittest.skipUnless(shutil.which("Rscript"), "Rscript not on PATH")
    def test_r_report_label_matches(self):
        out = subprocess.run(
            ["Rscript", "-e",
             'source("scoring/report_lib.R"); '
             'cat(pretty_caller(c("relocate3-longread", "relocate3", '
             '"relocate3-bwa-bwa", "relocate2", "relocate3-longread-l8")), '
             'sep = "\\n")'],
            cwd=REPO_ROOT, capture_output=True, text=True, check=True,
        ).stdout.splitlines()
        self.assertEqual(out, ["RelocaTE3 long-read", "RelocaTE3",
                               "RelocaTE3-bwa/bwa", "RelocaTE2",
                               "RelocaTE3 long-read L8"])

    def test_array_partition_is_avx2_epyc_and_submit_does_not_override(self):
        # abPOA needs AVX2: every array task runs on epyc (AMD Milan) through
        # the array script's own directive; submit must not pass another -p.
        array = (REPO_ROOT / "pipeline" / "run_benchmark_array.sh").read_text()
        self.assertRegex(array, r"(?m)^#SBATCH -p epyc$")
        submit = (REPO_ROOT / "pipeline" / "submit_benchmark.sh").read_text()
        self.assertNotIn("--partition", submit)
        self.assertIsNone(re.search(r"(?m)(sbatch|^)\s+-p\s", submit))


if __name__ == "__main__":
    unittest.main()
