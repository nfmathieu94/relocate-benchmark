"""callers/{mcclintock,temp2,telr}: run.sh with stub tools, normalize.py, keep lists.

No real tool is installed or run: each stub records its argv and writes a tiny output
in the tool's documented format, so the exact command and the normalized calls are
checked. Fixed parameters are those in docs/plans/2026-12-19-competitor-batch1.md.
"""
import csv
import json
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
if name == "mcclintock.py":
    out = Path(opt("-o")) / opt("-s") / "results"
    for method in opt("-m").split(","):
        d = out / method
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{opt('-s')}_{method}_nonredundant.bed").write_text(
            'track name="x" description="x"\n'
            f"Chr1\t999\t1002\tmPing|non-reference|1.0|{opt('-s')}|{method}|sr|\t0\t+\n"
            f"Chr1\t4999\t5002\tOs0004_Gaijin|reference|NA|{opt('-s')}|{method}|nonab|\t0\t-\n")
elif name == "TEMP2":
    out = Path(opt("-o"))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{opt('-p')}.insertion.bed").write_text(
        "#Chr\tStart\tEnd\tTransposonName\tTransposonFrequency\tStrand\tClass\tSupportReads\t"
        "ReferenceReads\t5primeSupport\t3primeSupport\tTSD\tReliability\t"
        "5primeJunctionSupport\t3primeJunctionSupport\n"
        "Chr1\t999\t1002\tOs0004_Gaijin:1:430:+\t0.9\t+\t1p1\t10\t1\t5\t5\tTTA\t100\t3\t2\n"
        "Chr1\t2999\t3002\tmPing:1:430:+\t0.9\t+\tsingleton\t1\t9\t1\t0\tunknown\t40\t0\t0\n")
elif name == "telr":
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
                     "te_bed6.bed", "inrefTEs.gff", "taxonomy.tsv"):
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


class McClintockAdapterTest(AdapterCase):
    adapter = "mcclintock"
    tools = ("mcclintock.py",)

    def setUp(self):
        super().setUp()
        self.env.update(R1=str(self.inputs / "R1.fq.gz"), R2=str(self.inputs / "R2.fq.gz"),
                        MCC_METHODS="relocate2,temp2", MCC_HOME=str(self.stub),
                        MCC_GFF=str(self.inputs / "inrefTEs.gff"),
                        MCC_TAXONOMY=str(self.inputs / "taxonomy.tsv"))

    def test_command_is_exact(self):
        result = self.run_adapter()
        self.assertEqual(result.returncode, 0, result.stderr)
        e, safe = self.env, str(self.outdir / "inputs" / "te_library.safe.fa")
        self.assertEqual(self.calls("mcclintock.py"), [[
            "-r", e["REFERENCE"], "-c", safe, "-g", e["MCC_GFF"], "-t", e["MCC_TAXONOMY"],
            "-1", e["R1"], "-2", e["R2"], "-p", "4", "-m", "relocate2,temp2",
            "-s", "S1", "-k", "minimal", "-o", str(self.outdir / "raw")]])
        self.assert_safe_library()
        self.assertTrue((self.outdir / ".run_complete").is_file())
        self.assert_rerun_safe()

    def test_normalize_per_method_files(self):
        self.assertEqual(self.run_adapter().returncode, 0)
        self.normalize(read=False)
        # several methods: no single calls.normalized.tsv (the pipeline scores one caller)
        self.assertFalse((self.outdir / "calls.normalized.tsv").exists())
        for method in ("relocate2", "temp2"):
            with open(self.outdir / f"calls.mcc-{method}.normalized.tsv") as fh:
                rows = list(csv.DictReader(fh, delimiter="\t"))
            self.assertEqual([(r["position"], r["te_family"], r["caller"]) for r in rows],
                             [("1000", "mPing#DNA/Harbinger", f"mcc-{method}")])

    def test_single_method_writes_calls_normalized(self):
        self.assertEqual(self.run_adapter(MCC_METHODS="temp2").returncode, 0)
        rows = self.normalize()
        self.assertEqual([(r["chrom"], r["position"], r["caller"]) for r in rows],
                         [("Chr1", "1000", "mcc-temp2")])

    def test_unknown_method_refuses(self):
        result = self.run_adapter(MCC_METHODS="temp2,bogus")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bogus", result.stderr)

    def test_missing_annotation_refuses(self):
        result = self.run_adapter(MCC_GFF=str(self.inputs / "missing.gff"))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.calls("mcclintock.py"), [])

    def test_refuses_partial_dir(self):
        self.assert_refuses_partial_dir()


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

    def test_normalize_applies_mcclintock_filter_and_names(self):
        self.assertEqual(self.run_adapter().returncode, 0)
        rows = self.normalize()
        self.assertEqual(rows, [{"chrom": "Chr1", "position": "1000",
                                 "te_family": "Os0004_Gaijin#MITE/Tourist", "tsd": "TTA",
                                 "strand": "+", "status": "unknown", "caller": "temp2",
                                 "sample": "S1"}])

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

    def setUp(self):
        super().setUp()
        self.env.update(READS=str(self.inputs / "reads.fastq.gz"), READ_TYPE="ont-hq")

    def test_command_is_exact_with_platform_preset(self):
        for read_type, preset in (("ont-hq", "ont"), ("ont", "ont"), ("hifi", "pacbio"),
                                  ("clr", "pacbio")):
            with self.subTest(read_type=read_type):
                self.log.unlink(missing_ok=True)
                outdir = self.root / "work" / read_type
                result = self.run_adapter(READ_TYPE=read_type, OUTDIR=str(outdir))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.calls("telr"), [[
                    "-i", str(outdir / "inputs" / "S1.fastq.gz"), "-r", self.env["REFERENCE"],
                    "-l", str(outdir / "inputs" / "te_library.safe.fa"), "-x", preset,
                    "-t", "4", "-o", str(outdir / "raw")]])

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


class KeepListTest(unittest.TestCase):
    def test_keep_lists_exist_and_name_final_tables(self):
        expected = {"mcclintock": "raw/*/results/*/*_nonredundant.bed",
                    "temp2": "raw/*.insertion.bed", "telr": "raw/*.telr.json"}
        for adapter, glob in expected.items():
            text = (REPO_ROOT / "callers" / adapter / "keep.txt").read_text()
            self.assertIn(glob, text.splitlines(), adapter)
            self.assertIn("inputs/te_name_map.tsv", text.splitlines(), adapter)


if __name__ == "__main__":
    unittest.main()
