# tests/test_bench_prune.py
"""bench prune: delete verified sample run dir intermediates (all in temp dirs)."""
import contextlib
import gzip
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source  # noqa: E402

from bench import cli, prune, runs  # noqa: E402
from bench.bundle import save_bundle  # noqa: E402
from bench.datasets import register_dataset  # noqa: E402
from bench.io import BenchError, sha256_bytes  # noqa: E402
from lib.config import load_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUN = "2026-12-17-prune-test"
BID = "toy/toycaller/1.0"
SAMPLES = ("cov5x_rep1", "cov5x_rep2")
KEEP = "raw/results/*.characTErized.txt\n?driver.log\n"
KEPT_TOP = {"calls.normalized.tsv", ".run_complete", "caller_version.json", "provenance.txt",
            "PRUNED.json"}


def tree(path: Path) -> dict[str, str]:
    """relative path -> 'file:<size>' / 'link' / 'dir', without following symlinks."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(path).as_posix()
            if p.is_symlink():
                out[rel] = "link"
            elif p.is_dir():
                out[rel] = "dir"
            else:
                out[rel] = f"file:{p.stat().st_size}"
    return out


class PruneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        self.base = base
        self.lines = []
        self.src = base / "src"
        self.repo = base / "repo"
        self.results = base / "results"
        self.cfg = load_config(make_source(self.src, keep=None))
        self.write_keep(KEEP)
        self.protected = self.repo / "config/protected_runs.toml"
        self.write_protected([])
        for s in SAMPLES:
            self.write(s, "raw/results/ALL.mPing.characTErized.txt", f"table {s}\n")
            self.write(s, "driver.log", f"log {s}\n")
            self.write(s, "aln.bam", "B" * 1000)
            self.write(s, "raw/bwa/reads.sam", "S" * 500)
            self.write(s, ".run_complete", "")
            self.write(s, "caller_version.json", "{}\n")
            self.write(s, "provenance.txt", "prov\n")
        register_dataset(self.cfg, "toy", self.results, self.src)
        runs.new_run(self.results, RUN, title="Prune test", created="2026-12-17T00:00:00+00:00")
        md = self.results / "runs" / RUN / "run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "Exercise bench prune."))

    def tearDown(self):
        self.tmp.cleanup()

    # helpers
    def write_keep(self, text):
        path = self.repo / "callers/toycaller/keep.txt"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def write_protected(self, entries):
        self.protected.parent.mkdir(parents=True, exist_ok=True)
        self.protected.write_text("protected = [" + ", ".join(json.dumps(e) for e in entries)
                                  + "]\n")

    def sdir(self, sample):
        return self.src / "runs/toy/toycaller" / sample

    def write(self, sample, rel, text):
        path = self.sdir(sample) / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=self.src, version="1.0", tier="full", dirty=False,
                    benchmark_git_rev="f" * 40, created="2026-12-17T00:00:00+00:00",
                    repo_root=self.repo, run_id=RUN, warn=lambda m: None)
        args.update(kw)
        return save_bundle(**args)

    def prune(self, **kw):
        args = dict(source_root=self.src, protected_config=self.protected, yes=True,
                    no_slurm_check=True, out=self.lines.append)
        args.update(kw)
        return prune.prune_run(self.results, RUN, **args)

    def run_toml_bytes(self):
        return (self.results / "runs" / RUN / "run.toml").read_bytes()

    def run_toml(self):
        return tomllib.loads(self.run_toml_bytes().decode())

    def setup_lines(self):
        self.lines = []

    # happy path
    def test_happy_path_frees_and_keeps_the_right_files(self):
        self.save()
        self.setup_lines()
        self.prune()
        for s in SAMPLES:
            self.assertEqual(set(tree(self.sdir(s))), KEPT_TOP, s)
            pruned = json.loads((self.sdir(s) / "PRUNED.json").read_text())
            self.assertEqual(pruned["bundle"], BID)
            self.assertEqual(pruned["run"], RUN)
            # aln.bam 1000 + reads.sam 500 + table + driver.log
            expected = 1000 + 500 + len(f"table {s}\n") + len(f"log {s}\n")
            self.assertEqual(pruned["bytes_freed"], expected)
            self.assertEqual(pruned["files_removed"], 4)
            self.assertRegex(pruned["date"], r"^\d{4}-\d{2}-\d{2}T.*\+00:00$")
        record = self.run_toml()["prunes"]
        self.assertEqual(len(record), 1)
        self.assertEqual(record[0]["samples"], [f"{BID}/{s}" for s in SAMPLES])
        self.assertEqual(record[0]["files_removed"], 8)
        self.assertEqual(record[0]["bytes_freed"],
                         sum(json.loads((self.sdir(s) / "PRUNED.json").read_text())
                             ["bytes_freed"] for s in SAMPLES))
        self.assertRegex(record[0]["date"], r"^\d{4}-\d{2}-\d{2}T.*\+00:00$")
        self.assertFalse((self.results / "runs" / RUN / ".run.lock").exists())
        self.assertTrue(any(line.startswith("pruned") for line in self.lines))

    def test_truthless_bundle_sample_dirs_prune(self):
        cfg = load_config(add_truthless_dataset(self.src))
        for s in ("LINE_A", "LINE_B"):
            for rel, text in (("raw/results/ALL.mPing.characTErized.txt", f"table {s}\n"),
                              ("aln.bam", "B" * 1000), (".run_complete", "")):
                path = self.src / "runs/toyreal/toycaller" / s / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        register_dataset(cfg, "toyreal", self.results, self.src)
        self.save(cfg=cfg, dataset="toyreal")
        self.setup_lines()
        self.assertEqual(prune.exit_code(self.prune()), 0)
        for s in ("LINE_A", "LINE_B"):
            sdir = self.src / "runs/toyreal/toycaller" / s
            self.assertFalse((sdir / "aln.bam").exists())
            pruned = json.loads((sdir / "PRUNED.json").read_text())
            self.assertEqual(pruned["bundle"], "toyreal/toycaller/1.0")

    # --dataset filter
    def _two_datasets(self):
        cfg = load_config(add_truthless_dataset(self.src))
        for s in ("LINE_A", "LINE_B"):
            for rel, text in (("raw/results/ALL.mPing.characTErized.txt", f"table {s}\n"),
                              ("aln.bam", "B" * 1000), (".run_complete", "")):
                path = self.src / "runs/toyreal/toycaller" / s / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        register_dataset(cfg, "toyreal", self.results, self.src)
        self.save()
        self.save(cfg=cfg, dataset="toyreal")
        self.setup_lines()

    def test_dataset_filter_prunes_only_that_dataset(self):
        self._two_datasets()
        results = self.prune(datasets=["toy"])
        self.assertEqual(prune.exit_code(results), 0)
        self.assertEqual({r.bundle for r in results}, {BID})
        for s in SAMPLES:
            self.assertEqual(set(tree(self.sdir(s))), KEPT_TOP, s)
        for s in ("LINE_A", "LINE_B"):
            sdir = self.src / "runs/toyreal/toycaller" / s
            self.assertTrue((sdir / "aln.bam").exists(), s)
            self.assertFalse((sdir / "PRUNED.json").exists(), s)
        self.assertEqual(self.run_toml()["prunes"][0]["samples"],
                         [f"{BID}/{s}" for s in SAMPLES])
        self.assertIn("1 bundle(s) of other datasets not selected (--dataset toy): "
                      "toyreal/toycaller/1.0", self.lines)

    def test_dataset_filter_dry_run_lists_only_that_dataset(self):
        self._two_datasets()
        self.prune(yes=False, datasets=["toyreal"])
        text = "\n".join(self.lines)
        self.assertIn("LINE_A", text)
        for s in SAMPLES:
            self.assertNotIn(s, text.replace("toyreal", ""))
        self.assertTrue((self.sdir(SAMPLES[0]) / "aln.bam").exists())

    def test_dataset_filter_without_bundles_refuses(self):
        self._two_datasets()
        with self.assertRaisesRegex(BenchError, "run .* has no bundle of dataset 'nope'"):
            self.prune(yes=False, datasets=["toy", "nope"])
        self.assertTrue((self.sdir(SAMPLES[0]) / "aln.bam").exists())

    def test_no_dataset_filter_prunes_every_dataset(self):
        self._two_datasets()
        results = self.prune()
        self.assertEqual({r.bundle for r in results}, {BID, "toyreal/toycaller/1.0"})

    def test_bundle_unchanged_by_prune(self):
        self.save()
        before = tree(self.results / "bundles" / BID)
        self.setup_lines()
        self.prune()
        self.assertEqual(tree(self.results / "bundles" / BID), before)

    # dry run
    def test_dry_run_deletes_nothing_and_does_not_touch_run_toml(self):
        self.save()
        before = {s: tree(self.sdir(s)) for s in SAMPLES}
        toml_before = self.run_toml_bytes()
        self.setup_lines()
        self.prune(yes=False)
        self.assertEqual({s: tree(self.sdir(s)) for s in SAMPLES}, before)
        self.assertEqual(self.run_toml_bytes(), toml_before)
        self.assertFalse((self.results / "runs" / RUN / ".run.lock").exists())
        text = "\n".join(self.lines)
        for s in SAMPLES:
            self.assertIn(s, text)
        self.assertRegex(text, r"would free .*\d+(\.\d)? (B|KiB)")
        self.assertIn("total", text)
        self.assertIn("--yes", text)

    def test_format_bytes(self):
        self.assertEqual(prune.format_bytes(0), "0 B")
        self.assertEqual(prune.format_bytes(1023), "1023 B")
        self.assertEqual(prune.format_bytes(1536), "1.5 KiB")
        self.assertEqual(prune.format_bytes(35 * 2**30), "35.0 GiB")
        self.assertEqual(prune.format_bytes(3 * 2**40), "3.0 TiB")

    # verification
    def test_calls_checksum_mismatch_skipped(self):
        self.save()
        self.write("cov5x_rep2", "calls.normalized.tsv", "changed\n")
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep2")))
        self.assertNotIn("PRUNED.json", tree(self.sdir("cov5x_rep2")))
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))
        self.assertTrue(any("cov5x_rep2" in line and "calls.normalized.tsv" in line
                            and line.startswith("skip") for line in self.lines), self.lines)
        self.assertEqual(self.run_toml()["prunes"][0]["samples"], [f"{BID}/cov5x_rep1"])

    def test_sample_without_run_complete_skipped(self):
        self.save()
        os.unlink(self.sdir("cov5x_rep2") / ".run_complete")
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep2")))
        self.assertNotIn("PRUNED.json", tree(self.sdir("cov5x_rep2")))
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))
        self.assertTrue(any(line.startswith("skip") and "cov5x_rep2" in line
                            and ".run_complete" in line for line in self.lines), self.lines)
        self.assertEqual(self.run_toml()["prunes"][0]["samples"], [f"{BID}/cov5x_rep1"])

    def test_native_mismatch_in_run_dir_skipped(self):
        self.save()
        self.write("cov5x_rep2", "driver.log", "rewritten after save\n")
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep2")))
        self.assertTrue(any("cov5x_rep2" in line and "driver.log" in line
                            for line in self.lines if line.startswith("skip")), self.lines)

    def test_native_missing_from_run_dir_skipped(self):
        self.save()
        (self.sdir("cov5x_rep2") / "driver.log").unlink()
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep2")))

    def test_native_missing_or_different_in_bundle_skipped(self):
        self.save()
        native = self.results / "bundles" / BID / "native"
        (native / "cov5x_rep1/driver.log.gz").unlink()
        (native / "cov5x_rep2/driver.log.gz").write_bytes(gzip.compress(b"other\n"))
        self.setup_lines()
        self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)), s)
        self.assertEqual(self.run_toml()["prunes"], [])

    def test_bundle_calls_file_corrupt_skipped(self):
        self.save()
        (self.results / "bundles" / BID / "calls/cov5x_rep1.tsv.gz").write_bytes(
            gzip.compress(b"x\n"))
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep2")))

    def test_invalid_manifest_skips_bundle(self):
        self.save()
        path = self.results / "bundles" / BID / "manifest.json"
        m = json.loads(path.read_text())
        m["calls_sha256"]["cov5x_rep1"] = "nothex"
        path.write_text(json.dumps(m))
        self.setup_lines()
        self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))
        self.assertTrue(any("invalid" in line for line in self.lines), self.lines)

    def test_calls_only_bundle_needs_allow_calls_only(self):
        (self.repo / "callers/toycaller/keep.txt").unlink()  # bundle without native_sha256
        self.save(tier="dev")
        self.setup_lines()
        self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))
        self.assertTrue(any("--allow-calls-only" in line for line in self.lines), self.lines)
        self.setup_lines()
        self.prune(allow_calls_only=True)
        for s in SAMPLES:
            self.assertEqual(set(tree(self.sdir(s))), KEPT_TOP)

    def test_extra_unlisted_native_file_in_bundle_skips_bundle(self):
        self.save()
        (self.results / "bundles" / BID / "native/cov5x_rep1/extra.gz").write_bytes(
            gzip.compress(b"x"))
        self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))

    def test_required_keep_miss_needs_allow_incomplete_keep(self):
        self.write_keep("raw/results/*.characTErized.txt\ndriver.log\n")
        (self.sdir("cov5x_rep2") / "driver.log").unlink()
        self.save(tier="dev")
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep2")))
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))
        self.assertTrue(any("--allow-incomplete-keep" in line and "cov5x_rep2" in line
                            for line in self.lines), self.lines)
        self.prune(allow_incomplete_keep=True)
        self.assertEqual(set(tree(self.sdir("cov5x_rep2"))), KEPT_TOP)

    def test_optional_keep_miss_prunes(self):
        (self.sdir("cov5x_rep2") / "driver.log").unlink()   # ?driver.log in KEEP
        self.save()
        self.prune()
        self.assertEqual(set(tree(self.sdir("cov5x_rep2"))), KEPT_TOP)

    def test_relative_work_dir_skipped(self):
        self.save()
        path = self.results / "bundles" / BID / "manifest.json"
        m = json.loads(path.read_text())
        m["provenance"]["work_dir"] = "runs/toy/toycaller"
        path.write_text(json.dumps(m))
        self.setup_lines()
        self.prune(source_root=self.src)
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))
        self.assertTrue(any("absolute" in line for line in self.lines), self.lines)

    def test_calls_template_bundle_skipped_and_its_files_untouched(self):
        # Worst case: the template points into the very run dirs prune would clean.
        from bench.bundle import TemplateCalls
        template = f"{self.src}/runs/toy/toycaller/{{sample}}/raw/results/ALL.mPing.characTErized.txt"
        bid = self.save(version="legacy1", tier="legacy",
                        calls_source=TemplateCalls(template))
        before = {s: tree(self.sdir(s)) for s in SAMPLES}
        self.setup_lines()
        for yes in (False, True):
            with self.subTest(yes=yes):
                results = self.prune(yes=yes)
                self.assertEqual([(r.bundle, r.sample, r.status) for r in results],
                                 [(bid, "*", "skip")])
                self.assertIn("calls_template", results[0].reason)
                self.assertIn("nothing to prune", results[0].reason)
                self.assertEqual(prune.exit_code(results), 2)
                self.assertEqual({s: tree(self.sdir(s)) for s in SAMPLES}, before)
        self.assertNotIn("prunes", {k: v for k, v in self.run_toml().items() if v})

    def test_missing_sample_dir_skipped(self):
        self.save()
        import shutil
        shutil.rmtree(self.sdir("cov5x_rep1"))
        self.setup_lines()
        self.prune()
        self.assertTrue(any(line.startswith("skip") and "cov5x_rep1" in line
                            for line in self.lines), self.lines)
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep2")))

    # where it may delete
    def test_protected_root_refused(self):
        self.save()
        for entries in (["runs/toy"], ["runs/toy/toycaller/cov5x_rep1", "runs/toy/toycaller"]):
            with self.subTest(entries=entries):
                self.write_protected(entries)
                self.setup_lines()
                self.prune()
                for s in SAMPLES:
                    self.assertIn("aln.bam", tree(self.sdir(s)))
                self.assertTrue(all("protected" in line for line in self.lines
                                    if line.startswith("skip")))
                self.assertEqual(self.run_toml()["prunes"], [])

    def test_protected_root_inside_sample_dir_refused(self):
        self.save()
        self.write_protected(["runs/toy/toycaller/cov5x_rep1/raw"])
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    def test_missing_or_bad_protected_config_refused(self):
        self.save()
        self.protected.unlink()
        self.setup_lines()
        with self.assertRaisesRegex(BenchError, "protected_runs.toml"):
            self.prune()
        for bad in ('protected = "runs/x"\n', "protected = [1]\n", "other = []\n",
                    'protected = ["/abs/runs"]\n', 'protected = ["../up"]\n'):
            with self.subTest(bad=bad):
                self.protected.write_text(bad)
                with self.assertRaises(BenchError):
                    self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))

    def test_outside_source_root_refused(self):
        self.save()
        other = self.base / "other_root"
        other.mkdir()
        self.setup_lines()
        self.prune(source_root=other)
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))
        self.assertTrue(any(f"pass --source-root {self.src}" in line for line in self.lines),
                        self.lines)

    def test_broader_source_root_does_not_bypass_protection(self):
        self.save()
        self.write_protected(["runs/toy"])
        for root in (self.base, Path("/")):
            with self.subTest(root=root):
                self.lines = []
                self.prune(source_root=root)
                for s in SAMPLES:
                    self.assertIn("aln.bam", tree(self.sdir(s)))
                self.assertTrue(all("saved from source root" in line for line in self.lines
                                    if line.startswith("skip")), self.lines)
                self.assertEqual(self.run_toml()["prunes"], [])

    def test_source_root_given_through_a_symlink_matches(self):
        self.save()
        link = self.base / "srclink"
        link.symlink_to(self.src)
        self.prune(source_root=link)
        self.assertEqual(set(tree(self.sdir("cov5x_rep1"))), KEPT_TOP)

    def test_bundle_without_absolute_source_root_skipped(self):
        self.save()
        path = self.results / "bundles" / BID / "manifest.json"
        m = json.loads(path.read_text())
        m["provenance"]["source_root"] = None
        path.write_text(json.dumps(m))
        self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))

    def test_source_root_itself_is_not_a_sample_dir(self):
        self.save()
        self.setup_lines()
        self.prune(source_root=self.sdir("cov5x_rep1"))
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    def test_symlinked_path_component_refused(self):
        self.save()
        real = self.base / "elsewhere"
        self.sdir("cov5x_rep1").rename(real)
        self.sdir("cov5x_rep1").symlink_to(real)
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(real))
        self.assertTrue(any("symlink" in line and "cov5x_rep1" in line
                            for line in self.lines), self.lines)
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep2")))

    def test_symlinked_file_unlinked_target_untouched(self):
        target = self.base / "outside.bam"
        target.write_text("precious\n")
        self.save()
        (self.sdir("cov5x_rep1") / "link.bam").symlink_to(target)
        self.setup_lines()
        self.prune()
        self.assertFalse(os.path.lexists(self.sdir("cov5x_rep1") / "link.bam"))
        self.assertEqual(target.read_text(), "precious\n")

    def test_symlinked_dir_not_traversed(self):
        target = self.base / "outside_dir"
        (target / "sub").mkdir(parents=True)
        (target / "sub/data.bam").write_text("precious\n")
        self.save()
        (self.sdir("cov5x_rep1") / "raw/linkdir").symlink_to(target)
        self.setup_lines()
        self.prune()
        self.assertFalse(os.path.lexists(self.sdir("cov5x_rep1") / "raw/linkdir"))
        self.assertEqual((target / "sub/data.bam").read_text(), "precious\n")
        self.assertEqual(set(tree(self.sdir("cov5x_rep1"))), KEPT_TOP)

    def test_symlinked_calls_file_skipped(self):
        self.save()
        calls = self.sdir("cov5x_rep1") / "calls.normalized.tsv"
        real = self.base / "calls.tsv"
        real.write_bytes(calls.read_bytes())
        calls.unlink()
        calls.symlink_to(real)
        self.setup_lines()
        self.prune()
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    # SLURM
    def squeue(self, stdout="", returncode=0, stderr=""):
        return mock.patch.multiple(
            prune, _which=mock.Mock(return_value="/usr/bin/squeue"),
            _run=mock.Mock(return_value=subprocess.CompletedProcess(
                ["squeue"], returncode, stdout=stdout, stderr=stderr)))

    def add_jobs(self, *ids):
        for job in ids:
            runs.add_job(self.results, RUN, job)

    def test_running_jobs_refused(self):
        self.save()
        self.add_jobs("123", "456_7")
        self.setup_lines()
        with self.squeue(stdout="456_7\n"):
            with self.assertRaisesRegex(BenchError, "456_7"):
                self.prune(no_slurm_check=False)
            cmd = prune._run.call_args[0][0]
        self.assertEqual(cmd, ["squeue", "-h", "-j", "123,456_7", "-o", "%i"])
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))
        self.assertEqual(self.run_toml()["prunes"], [])

    def test_running_jobs_refused_in_dry_run_too(self):
        self.save()
        self.add_jobs("123")
        self.setup_lines()
        with self.squeue(stdout="123\n"):
            with self.assertRaisesRegex(BenchError, "123"):
                self.prune(no_slurm_check=False, yes=False)

    def test_finished_jobs_allow_prune(self):
        self.save()
        self.add_jobs("123")
        self.setup_lines()
        with self.squeue(stdout=""):
            self.prune(no_slurm_check=False)
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    def test_purged_job_ids_count_as_finished(self):
        self.save()
        self.add_jobs("123")
        self.setup_lines()
        with self.squeue(returncode=1,
                         stderr="slurm_load_jobs error: Invalid job id specified\n"):
            self.prune(no_slurm_check=False)
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    def test_other_squeue_failure_refused(self):
        self.save()
        self.add_jobs("123")
        self.setup_lines()
        with self.squeue(returncode=1, stderr="slurm_load_jobs error: Socket timed out\n"):
            with self.assertRaisesRegex(BenchError, "squeue"):
                self.prune(no_slurm_check=False)
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    def test_missing_squeue_needs_no_slurm_check(self):
        self.save()
        self.setup_lines()
        with mock.patch.object(prune, "_which", return_value=None):
            with self.assertRaisesRegex(BenchError, "--no-slurm-check"):
                self.prune(no_slurm_check=False)
            self.prune(no_slurm_check=True)
        self.assertNotIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    # C2: malformed slurm_jobs entries refuse
    def test_malformed_slurm_jobs_refused(self):
        self.save()
        for jobs in (['"33246718"'], ['{note = "x"}'], ['{id = "abc"}'], ['{id = 5}'],
                     ['{id = "1", note = 3}']):
            with self.subTest(jobs=jobs):
                path = self.results / "runs" / RUN / "run.toml"
                text = path.read_text()
                import re
                path.write_text(re.sub(r"slurm_jobs = \[[^\]]*\]",
                                       "slurm_jobs = [" + ", ".join(jobs) + "]", text))
                with mock.patch.object(prune, "_which", return_value=None):
                    with self.assertRaisesRegex(BenchError, "slurm_jobs"):
                        self.prune(no_slurm_check=True)
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))

    # I3: errors while measuring / squeue timeout
    def test_unreadable_dir_skipped_in_plan(self):
        self.save()
        locked = self.sdir("cov5x_rep1") / "raw/bwa"
        locked.chmod(0)
        try:
            self.prune(yes=False)
        finally:
            locked.chmod(0o755)
        self.assertTrue(any(line.startswith("skip") and "cov5x_rep1" in line
                            and "cannot read" in line for line in self.lines), self.lines)
        self.assertTrue(any(line.startswith("would prune") and "cov5x_rep2" in line
                            for line in self.lines), self.lines)

    def test_squeue_timeout_refused(self):
        self.save()
        self.add_jobs("123")
        with mock.patch.multiple(prune, _which=mock.Mock(return_value="/usr/bin/squeue"),
                                 _run=mock.Mock(side_effect=subprocess.TimeoutExpired(
                                     ["squeue"], 120))):
            with self.assertRaisesRegex(BenchError, "squeue.*timed out"):
                self.prune(no_slurm_check=False)
        self.assertIn("aln.bam", tree(self.sdir("cov5x_rep1")))

    # I1: the run lock is held from planning through the run.toml append
    def test_second_prune_refused_while_lock_held(self):
        self.save()
        with runs.run_lock(self.results, RUN):
            with mock.patch.object(runs, "LOCK_TIMEOUT", 0.2):
                with self.assertRaisesRegex(BenchError, "locked.*prune"):
                    self.prune()
        for s in SAMPLES:
            self.assertIn("aln.bam", tree(self.sdir(s)))

    def test_lock_held_during_deletion(self):
        self.save()
        seen = []
        real_walk = prune._walk

        def walk(path, *, delete):
            if delete:
                seen.append((self.results / "runs" / RUN / ".run.lock").exists())
            return real_walk(path, delete=delete)
        with mock.patch.object(prune, "_walk", side_effect=walk):
            self.prune()
        self.assertEqual(seen, [True, True])
        self.assertFalse((self.results / "runs" / RUN / ".run.lock").exists())

    def test_dry_run_takes_no_lock(self):
        self.save()
        with runs.run_lock(self.results, RUN):
            self.prune(yes=False)   # no wait, no refusal
        self.assertTrue(any(line.startswith("would prune") for line in self.lines))

    # I2: the same run dir listed by two bundles
    def test_duplicate_sample_dir_skipped_for_later_bundle(self):
        self.save()
        self.save(version="2.0")
        self.prune(yes=False)
        dup = [line for line in self.lines if "toy/toycaller/2.0" in line]
        self.assertEqual(len(dup), 2, self.lines)
        self.assertTrue(all(line.startswith("skip") and "already covered by toy/toycaller/1.0"
                            in line for line in dup), dup)
        self.prune()
        self.assertEqual(self.run_toml()["prunes"][0]["samples"],
                         [f"{BID}/{s}" for s in SAMPLES])

    # M1/M2: failures recorded; statuses
    def test_failed_sample_recorded_in_run_toml(self):
        self.save()
        real_walk = prune._walk

        def walk(path, *, delete):
            if delete and Path(path).name == "cov5x_rep2":
                raise PermissionError(13, "Permission denied", str(path))
            return real_walk(path, delete=delete)
        with mock.patch.object(prune, "_walk", side_effect=walk):
            results = self.prune()
        self.assertEqual({r.sample: r.status for r in results},
                         {"cov5x_rep1": "pruned", "cov5x_rep2": "failed"})
        entry = self.run_toml()["prunes"][0]
        self.assertEqual(entry["samples"], [f"{BID}/cov5x_rep1"])
        self.assertEqual(len(entry["failed"]), 1)
        self.assertEqual(entry["failed"][0]["sample"], f"{BID}/cov5x_rep2")
        self.assertIn("Permission denied", entry["failed"][0]["reason"])
        self.assertNotIn("PRUNED.json", tree(self.sdir("cov5x_rep2")))
        self.assertTrue(any(line.startswith("FAILED") for line in self.lines))

    def test_no_failed_key_without_failures(self):
        self.save()
        self.prune()
        self.assertNotIn("failed", self.run_toml()["prunes"][0])

    # M3: hard links
    def test_hard_linked_bytes_not_counted_as_freed(self):
        outside = self.base / "shared.bam"
        outside.write_text("H" * 300)
        self.save()
        os.link(outside, self.sdir("cov5x_rep1") / "hard.bam")
        self.prune()
        pruned = json.loads((self.sdir("cov5x_rep1") / "PRUNED.json").read_text())
        expected = 1000 + 500 + len("table cov5x_rep1\n") + len("log cov5x_rep1\n")
        self.assertEqual(pruned["bytes_freed"], expected)
        self.assertEqual(pruned["apparent_bytes"], expected + 300)
        self.assertEqual(pruned["files_removed"], 5)
        self.assertEqual(outside.read_text(), "H" * 300)
        self.assertTrue(any("cov5x_rep1" in line and "(apparent" in line
                            for line in self.lines), self.lines)
        self.assertFalse(any("cov5x_rep2" in line and "(apparent" in line
                             for line in self.lines), self.lines)

    # M4
    def test_replay_and_frozen_source_records_kept(self):
        self.save()
        self.write("cov5x_rep1", "replay_source.txt", "tree\n")
        self.write("cov5x_rep1", "frozen_source.tsv", "source\tx\n")
        self.prune()
        self.assertEqual(set(tree(self.sdir("cov5x_rep1"))),
                         KEPT_TOP | {"replay_source.txt", "frozen_source.tsv"})

    # idempotence
    def test_idempotent_rerun(self):
        self.save()
        self.setup_lines()
        self.prune()
        after = {s: tree(self.sdir(s)) for s in SAMPLES}
        pruned = (self.sdir("cov5x_rep1") / "PRUNED.json").read_bytes()
        toml_after = self.run_toml_bytes()
        self.setup_lines()
        self.prune()
        self.assertEqual({s: tree(self.sdir(s)) for s in SAMPLES}, after)
        self.assertEqual((self.sdir("cov5x_rep1") / "PRUNED.json").read_bytes(), pruned)
        self.assertEqual(self.run_toml_bytes(), toml_after)
        self.assertEqual(sum(line.startswith("already pruned") for line in self.lines), 2)

    def test_run_without_bundles_refused(self):
        self.setup_lines()
        with self.assertRaisesRegex(BenchError, "no bundles"):
            self.prune()

    def test_prune_record_survives_hand_check(self):
        self.save()
        self.setup_lines()
        self.prune()
        self.assertEqual(runs.check_runs(self.results), [])
        self.assertEqual(runs.load_run(self.results, RUN)["prunes"][0]["samples"][0],
                         f"{BID}/cov5x_rep1")

    def test_hash_of_kept_calls_unchanged(self):
        self.save()
        before = sha256_bytes((self.sdir("cov5x_rep1") / "calls.normalized.tsv").read_bytes())
        self.setup_lines()
        self.prune()
        self.assertEqual(sha256_bytes((self.sdir("cov5x_rep1") / "calls.normalized.tsv")
                                      .read_bytes()), before)


class PruneCliOnlyTest(unittest.TestCase):
    """bench prune CLI: logs parameters with a timestamp; dry run by default."""

    def setUp(self):
        self.helper = PruneTest("test_format_bytes")
        self.helper.setUp()
        self.helper.save()

    def tearDown(self):
        self.helper.tearDown()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                mock.patch.object(cli, "REPO_ROOT", self.helper.repo):
            code = cli.main(["--results-root", str(self.helper.results), "prune", "--run", RUN,
                             "--source-root", str(self.helper.src), "--no-slurm-check", *args])
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_then_yes(self):
        h = self.helper
        code, out, err = self.run_cli()
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^\[\d{4}-\d{2}-\d{2}T[^]]+\] prune run=" + RUN)
        self.assertIn("yes=False", out)
        self.assertIn("allow_calls_only=False", out)
        self.assertIn("no_slurm_check=True", out)
        self.assertIn("allow_incomplete_keep=False", out)
        self.assertIn("aln.bam", tree(h.sdir("cov5x_rep1")))
        code, out, err = self.run_cli("--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(set(tree(h.sdir("cov5x_rep1"))), KEPT_TOP)

    def test_dataset_option_is_logged_and_applied(self):
        code, out, err = self.run_cli("--dataset", "toy")
        self.assertEqual(code, 0, err)
        self.assertIn("datasets=['toy']", out)
        code, out, err = self.run_cli("--dataset", "nope")
        self.assertNotEqual(code, 0)

    def test_skipped_sample_gives_exit_code_2(self):
        h = self.helper
        h.write("cov5x_rep2", "calls.normalized.tsv", "changed\n")
        for args in ((), ("--yes",)):
            with self.subTest(args=args):
                code, out, err = self.run_cli(*args)
                self.assertEqual(code, 2, err)
                self.assertIn("skip", out)

    def test_all_done_or_already_pruned_gives_0(self):
        self.assertEqual(self.run_cli("--yes")[0], 0)
        code, out, err = self.run_cli("--yes")
        self.assertEqual(code, 0, err)
        self.assertIn("already pruned", out)

    def test_refusal_exits_1(self):
        self.helper.protected.unlink()
        code, out, err = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("ERROR:", err)


class RepoProtectedRunsTest(unittest.TestCase):
    """config/protected_runs.toml protects every run dir the dev replay tier reads."""

    def test_protects_checkpoint_and_every_replay_and_frozen_source(self):
        protected = prune.load_protected(ROOT / "config/protected_runs.toml")
        self.assertIn("runs/checkpoint-213a0df", protected)
        self.assertIn("runs/checkpoint-213a0df-r2-recovery", protected)
        sources = set()
        for path in (ROOT / "config/replay").glob("*.json"):
            sources.add(json.loads(path.read_text())["run_root"])
        for path in (ROOT / "config").glob("*.toml"):
            data = tomllib.loads(path.read_text())
            for block in data.get("callers", {}).values():
                if isinstance(block, dict) and "source_root" in block:
                    sources.add(block["source_root"])
        self.assertTrue(sources)
        for source in sources:
            self.assertTrue(any(source == p or source.startswith(p.rstrip("/") + "/")
                                for p in protected), source)


if __name__ == "__main__":
    unittest.main()
