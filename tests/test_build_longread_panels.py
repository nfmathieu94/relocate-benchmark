"""scripts/build_longread_panels.py: real-data panel manifests + read symlinks.

All inputs are toy files in temporary directories; nothing outside them is
touched.
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

_spec = importlib.util.spec_from_file_location(
    "build_longread_panels", REPO_ROOT / "scripts" / "build_longread_panels.py"
)
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

from lib.panel import panel_path, read_panel_manifest  # noqa: E402

CSV = (
    "Line,File,Batch\n"
    "G_57,G_57_trim_R[12].fastq.gz,seqplate1\n"
    "A119_0,A119_0_trim_R[12].fastq.gz,A119_0\n"
    "A119_1.2,A119_1.2_trim_R[12].fastq.gz,A119_2\n"
    "NB_1,NB_1_trim_R[12].fastq.gz,NB_1\n"
    "NB_2,NB_2_trim_R[12].fastq.gz,NB_2\n"
    "NBX_1,NBX_1_trim_R[12].fastq.gz,NBX_1\n"
)


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "panels"
        self.ont_a = self.tmp / "ont_a"
        self.ont_b = self.tmp / "ont_b"
        self.trim = self.tmp / "trim"
        for d in (self.ont_a, self.ont_b, self.trim):
            d.mkdir()
        (self.ont_a / "A119.ont.fq.gz").write_bytes(b"\x1f\x8b")
        (self.ont_b / "NB.ont.fq.gz").write_bytes(b"\x1f\x8b")
        for lib in ("G_57", "A119_0", "A119_1.2", "NB_1", "NB_2", "NBX_1"):
            for mate in ("R1", "R2"):
                (self.trim / f"{lib}_trim_{mate}.fastq.gz").write_bytes(b"\x1f\x8b")
        self.csv = self.tmp / "samples.csv"
        self.csv.write_text(CSV)

    def tearDown(self):
        self._tmp.cleanup()

    def argv(self, *extra):
        return [
            "--out-root", str(self.out),
            "--lines", "A119,NB",
            "--ont-dir", str(self.ont_a),
            "--ont-dir", str(self.ont_b),
            "--illumina-csv", str(self.csv),
            "--illumina-dir", str(self.trim),
            *extra,
        ]

    def run_main(self, *extra):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = build.main(self.argv(*extra))
        return code, err.getvalue()


class TestRealOnt(_Base):
    def test_manifest_rows_and_symlinks(self):
        code, err = self.run_main()
        self.assertEqual(code, 0, err)
        panel = self.out / "real_ont"
        manifest = (panel / "panel_manifest.tsv").read_bytes()
        self.assertNotIn(b"\r", manifest)
        self.assertEqual(
            manifest.decode(),
            "sample\tcoverage\treplicate\treads\n"
            "A119\t0\t1\treads/A119.ont.fq.gz\n"
            "NB\t0\t1\treads/NB.ont.fq.gz\n",
        )
        link = panel / "reads" / "NB.ont.fq.gz"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), str(self.ont_b / "NB.ont.fq.gz"))
        rows = read_panel_manifest(panel, read_type="ont-hq")
        self.assertEqual([r["sample"] for r in rows], ["A119", "NB"])
        self.assertTrue(panel_path(panel, rows[0]["reads"]).is_file())

    def test_missing_ont_source_is_an_error(self):
        (self.ont_b / "NB.ont.fq.gz").unlink()
        code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("NB", err)
        self.assertFalse((self.out / "real_ont" / "panel_manifest.tsv").exists())

    def test_line_in_two_ont_dirs_is_ambiguous(self):
        (self.ont_a / "NB.ont.fq.gz").write_bytes(b"\x1f\x8b")
        code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("NB", err)


class TestRealIllumina(_Base):
    def test_manifest_rows_and_symlinks(self):
        code, err = self.run_main()
        self.assertEqual(code, 0, err)
        panel = self.out / "real_illumina"
        manifest = (panel / "panel_manifest.tsv").read_bytes()
        self.assertNotIn(b"\r", manifest)
        self.assertEqual(
            manifest.decode(),
            "sample\tcoverage\treplicate\tr1\tr2\n"
            "A119_0\t0\t1\treads/A119_0/R1.fastq.gz\treads/A119_0/R2.fastq.gz\n"
            "A119_1.2\t0\t2\treads/A119_1.2/R1.fastq.gz\treads/A119_1.2/R2.fastq.gz\n"
            "NB_1\t0\t1\treads/NB_1/R1.fastq.gz\treads/NB_1/R2.fastq.gz\n"
            "NB_2\t0\t2\treads/NB_2/R1.fastq.gz\treads/NB_2/R2.fastq.gz\n",
        )
        link = panel / "reads" / "A119_1.2" / "R2.fastq.gz"
        self.assertEqual(os.readlink(link), str(self.trim / "A119_1.2_trim_R2.fastq.gz"))
        rows = read_panel_manifest(panel, read_type="short")
        self.assertEqual(len(rows), 4)

    def test_strain_filebase_header_is_accepted(self):
        self.csv.write_text(CSV.replace("Line,File,Batch", "STRAIN,FILEBASE,BATCH"))
        code, err = self.run_main()
        self.assertEqual(code, 0, err)
        rows = read_panel_manifest(self.out / "real_illumina", read_type="short")
        self.assertEqual(len(rows), 4)

    def test_missing_mate_is_an_error(self):
        (self.trim / "NB_2_trim_R2.fastq.gz").unlink()
        code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("NB_2_trim_R2.fastq.gz", err)
        self.assertFalse((self.out / "real_illumina" / "panel_manifest.tsv").exists())

    def test_line_without_libraries_is_an_error(self):
        code, err = self.run_main("--lines", "A119,NB,EG4")
        self.assertNotEqual(code, 0)
        self.assertIn("EG4", err)


class TestRerunSafety(_Base):
    def test_rerun_is_idempotent(self):
        self.assertEqual(self.run_main()[0], 0)
        before = (self.out / "real_illumina" / "panel_manifest.tsv").read_bytes()
        code, err = self.run_main()
        self.assertEqual(code, 0, err)
        self.assertEqual(
            (self.out / "real_illumina" / "panel_manifest.tsv").read_bytes(), before
        )
        leftovers = [p for p in self.out.rglob("*") if ".tmp" in p.name]
        self.assertEqual(leftovers, [])

    def test_symlink_pointing_elsewhere_is_refused(self):
        link = self.out / "real_ont" / "reads" / "NB.ont.fq.gz"
        link.parent.mkdir(parents=True)
        other = self.tmp / "other.fq.gz"
        other.write_bytes(b"\x1f\x8b")
        link.symlink_to(other)
        code, err = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertIn("NB.ont.fq.gz", err)
        self.assertEqual(os.readlink(link), str(other))

    def test_regular_file_in_the_way_is_refused(self):
        target = self.out / "real_illumina" / "reads" / "NB_1" / "R1.fastq.gz"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"x")
        code, _ = self.run_main()
        self.assertNotEqual(code, 0)
        self.assertEqual(target.read_bytes(), b"x")


class TestDefaults(unittest.TestCase):
    def test_default_lines_and_sources(self):
        args = build.parse_args([])
        self.assertEqual(args.lines, ["HEG4", "A119", "A123", "EG4", "NB"])
        self.assertEqual(args.out_root, Path("panels"))
        self.assertEqual(
            [str(d) for d in args.ont_dir],
            [
                "/rhome/nmath020/bigdata/nanopore_data/all_fq_final/concat_fq",
                "/rhome/nmath020/bigdata/nanopore_data/UCD_03.16.2026_EG4_NB/concat_fq",
            ],
        )


if __name__ == "__main__":
    unittest.main()
