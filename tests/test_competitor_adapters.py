"""callers/{temp2,telr}: run.sh with stub tools, normalize.py, keep lists.

No real tool is installed or run: each stub records its argv and writes a tiny output
in the tool's documented format, so the exact command and the normalized calls are
checked. Fixed parameters are those in docs/plans/2026-12-19-competitor-batch1.md.
"""
import csv
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))
from lib.calls import NORMALIZED_HEADER

TE_FASTA = ">mPing#DNA/Harbinger\nACGT\n>Os0004_Gaijin#MITE/Tourist\nGGCC\n"

# Each stub appends {"tool": name, "argv": [...]} to $STUB_LOG, then writes output.
STUB = r'''#!{python}
import json, os, sys
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"tool": name, "argv": args}) + "\n")
def opt(flag):
    return args[args.index(flag) + 1]
if name == "TEMP2":
    out = Path(opt("-o"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{opt('-p')}.insertion.bed").write_text(
        "#Chr\tStart\tEnd\tTransposonName\tTransposonFrequency\tStrand\tClass\tSupportReads\t"
        "ReferenceReads\t5primeSupport\t3primeSupport\tTSD\tReliability\t"
        "5primeJunctionSupport\t3primeJunctionSupport\n"
        "Chr1\t999\t1002\tOs0004_Gaijin:1:430:+\t0.9\t+\t1p1\t10\t1\t5\t5\tTTA\t100\t3\t2\n"
        "Chr1\t2999\t3002\tmPing:1:430:+\t0.9\t+\tsingleton\t1\t9\t1\t0\tunknown\t40\t0\t0\n")
elif name == "minimap2":
    # minimap2 -ax <preset> -t N ref reads > SAM on stdout
    print("@HD\tVN:1.6")
elif name == "samtools":
    if args[:1] == ["sort"]:
        sys.stdin.read()   # consume the SAM stream like the real sort
        Path(opt("-o")).write_text("bam")
    elif args[:1] == ["index"]:
        Path(args[-1] + ".bai").write_text("bai")
elif name == "tldr":
    out = opt("-o")
    Path(out + ".table.txt").write_text(
        "UUID\tChrom\tStart\tEnd\tStrand\tFamily\tSubfamily\tTSD\tFilter\n"
        "u1\tChr3\t99\t101\t+\tTourist\tOs0004_Gaijin\tTTA\tPASS\n"
        "u2\tChr3\t500\t502\t+\tHarbinger\tmPing\tTAA\tShortIns\n")
elif name == "telr":
    Path(os.environ["STUB_LOG"] + ".telr_input").write_text(Path(opt("-i")).read_text())
    Path(os.environ["STUB_LOG"] + ".telr_cwd").write_text(os.getcwd())
    out = Path(opt("-o"))
    out.mkdir(parents=True, exist_ok=True)
    sample = Path(opt("-i")).name.split(".")[0]
    (out / f"{sample}.telr.json").write_text(json.dumps([
        {"type": "non-reference", "chrom": "Chr2", "start": 49, "end": 52,
         "family": "Os0004_Gaijin", "strand": "-", "tsd_sequence": "TAA",
         "genotype": "0/1"}]))
'''


class AdapterCase(unittest.TestCase):
    adapter = None
    tools = ()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self._tmp.name)
        self.stub = root / "stub"
        self.stub.mkdir()
        for name in self.tools:
            (self.stub / name).write_text(STUB.replace("{python}", sys.executable))
            (self.stub / name).chmod(0o755)
        self.inputs = root / "in"
        self.inputs.mkdir()
        for name in ("R1.fq.gz", "R2.fq.gz", "reads.fastq.gz", "ref.fa", "ref.fa.bwt",
                     "te_bed6.bed"):
            (self.inputs / name).write_text("x\n")
        (self.inputs / "te.fa").write_text(TE_FASTA)
        self.outdir = root / "work" / "S1"
        self.log = root / "stub.log"
        self.env = {
            "PATH": f"{self.stub}:/usr/bin:/bin", "HOME": str(root),
            "STUB_LOG": str(self.log), "PY": sys.executable,
            "SAMPLE": "S1", "REFERENCE": str(self.inputs / "ref.fa"),
            "TE_LIBRARY": str(self.inputs / "te.fa"),
            "REPEATMASKER": str(self.inputs / "rm.out"), "TE_NAME": "repeat",
            "OUTDIR": str(self.outdir), "THREADS": "4",
            "ADAPTER_DIR": f"callers/{self.adapter}",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def run_adapter(self, **overrides):
        env = {**self.env, **{k: v for k, v in overrides.items() if v is not None}}
        for k, v in overrides.items():
            if v is None:
                env.pop(k, None)
        return subprocess.run(["bash", str(REPO_ROOT / "callers" / self.adapter / "run.sh")],
                              cwd=REPO_ROOT, env=env, capture_output=True, text=True)

    def calls(self, tool):
        if not self.log.exists():
            return []
        return [c["argv"] for c in map(json.loads, self.log.read_text().splitlines())
                if c["tool"] == tool]

    def normalize(self, read=True):
        result = subprocess.run(
            [sys.executable, str(REPO_ROOT / "callers" / self.adapter / "normalize.py"),
             "--outdir", str(self.outdir), "--sample", "S1", "--te-name", "repeat",
             "--target", "ALL"], cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        if not read:
            return None
        with open(self.outdir / "calls.normalized.tsv") as fh:
            reader = csv.DictReader(fh, delimiter="\t")
            self.assertEqual(reader.fieldnames, NORMALIZED_HEADER)
            return list(reader)

    def assert_safe_library(self):
        inputs = self.outdir / "inputs"
        self.assertEqual((inputs / "te_library.safe.fa").read_text(),
                         ">mPing\nACGT\n>Os0004_Gaijin\nGGCC\n")
        self.assertIn("Os0004_Gaijin\tOs0004_Gaijin#MITE/Tourist",
                      (inputs / "te_name_map.tsv").read_text())

    def assert_rerun_safe(self):
        n = len(self.log.read_text().splitlines())
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already complete", result.stdout)
        self.assertEqual(len(self.log.read_text().splitlines()), n)   # tool not rerun

    def assert_refuses_partial_dir(self):
        self.outdir.mkdir(parents=True)
        (self.outdir / "leftover").write_text("x")
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing", result.stderr)


class Temp2AdapterTest(AdapterCase):
    adapter = "temp2"
    tools = ("TEMP2",)

    def setUp(self):
        super().setUp()
        self.env.update(R1=str(self.inputs / "R1.fq.gz"), R2=str(self.inputs / "R2.fq.gz"),
                        TEMP2_HOME=str(self.stub), TEMP2_TE_BED=str(self.inputs / "te_bed6.bed"))

    def test_command_is_exact_defaults_only(self):
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        e, safe = self.env, str(self.outdir / "inputs" / "te_library.safe.fa")
        self.assertEqual(self.calls("TEMP2"), [[
            "insertion", "-l", e["R1"], "-r", e["R2"], "-I", e["REFERENCE"],
            "-g", e["REFERENCE"], "-R", safe, "-t", e["TEMP2_TE_BED"],
            "-o", str(self.outdir / "raw"), "-p", "S1", "-c", "4"]])
        self.assert_safe_library()
        self.assert_rerun_safe()

    def test_normalize_applies_published_filter_and_names(self):
        self.assertEqual(self.run_adapter().returncode, 0)
        rows = self.normalize()
        self.assertEqual(rows, [{"chrom": "Chr1", "position": "1000",
                                 "te_family": "Os0004_Gaijin#MITE/Tourist", "tsd": "TTA",
                                 "strand": "+", "status": "unknown", "caller": "temp2",
                                 "sample": "S1"}])

    def test_annotation_found_by_reference_and_library_hash(self):
        import hashlib
        safe = b">mPing\nACGT\n>Os0004_Gaijin\nGGCC\n"
        key = "ref.fa." + hashlib.sha256(safe).hexdigest()[:16]
        root = self.root / "ann"
        bed = root / key / "ref.fa.te.bed6"
        bed.parent.mkdir(parents=True)
        bed.write_text("Chr1\t0\t10\tmPing\t300\t+\n")
        result = self.run_adapter(TEMP2_TE_BED=None, COMPETITOR_ANNOTATION_ROOT=str(root))
        self.assertEqual(result.returncode, 0, result.stderr)
        argv = self.calls("TEMP2")[0]
        self.assertEqual(argv[argv.index("-t") + 1], str(bed))

    def test_missing_annotation_refuses_with_its_path(self):
        result = self.run_adapter(TEMP2_TE_BED=None,
                                  COMPETITOR_ANNOTATION_ROOT=str(self.root / "none"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ref.fa.te.bed6", result.stderr)
        self.assertEqual(self.calls("TEMP2"), [])

    def test_unindexed_reference_refuses(self):
        (self.inputs / "ref.fa.bwt").unlink()
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bwa", result.stderr)

    def test_refuses_partial_dir(self):
        self.assert_refuses_partial_dir()


class TelrAdapterTest(AdapterCase):
    adapter = "telr"
    tools = ("telr",)

    FASTQ = "@r1\nACGT\n+\nIIII\n"

    def setUp(self):
        super().setUp()
        import gzip
        (self.inputs / "reads.fastq.gz").write_bytes(gzip.compress(self.FASTQ.encode()))
        self.scratch = self.root / "scratch"
        self.env.update(READS=str(self.inputs / "reads.fastq.gz"), READ_TYPE="ont-hq",
                        COMPETITOR_SCRATCH=str(self.scratch))

    def test_gzipped_reads_are_decompressed_to_scratch_and_cleaned_up(self):
        # TELR accepts only .fasta/.fastq/.fa/.fq or .bam (TELR_input.py); job 33426165
        # failed on reads.fastq.gz ("Input reads/alignments format not recognized").
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        reads = self.calls("telr")[0][1]
        self.assertRegex(reads, rf"^{re.escape(str(self.scratch))}/telr\.S1\.[^/]+/S1\.fastq$")
        self.assertEqual(Path(str(self.log) + ".telr_input").read_text(), self.FASTQ)
        self.assertEqual(list(self.scratch.iterdir()), [])   # staging dir removed

    def test_telr_runs_inside_its_run_dir_with_absolute_paths(self):
        # TELR runs RepeatMasker in its working directory; job 33427053 left a 0.5 GB
        # RM_* temp dir in the checkout root. It must run from OUTDIR/raw.
        result = self.run_adapter(OUTDIR="work/rel/S1")   # relative, like the pipeline
        self.assertEqual(result.returncode, 0, result.stderr)
        outdir = (REPO_ROOT / "work/rel/S1")
        try:
            self.assertEqual(Path(str(self.log) + ".telr_cwd").read_text(), str(outdir / "raw"))
            argv = self.calls("telr")[0]
            for flag in ("-i", "-r", "-l", "-o"):
                self.assertTrue(argv[argv.index(flag) + 1].startswith("/"), flag)
            self.assertEqual(argv[argv.index("-o") + 1], str(outdir / "raw"))
            self.assertTrue((outdir / ".run_complete").is_file())
        finally:
            import shutil
            shutil.rmtree(REPO_ROOT / "work", ignore_errors=True)

    def test_uncompressed_reads_are_linked_not_copied(self):
        plain = self.inputs / "reads.fastq"
        plain.write_text(self.FASTQ)
        result = self.run_adapter(READS=str(plain))
        self.assertEqual(result.returncode, 0, result.stderr)
        staged = self.outdir / "inputs" / "S1.fastq"
        self.assertEqual(self.calls("telr")[0][1], str(staged))
        self.assertTrue(staged.is_symlink())

    def test_command_is_exact_with_platform_preset(self):
        for read_type, preset in (("ont-hq", "ont"), ("ont", "ont"), ("hifi", "pacbio"),
                                  ("clr", "pacbio")):
            with self.subTest(read_type=read_type):
                self.log.unlink(missing_ok=True)
                outdir = self.root / "work" / read_type
                result = self.run_adapter(READ_TYPE=read_type, OUTDIR=str(outdir))
                self.assertEqual(result.returncode, 0, result.stderr)
                argv = self.calls("telr")[0]
                self.assertEqual(argv[0], "-i")
                self.assertEqual(argv[2:], [
                    "-r", self.env["REFERENCE"],
                    "-l", str(outdir / "inputs" / "te_library.safe.fa"), "-x", preset,
                    "-t", "4", "-o", str(outdir / "raw")])

    def test_normalize(self):
        self.assertEqual(self.run_adapter().returncode, 0)
        self.assert_safe_library()
        self.assertEqual(self.normalize(), [{
            "chrom": "Chr2", "position": "50", "te_family": "Os0004_Gaijin#MITE/Tourist",
            "tsd": "TAA", "strand": "-", "status": "heterozygous", "caller": "telr",
            "sample": "S1"}])
        self.assert_rerun_safe()

    def test_short_read_type_refuses(self):
        result = self.run_adapter(READ_TYPE="short")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("READ_TYPE", result.stderr)

    def test_refuses_partial_dir(self):
        self.assert_refuses_partial_dir()


class TldrAdapterTest(AdapterCase):
    adapter = "tldr"
    tools = ("minimap2", "samtools", "tldr")

    def setUp(self):
        super().setUp()
        (self.inputs / "ref.fa.fai").write_text("Chr3\t1000\n")
        self.env.update(READS=str(self.inputs / "reads.fastq.gz"), READ_TYPE="ont-hq")

    def test_commands_are_exact_with_platform_preset(self):
        for read_type, preset in (("ont-hq", "map-ont"), ("ont", "map-ont"),
                                  ("hifi", "map-hifi"), ("clr", "map-pb")):
            with self.subTest(read_type=read_type):
                self.log.unlink(missing_ok=True)
                outdir = self.root / "work" / read_type
                result = self.run_adapter(READ_TYPE=read_type, OUTDIR=str(outdir))
                self.assertEqual(result.returncode, 0, result.stderr)
                e, raw = self.env, outdir / "raw"
                self.assertEqual(self.calls("minimap2"), [[
                    "-ax", preset, "-t", "4", e["REFERENCE"], e["READS"]]])
                self.assertEqual(self.calls("samtools")[0][:1], ["sort"])
                self.assertEqual(self.calls("tldr"), [[
                    "-b", str(raw / "S1.bam"), "-e", str(outdir / "inputs" / "tldr_library.fa"),
                    "-r", e["REFERENCE"], "-p", "4", "-o", str(raw / "S1")]])
                self.assertEqual((outdir / "inputs" / "tldr_library.fa").read_text(),
                                 ">Harbinger:mPing\nACGT\n>Tourist:Os0004_Gaijin\nGGCC\n")

    def test_size_limits_passed_only_when_set(self):
        result = self.run_adapter(TLDR_MIN_TE_LEN="80", TLDR_MAX_TE_LEN="16547")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("tldr")[0][-4:],
                         ["--min_te_len", "80", "--max_te_len", "16547"])

    def test_normalize_pass_only(self):
        self.assertEqual(self.run_adapter().returncode, 0)
        self.assertEqual(self.normalize(), [{
            "chrom": "Chr3", "position": "100", "te_family": "Os0004_Gaijin#MITE/Tourist",
            "tsd": "TTA", "strand": "+", "status": "unknown", "caller": "tldr",
            "sample": "S1"}])
        self.assert_rerun_safe()

    def test_unindexed_reference_refuses(self):
        (self.inputs / "ref.fa.fai").unlink()
        result = self.run_adapter()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("faidx", result.stderr)

    def test_short_read_type_refuses(self):
        result = self.run_adapter(READ_TYPE="short")
        self.assertNotEqual(result.returncode, 0)

    def test_refuses_partial_dir(self):
        self.assert_refuses_partial_dir()


class KeepListTest(unittest.TestCase):
    def test_keep_lists_exist_and_name_final_tables(self):
        expected = {"temp2": "raw/*.insertion.bed", "telr": "raw/*.telr.json",
                    "tldr": "raw/*.table.txt"}
        for adapter, glob in expected.items():
            text = (REPO_ROOT / "callers" / adapter / "keep.txt").read_text()
            self.assertIn(glob, text.splitlines(), adapter)
            self.assertIn("inputs/te_name_map.tsv", text.splitlines(), adapter)


if __name__ == "__main__":
    unittest.main()


class TelrCondaShimTest(unittest.TestCase):
    """TELR's export_env runs `conda env export --name TELR --file F` after writing its
    results; under pixi there is no conda, so callers/telr/bin/conda answers that one call
    with the environment's package list (from $CONDA_PREFIX/conda-meta)."""
    SHIM = REPO_ROOT / "callers" / "telr" / "bin" / "conda"

    def run_shim(self, *args, prefix=None):
        env = {"PATH": "/usr/bin:/bin"}
        if prefix:
            env["CONDA_PREFIX"] = str(prefix)
        return subprocess.run(["bash", str(self.SHIM), *args], env=env,
                              capture_output=True, text=True)

    def test_env_export_writes_package_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / "env"
            (prefix / "conda-meta").mkdir(parents=True)
            for name in ("telr-1.1-pyhdfd78af_0", "sniffles-1.0.12-h8b12597_1"):
                (prefix / "conda-meta" / f"{name}.json").write_text("{}")
            (prefix / "conda-meta" / "history").write_text("")
            out = Path(tmp) / "conda_env.yml.tmp"
            result = self.run_shim("env", "export", "--name", "TELR", "--file", str(out),
                                   prefix=prefix)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(out.read_text(),
                             "name: TELR\n# pixi environment " + str(prefix) + "\n"
                             "dependencies:\n  - sniffles-1.0.12-h8b12597_1\n"
                             "  - telr-1.1-pyhdfd78af_0\n")

    def test_anything_else_refuses(self):
        result = self.run_shim("install", "x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("only", result.stderr)

    def test_env_sh_puts_shim_on_path(self):
        self.assertIn('readlink -f "${ADAPTER_DIR:-callers/telr}/bin"):$PATH', (REPO_ROOT / "callers/telr/env.sh").read_text())


class CompetitorEnvRootTest(unittest.TestCase):
    """env.sh activates ${COMPETITOR_ENV_ROOT:-env/callers}/<tool>/pixi.toml (user decision
    2026-12-19: runs from main use the competitors worktree's environments, no copies),
    refusing when that root's pixi.lock differs from the repo's committed lock."""

    PIXI = ('#!/usr/bin/bash\nprintf "%s\\n" "$*" >> "$STUB_LOG"\n'
            'echo "export STUB_ACTIVATED=1"\n')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.stub = self.root / "stub"
        self.stub.mkdir()
        (self.stub / "pixi").write_text(self.PIXI)
        (self.stub / "pixi").chmod(0o755)
        self.log = self.root / "pixi.log"
        self.envroot = self.root / "envs"
        for tool in ("temp2", "tldr", "telr"):
            d = self.envroot / tool
            d.mkdir(parents=True)
            (d / "pixi.toml").write_text("[workspace]\n")
            (d / "pixi.lock").write_bytes(
                (REPO_ROOT / "env" / "callers" / tool / "pixi.lock").read_bytes())
        (self.envroot / "temp2" / "src").mkdir()
        (self.envroot / "temp2" / "src" / "TEMP2").write_text("#!/bin/sh\n")

    def tearDown(self):
        self._tmp.cleanup()

    def source(self, tool, **env):
        script = (f"source callers/_competitor_common.sh; source callers/{tool}/env.sh; "
                  'echo "ACTIVATED=${STUB_ACTIVATED:-0} TEMP2_HOME=${TEMP2_HOME:-}"')
        full = {"PATH": f"{self.stub}:/usr/bin:/bin", "HOME": str(self.root),
                "STUB_LOG": str(self.log), "ADAPTER_DIR": f"callers/{tool}", **env}
        return subprocess.run(["bash", "-c", script], cwd=REPO_ROOT, env=full,
                              capture_output=True, text=True)

    def pixi_calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_env_root_variable_selects_the_manifest(self):
        for tool in ("temp2", "tldr", "telr"):
            with self.subTest(tool=tool):
                self.log.unlink(missing_ok=True)
                r = self.source(tool, COMPETITOR_ENV_ROOT=str(self.envroot))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("ACTIVATED=1", r.stdout)
                self.assertEqual(self.pixi_calls(), [
                    f"shell-hook --frozen --manifest-path {self.envroot}/{tool}/pixi.toml"])

    def test_temp2_home_follows_the_env_root(self):
        r = self.source("temp2", COMPETITOR_ENV_ROOT=str(self.envroot))
        self.assertIn(f"TEMP2_HOME={self.envroot}/temp2/src", r.stdout)

    def test_default_root_is_the_repo_env_callers(self):
        r = self.source("tldr")
        self.assertEqual(self.pixi_calls(),
                         ["shell-hook --frozen --manifest-path env/callers/tldr/pixi.toml"])

    def test_tldr_env_name_selects_another_environment(self):
        # TLDR control run (user approval 2026-12-21): the author-pinned environment
        # env/callers/tldr-authorpins is selected with TLDR_ENV_NAME; the default stays tldr.
        d = self.envroot / "tldr-authorpins"
        d.mkdir()
        (d / "pixi.toml").write_text("[workspace]\n")
        lock = REPO_ROOT / "env" / "callers" / "tldr-authorpins" / "pixi.lock"
        if not lock.is_file():
            self.skipTest("env/callers/tldr-authorpins/pixi.lock not committed yet")
        (d / "pixi.lock").write_bytes(lock.read_bytes())
        r = self.source("tldr", COMPETITOR_ENV_ROOT=str(self.envroot),
                        TLDR_ENV_NAME="tldr-authorpins")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.pixi_calls(), [
            f"shell-hook --frozen --manifest-path {self.envroot}/tldr-authorpins/pixi.toml"])

    def test_tldr_env_name_default_is_tldr(self):
        r = self.source("tldr", COMPETITOR_ENV_ROOT=str(self.envroot))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.pixi_calls(), [
            f"shell-hook --frozen --manifest-path {self.envroot}/tldr/pixi.toml"])

    def test_different_lock_refuses(self):
        (self.envroot / "tldr" / "pixi.lock").write_text("other lock\n")
        r = self.source("tldr", COMPETITOR_ENV_ROOT=str(self.envroot))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pixi.lock", r.stderr)
        self.assertEqual(self.pixi_calls(), [])

    def test_missing_manifest_refuses(self):
        r = self.source("telr", COMPETITOR_ENV_ROOT=str(self.root / "nowhere"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.pixi_calls(), [])


class CompetitorPythonPinnedTest(unittest.TestCase):
    """The helper's Python is fixed when callers/_competitor_common.sh is sourced, before
    env.sh activates a tool environment (TELR's env ships Python 3.6, which cannot import
    lib/competitor_calls.py; job 33355502 failed that way)."""

    def test_safe_library_ignores_python_from_an_activated_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            good = tmp / "good"
            good.mkdir()
            (good / "python3.12").symlink_to(sys.executable)
            bad = tmp / "toolenv"
            bad.mkdir()
            for name in ("python3", "python3.12"):
                (bad / name).write_text("#!/bin/sh\necho 'old python from tool env' >&2\nexit 1\n")
                (bad / name).chmod(0o755)
            (tmp / "te.fa").write_text(">mPing#DNA/Harbinger\nACGT\n")
            script = ("source callers/_competitor_common.sh; "
                      f"export PATH={bad}:$PATH; "   # what env.sh activation does
                      f"OUTDIR={tmp}/out TE_LIBRARY={tmp}/te.fa competitor_safe_library")
            r = subprocess.run(["bash", "-c", script], cwd=REPO_ROOT, capture_output=True,
                               text=True, env={"PATH": f"{good}:/usr/bin:/bin",
                                               "HOME": str(tmp)})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual((tmp / "out" / "inputs" / "te_library.safe.fa").read_text(),
                             ">mPing\nACGT\n")
