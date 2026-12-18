# tests/test_bench_legacy.py
import contextlib
import gzip
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source  # noqa: E402

from bench import cli  # noqa: E402
from bench import runs  # noqa: E402
from bench.bundle import save_bundle  # noqa: E402
from bench.datasets import register_dataset  # noqa: E402
from bench.io import BenchError, sha256_bytes  # noqa: E402
from bench.manifest import kept_file_errors  # noqa: E402
from bench.legacy import import_legacy  # noqa: E402
from lib.config import load_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


RUN = "2026-10-07-legacy-test"


class LegacyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)            # mapping paths are repo-relative
        self.src = self.repo / "src"
        self.cfg = make_source(self.src)
        self.keep = self.repo / "callers/toycaller/keep.txt"   # read from the repo root
        self.keep.parent.mkdir(parents=True)
        self.keep.write_text("# nothing native\n")
        self.results = self.repo / "results"
        self.mapping = self.repo / "map.toml"
        self.mapping.write_text(self.mapping_text(self.cfg.relative_to(self.repo)))
        runs.new_run(self.results, RUN, title="Legacy test", created="t")
        self.fill_purpose()

    def fill_purpose(self, run_id=RUN):
        md = self.results / "runs" / run_id / "run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "Import old runs."))

    def run_toml(self):
        import tomllib
        return tomllib.loads((self.results / "runs" / RUN / "run.toml").read_text())

    @staticmethod
    def mapping_text(config_path) -> str:
        return f'''run = "{RUN}"

[[bundle]]
config = "{config_path}"
datasets = ["toy"]
callers = ["toycaller"]
version = "1.0"
tier = "full"
dirty = false
golden_report = "reports/golden/{{dataset}}"
notes = "imported"
'''

    def tearDown(self):
        self.tmp.cleanup()

    def run_import(self, dry_run=False):
        return import_legacy(self.mapping, results_root=self.results, source_root=self.src,
                             repo_root=self.repo, benchmark_git_rev="f" * 40,
                             created="t", dry_run=dry_run)

    def with_exceptions(self, table: str) -> None:
        self.mapping.write_text(self.mapping.read_text() + table)

    def edit_mapping(self, old: str, new: str) -> None:
        text = self.mapping.read_text()
        self.assertIn(old, text)
        self.mapping.write_text(text.replace(old, new))

    def assert_refused(self, pattern: str) -> None:
        with self.assertRaisesRegex(BenchError, pattern):
            self.run_import()
        self.assertFalse((self.results / "bundles").exists())

    def test_dry_run_writes_nothing(self):
        lines = self.run_import(dry_run=True)
        self.assertIn("would save toy/toycaller/1.0", lines)
        self.assertFalse((self.results / "bundles").exists())

    def test_import_then_rerun_skips(self):
        lines = self.run_import()
        self.assertIn("saved toy/toycaller/1.0", lines)
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertEqual(m["provenance"]["golden_report"], "reports/golden/toy")
        self.assertEqual(m["provenance"]["import"], "legacy")
        self.assertIs(m["dirty"], False)
        self.assertIn("skip (exists) toy/toycaller/1.0", self.run_import())

    def test_import_keeps_native_files_from_repo_keep_list(self):
        self.keep.write_text("calls.normalized.tsv\n")
        self.run_import()
        bundle = self.results / "bundles/toy/toycaller/1.0"
        self.assertTrue((bundle / "native/cov5x_rep1/calls.normalized.tsv.gz").is_file())
        m = json.loads((bundle / "manifest.json").read_text())
        self.assertEqual(sorted(m["provenance"]["native_sha256"]), ["cov5x_rep1", "cov5x_rep2"])

    def test_dirty_entry_gets_dirty_suffix(self):
        self.mapping.write_text(self.mapping.read_text().replace(
            'dirty = false', 'dirty = true'))
        self.assertIn("saved toy/toycaller/1.0-dirty", self.run_import())
        m = json.loads((self.results / "bundles/toy/toycaller/1.0-dirty/manifest.json")
                       .read_text())
        self.assertIs(m["dirty"], True)

    def test_missing_keys_refuse(self):
        self.mapping.write_text(f'run = "{RUN}"\n[[bundle]]\nconfig = "x"\n')
        with self.assertRaisesRegex(BenchError, "mapping entry missing version, tier"):
            self.run_import()

    def test_empty_mapping_refuses(self):
        self.mapping.write_text("")
        with self.assertRaisesRegex(BenchError, "no \\[\\[bundle\\]\\]"):
            self.run_import()

    def test_single_table_refuses(self):
        self.mapping.write_text('[bundle]\nconfig = "x"\nversion = "1"\ntier = "full"\n')
        with self.assertRaisesRegex(BenchError, "array of tables"):
            self.run_import()

    def test_missing_resources_nested_table(self):
        (self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.tsv").unlink()
        self.with_exceptions('\n[bundle.missing_resources.toy]\n'
                             'cov5x_rep1 = "recovered run; timings excluded"\n')
        self.assertIn("saved toy/toycaller/1.0", self.run_import())
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertEqual(m["tier"], "full")
        self.assertEqual(m["provenance"]["missing_resources"],
                         {"cov5x_rep1": "recovered run; timings excluded"})

    def test_missing_resources_without_exception_refuses(self):
        (self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "resource rows"):
            self.run_import()

    def test_missing_resources_unknown_dataset_refuses(self):
        self.with_exceptions('\n[bundle.missing_resources.toyy]\ncov5x_rep1 = "r"\n')
        with self.assertRaisesRegex(BenchError, "missing_resources.*toyy"):
            self.run_import()
        self.assertFalse((self.results / "bundles").exists())

    def test_missing_resources_bad_shapes_refuse(self):
        base = self.mapping.read_text()
        bad = {
            "not a table": '\nmissing_resources = "x"\n',
            "dataset not a table": '\n[bundle.missing_resources]\ntoy = "x"\n',
            "reason not a string": '\n[bundle.missing_resources.toy]\ncov5x_rep1 = 3\n',
            "empty reason": '\n[bundle.missing_resources.toy]\ncov5x_rep1 = ""\n',
        }
        for label, table in bad.items():
            with self.subTest(label):
                if table.startswith("\nmissing_resources"):
                    self.mapping.write_text(base.replace('notes = "imported"',
                                                         'notes = "imported"' + table))
                else:
                    self.mapping.write_text(base + table)
                with self.assertRaisesRegex(BenchError, "missing_resources"):
                    self.run_import()
                self.assertFalse((self.results / "bundles").exists())

    # strict mapping validation (pre-pass: nothing is written on refusal)
    def test_dirty_must_be_bool(self):
        self.edit_mapping("dirty = false", 'dirty = "no"')
        self.assert_refused("dirty must be true or false")

    def test_full_tier_must_state_dirty(self):
        self.edit_mapping("dirty = false\n", "")
        self.assert_refused("full-tier mapping entry must state dirty = true/false")

    def test_non_full_tier_defaults_to_clean(self):
        self.edit_mapping("dirty = false\n", "")
        self.edit_mapping('tier = "full"', 'tier = "dev"')
        self.assertIn("saved toy/toycaller/1.0", self.run_import())
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertIs(m["dirty"], False)
        self.assertEqual(m["tier"], "dev")

    def test_version_and_tier_must_be_strings(self):
        base = self.mapping.read_text()
        for old, new, pattern in (('version = "1.0"', "version = 1.0", "version must be a string"),
                                  ('tier = "full"', "tier = 1", "tier must be a string")):
            with self.subTest(new):
                self.mapping.write_text(base.replace(old, new))
                self.assert_refused(pattern)

    def test_bad_golden_report_template_refuses(self):
        base = self.mapping.read_text()
        for bad in ("reports/{dset}", "reports/{", "reports/{0}"):
            with self.subTest(bad):
                self.mapping.write_text(base.replace("reports/golden/{dataset}", bad))
                self.assert_refused("golden_report")

    def test_golden_report_must_be_string(self):
        self.edit_mapping('golden_report = "reports/golden/{dataset}"', "golden_report = 3")
        self.assert_refused("golden_report must be a string")

    def test_cli_dry_run(self):
        # cli resolves config paths against REPO_ROOT ("."); an absolute path survives that.
        self.mapping.write_text(self.mapping_text(self.cfg.resolve()))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "REPO_ROOT", self.repo):
            rc = cli.main(["--results-root", str(self.results), "import-legacy",
                           "--mapping", str(self.mapping), "--source-root", str(self.src),
                           "--dry-run"])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("would save toy/toycaller/1.0", out.getvalue())
        self.assertFalse((self.results / "bundles").exists())

    def test_run_date_key(self):
        for value in ('"2026-10-07"', "2026-10-07"):  # string or TOML date
            with self.subTest(value=value):
                self.edit_mapping('notes = "imported"', f'notes = "imported"\nrun_date = {value}')
                self.run_import()
                m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json")
                               .read_text())
                self.assertEqual(m["run_date"], "2026-10-07")
                import shutil
                shutil.rmtree(self.results / "bundles")
                self.mapping.write_text(self.mapping_text(self.cfg.relative_to(self.repo)))

    def test_bad_run_date_refuses(self):
        for value in ('"2026-10-7"', "3", "2026-10-07T01:00:00"):
            with self.subTest(value=value):
                self.mapping.write_text(self.mapping_text(self.cfg.relative_to(self.repo))
                                        .replace('notes = "imported"',
                                                 f'notes = "imported"\nrun_date = {value}'))
                self.assert_refused("run_date")

    def test_benchmark_dirty_passed_through(self):
        import_legacy(self.mapping, results_root=self.results, source_root=self.src,
                      repo_root=self.repo, benchmark_git_rev="f" * 40, created="t",
                      dry_run=False, benchmark_dirty=False)
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertIs(m["provenance"]["benchmark_dirty"], False)

    def test_dry_run_checks_parameters_against_real_bundles(self):
        self.run_import()
        self.cfg.write_text(self.cfg.read_text().replace(
            'adapter = "callers/toycaller"', 'adapter = "callers/toycaller"\nsize = 1'))
        self.edit_mapping('version = "1.0"', 'version = "2.0"')
        with self.assertRaisesRegex(BenchError, "different parameters"):
            self.run_import(dry_run=True)

    # Task 6: run records
    def test_import_links_new_bundles_to_the_run(self):
        self.run_import()
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertEqual(m["run_id"], RUN)
        self.assertEqual(self.run_toml()["bundles"], ["toy/toycaller/1.0"])
        self.assertEqual(self.run_toml()["configs"], [str(self.cfg.relative_to(self.repo))])
        before = self.run_toml()
        self.assertIn("skip (exists) toy/toycaller/1.0", self.run_import())
        self.assertEqual(self.run_toml(), before)

    def test_dry_run_does_not_link(self):
        self.assertIn("would save toy/toycaller/1.0", self.run_import(dry_run=True))
        self.assertEqual(self.run_toml()["bundles"], [])

    def test_mapping_requires_run(self):
        self.edit_mapping(f'run = "{RUN}"\n', "")
        self.assert_refused("run")

    def test_mapping_run_must_be_a_valid_id(self):
        self.edit_mapping(f'run = "{RUN}"', 'run = "legacy"')
        self.assert_refused("run id")

    def test_run_record_must_exist(self):
        self.edit_mapping(f'run = "{RUN}"', 'run = "2026-10-08-absent"')
        self.assert_refused("no run record 2026-10-08-absent")
        with self.assertRaisesRegex(BenchError, "no run record"):
            self.run_import(dry_run=True)

    def test_run_purpose_must_be_filled(self):
        other = "2026-10-08-unfilled"
        runs.new_run(self.results, other, title="t", created="t")
        self.edit_mapping(f'run = "{RUN}"', f'run = "{other}"')
        self.assert_refused("Why this run")
        with self.assertRaisesRegex(BenchError, "Why this run"):
            self.run_import(dry_run=True)

    def test_existing_unlisted_bundle_hints_run_link(self):
        self.run_import()
        data = self.run_toml()
        data["bundles"] = []
        runs.write_run_toml(self.results, RUN, data)
        lines = self.run_import()
        self.assertIn("skip (exists) toy/toycaller/1.0", lines)
        self.assertIn(f"  not listed in run {RUN}: bench run link {RUN} toy/toycaller/1.0",
                      lines)

    def test_parameter_clash_between_entries_refused_before_writing(self):
        other = self.src / "other.toml"
        other.write_text(self.cfg.read_text().replace(
            'adapter = "callers/toycaller"', 'adapter = "callers/toycaller"\nsize = 1'))
        second = self.mapping_text(other.relative_to(self.repo)).split("\n", 1)[1]
        self.mapping.write_text(self.mapping.read_text()
                                + second.replace('version = "1.0"', 'version = "2.0"'))
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaisesRegex(BenchError, "toycaller.*different parameters"):
                    self.run_import(dry_run=dry_run)
                self.assertFalse((self.results / "bundles").exists())



R2_HEADER = "strain\tTE\tTSD\tchromosome.pos\tstrand\tavg_flankers\tspanners\tstatus\n"
R2_TXT = "ALL.all_nonref_insert.characTErized.txt"
R2_CALLERS = """
[callers.relocate2]
version  = "2.0.1"
adapter  = "callers/relocate2"
aligner  = "blat"
size     = 250
mismatch = 2
"""


def normalize_py_output(txt: Path, sample: str, workdir: Path) -> bytes:
    """What callers/relocate2/normalize.py writes for this characTErized TXT."""
    spec = importlib.util.spec_from_file_location(
        "r2_normalize", ROOT / "callers" / "relocate2" / "normalize.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    outdir = workdir / f"normalize-{sample}"
    dest = outdir / "raw" / "repeat" / "results" / R2_TXT
    dest.parent.mkdir(parents=True)
    shutil.copy(txt, dest)
    with contextlib.redirect_stderr(io.StringIO()):
        assert module.main(["--outdir", str(outdir), "--sample", sample]) == 0
    return (outdir / "calls.normalized.tsv").read_bytes()


class CallsTemplateTest(unittest.TestCase):
    """Mapping entries with calls_template: RelocaTE2 characTErized TXT read in place."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name).resolve()
        self.src = self.repo / "src"
        make_source(self.src)
        self.cfg = add_truthless_dataset(self.src, calls=False, resources=False)
        (self.repo / "callers.toml").write_text(R2_CALLERS)
        self.ext = self.repo / "find_TE"        # stands in for the external, read-only tree
        self.txt = {}
        for i, lib in enumerate(("LINE_A", "LINE_B")):
            path = self.ext / lib / "repeat" / "results" / R2_TXT
            path.parent.mkdir(parents=True)
            path.write_text(
                R2_HEADER
                + f"{lib}\tmPing\tTAA\tChr1:{1000 + i}..{1002 + i}\t+\t3\t0\thomozygous\n"
                + f"{lib}\tmPing\tTTA\tChr2:500..502\t-\t1.5\t2\theterozygous\n"
                + "# comment\nshort\trow\n")
            self.txt[lib] = path
        self.results = self.repo / "results"
        self.mapping = self.repo / "map.toml"
        self.mapping.write_text(self.mapping_text())
        runs.new_run(self.results, RUN, title="Legacy R2", created="t")
        md = self.results / "runs" / RUN / "run.md"
        md.write_text(md.read_text().replace(runs.PURPOSE_TODO, "Import old R2 calls."))

    def tearDown(self):
        self.tmp.cleanup()

    def template(self) -> str:
        return f"{self.ext}/{{sample}}/repeat/results/{R2_TXT}"

    def mapping_text(self, extra: str = "", tier: str = "legacy") -> str:
        return (f'run = "{RUN}"\n\n'
                "[[bundle]]\n"
                'config             = "src/benchmark.toml"\n'
                'caller_config_file = "callers.toml"\n'
                'dataset            = "toyreal"\n'
                'caller             = "relocate2"\n'
                'version            = "2.0.1"\n'
                f'tier               = "{tier}"\n'
                "run_date           = 2025-11-01\n"
                f'calls_template     = "{self.template()}"\n'
                'source_note        = "find_TE relocate2 runs"\n'
                'notes              = "old R2 runs"\n'
                + extra)

    def run_import(self, dry_run=False):
        return import_legacy(self.mapping, results_root=self.results, source_root=self.src,
                             repo_root=self.repo, benchmark_git_rev="f" * 40,
                             created="t", dry_run=dry_run)

    def bundle(self):
        return self.results / "bundles/toyreal/relocate2/2.0.1"

    def manifest(self):
        return json.loads((self.bundle() / "manifest.json").read_text())

    def assert_refused(self, pattern: str) -> None:
        for dry_run in (True, False):
            with self.subTest(dry_run=dry_run):
                with self.assertRaisesRegex(BenchError, pattern):
                    self.run_import(dry_run=dry_run)
                self.assertFalse((self.results / "bundles").exists())

    def test_happy_path_calls_equal_normalize_py_output(self):
        lines = self.run_import()
        self.assertIn("saved toyreal/relocate2/2.0.1", lines)
        m = self.manifest()
        self.assertIs(m["truthless"], True)
        self.assertEqual(m["tier"], "legacy")
        self.assertIs(m["dirty"], False)
        self.assertEqual(m["run_date"], "2025-11-01")
        self.assertEqual(m["samples"], ["LINE_A", "LINE_B"])
        for lib, txt in self.txt.items():
            want = normalize_py_output(txt, lib, self.repo / "scratch")
            got = gzip.decompress((self.bundle() / f"calls/{lib}.tsv.gz").read_bytes())
            self.assertEqual(got, want)
            self.assertEqual(m["calls_sha256"][lib], sha256_bytes(want))
            self.assertIn(b"\trelocate2\t" + lib.encode(), got)
            self.assertEqual(len(got.splitlines()), 3)     # header + 2 calls
        self.assertFalse((self.bundle() / "resources.tsv").exists())
        self.assertFalse((self.bundle() / "scores").exists())
        run_toml = tomllib.loads((self.results / "runs" / RUN / "run.toml").read_text())
        self.assertIn("toyreal/relocate2/2.0.1", run_toml["bundles"])

    def test_provenance_records_template_paths_and_checksums(self):
        self.run_import()
        prov = self.manifest()["provenance"]
        self.assertEqual(prov["calls_template"], self.template())
        self.assertEqual(prov["calls_files"], {
            lib: {"path": str(txt), "sha256": sha256_bytes(txt.read_bytes())}
            for lib, txt in self.txt.items()})
        self.assertEqual(prov["source_note"], "find_TE relocate2 runs")
        self.assertNotIn("source", prov)
        self.assertEqual(prov["import"], "legacy")
        self.assertEqual(prov["source_config"], "src/benchmark.toml")
        self.assertEqual(prov["caller_config_file"], "callers.toml")
        self.assertEqual(prov["caller_config"]["aligner"], "blat")
        self.assertNotIn("work_dir", prov)
        self.assertIsNone(prov["recorded_caller_version"])

    def test_native_characterized_txt_kept(self):
        self.run_import()
        m = self.manifest()
        for lib, txt in self.txt.items():
            stored = self.bundle() / "native" / lib / f"{R2_TXT}.gz"
            self.assertEqual(gzip.decompress(stored.read_bytes()), txt.read_bytes())
            self.assertEqual(m["provenance"]["native_sha256"][lib],
                             {R2_TXT: sha256_bytes(txt.read_bytes())})
        self.assertNotIn("native_keep", m["provenance"])     # calls_template says it all
        self.assertEqual(kept_file_errors(self.bundle(), m), [])
        self.assertEqual(runs.check_runs(self.results), [])

    def test_missing_file_refused_listing_samples(self):
        self.txt["LINE_B"].unlink()
        self.assert_refused("no calls_template file for 1 sample.*LINE_B")

    def test_full_tier_refused(self):
        self.mapping.write_text(self.mapping_text("dirty = false\n", tier="full"))
        self.assert_refused("calls_template.*tier must be legacy or dev")

    def test_full_tier_refused_by_save_bundle_too(self):
        from bench.bundle import TemplateCalls
        cfg = load_config(self.src / "benchmark.toml")
        r2 = load_config(self.repo / "callers.toml")["callers"]["relocate2"]
        cfg["callers"]["relocate2"] = r2
        register_dataset(cfg, "toyreal", self.results, self.src)
        with self.assertRaisesRegex(BenchError, "tier must be legacy or dev"):
            save_bundle(cfg=cfg, dataset="toyreal", caller="relocate2",
                        results_root=self.results, source_root=self.src, version="2.0.1",
                        tier="full", dirty=False, benchmark_git_rev="f" * 40, created="t",
                        calls_source=TemplateCalls(self.template()))
        self.assertFalse((self.results / "bundles").exists())

    def test_dry_run_writes_nothing(self):
        before = (self.results / "runs" / RUN / "run.toml").read_bytes()
        lines = self.run_import(dry_run=True)
        self.assertIn("would save toyreal/relocate2/2.0.1", lines)
        self.assertFalse((self.results / "bundles").exists())
        self.assertFalse((self.results / "datasets").exists())
        self.assertEqual((self.results / "runs" / RUN / "run.toml").read_bytes(), before)

    def test_rerun_skips_existing_bundle(self):
        self.run_import()
        self.assertIn("skip (exists) toyreal/relocate2/2.0.1", self.run_import())

    def test_template_must_name_only_sample(self):
        for template in ("/x/{library}/a.txt", "/x/a.txt", "/x/{sample}/{0}.txt"):
            with self.subTest(template=template):
                self.mapping.write_text(self.mapping_text().replace(self.template(), template))
                self.assert_refused("calls_template")

    def test_entry_must_expand_to_one_dataset_and_caller(self):
        for old, new in (('dataset            = "toyreal"', 'datasets = ["toyreal", "toy"]'),
                         ('caller             = "relocate2"',
                          'callers = ["relocate2", "relocate2b"]')):
            with self.subTest(new=new):
                self.mapping.write_text(self.mapping_text().replace(old, new))
                self.assert_refused("calls_template entry must name exactly one dataset "
                                    "and one caller")

    def test_sample_names_checked_before_formatting_the_template(self):
        from bench.bundle import TemplateCalls
        (self.ext / "x").mkdir()
        evil = self.ext / "x" / "repeat" / "results" / R2_TXT     # what "../x" would reach
        evil.parent.mkdir(parents=True)
        evil.write_text(R2_HEADER)
        source = TemplateCalls(f"{self.ext}/sub/{{sample}}/repeat/results/{R2_TXT}")
        with self.assertRaisesRegex(BenchError, "invalid sample name: '../x'"):
            source.check(["../x"])

    def test_template_fields_strictly_sample(self):
        for template in ("/x/{sample!r}/a.txt", "/x/{sample:>9}/a.txt", "/x/{{sample}}/a.txt",
                         "/x/{sample.real}/a.txt", "/x/{sample[0]}/a.txt", "/x/{}/a.txt",
                         "/x/{sample}/{{/a.txt", "/x/{sample}/}}/a.txt", "/x/{sample}/{"):
            with self.subTest(template=template):
                self.mapping.write_text(self.mapping_text().replace(self.template(), template))
                self.assert_refused("bad calls_template")

    def test_caller_column_is_relocate2_as_normalize_py_writes(self):
        (self.repo / "callers.toml").write_text(R2_CALLERS.replace(
            "[callers.relocate2]", "[callers.relocate2-findte]"))
        self.mapping.write_text(self.mapping_text().replace(
            'caller             = "relocate2"', 'caller             = "relocate2-findte"'))
        self.run_import()
        bundle = self.results / "bundles/toyreal/relocate2-findte/2.0.1"
        for lib, txt in self.txt.items():
            got = gzip.decompress((bundle / f"calls/{lib}.tsv.gz").read_bytes())
            self.assertEqual(got, normalize_py_output(txt, lib, self.repo / "scratch"))

    def test_oversized_template_file_message_names_calls_template(self):
        from bench import bundle as bundle_mod
        with mock.patch.object(bundle_mod, "NATIVE_MAX_BYTES", 10):
            self.assert_refused("over the per-file cap.*calls_template")

    def test_native_file_named_by_template_basename_not_symlink_target(self):
        lib = "LINE_A"
        target = self.ext / "elsewhere.txt"
        target.write_bytes(self.txt[lib].read_bytes())
        self.txt[lib].unlink()
        self.txt[lib].symlink_to(target)
        self.run_import()
        m = self.manifest()
        self.assertTrue((self.bundle() / "native" / lib / f"{R2_TXT}.gz").is_file())
        self.assertEqual(list(m["provenance"]["native_sha256"][lib]), [R2_TXT])
        self.assertEqual(m["provenance"]["calls_files"][lib]["path"], str(target))
        self.assertEqual(kept_file_errors(self.bundle(), m), [])

    def test_template_must_be_absolute(self):
        self.mapping.write_text(self.mapping_text().replace(
            self.template(), "find_TE/{sample}/repeat/results/" + R2_TXT))
        self.assert_refused("calls_template must be an absolute path")

    def test_caller_must_use_relocate2_adapter(self):
        (self.repo / "callers.toml").write_text(R2_CALLERS.replace(
            '"callers/relocate2"', '"callers/relocate3"'))
        self.assert_refused("RelocaTE2 characTErized TXT.*relocate3")

    def test_caller_config_file_must_not_redefine_a_config_caller(self):
        cfg = self.src / "benchmark.toml"
        cfg.write_text(cfg.read_text() + R2_CALLERS)
        self.assert_refused("relocate2 is defined in both")

    def test_caller_config_file_needs_calls_template(self):
        self.mapping.write_text(self.mapping_text().replace(
            f'calls_template     = "{self.template()}"\n', ""))
        self.assert_refused("caller_config_file is only allowed with calls_template")

    def test_caller_config_file_must_define_the_caller(self):
        (self.repo / "callers.toml").write_text(R2_CALLERS.replace("relocate2]", "other]"))
        self.assert_refused("callers.toml has no \\[callers.relocate2\\]")

    def test_missing_resources_refused_with_calls_template(self):
        self.mapping.write_text(self.mapping_text(
            '\n[bundle.missing_resources.toyreal]\nLINE_A = "no timing"\n'))
        self.assert_refused("missing_resources.*calls_template")

    def test_source_must_be_a_string(self):
        self.mapping.write_text(self.mapping_text().replace(
            'source_note        = "find_TE relocate2 runs"', "source_note = 3"))
        self.assert_refused("source_note must be a string")

    def test_parameters_checked_against_existing_relocate2_bundles(self):
        (self.repo / "callers.toml").write_text(R2_CALLERS.replace("size     = 250",
                                                                   "size     = 300"))
        self.run_import()
        self.mapping.write_text(self.mapping_text().replace('"2.0.1"', '"2.0.2"'))
        (self.repo / "callers.toml").write_text(R2_CALLERS)
        with self.assertRaisesRegex(BenchError, "relocate2.*different parameters"):
            self.run_import(dry_run=True)


class RepoMappingTest(unittest.TestCase):
    """config/legacy_import_relocate2_real_illumina.toml validates against the repo configs
    (no data is read or written)."""

    def test_real_illumina_relocate2_mapping(self):
        from bench import legacy
        from bench.manifest import caller_params
        from bench.runs import check_run_id
        path = ROOT / "config" / "legacy_import_relocate2_real_illumina.toml"
        mapping = tomllib.loads(path.read_text())
        check_run_id(mapping["run"])
        # user decision 2026-12-18: run date = the earliest file date (2026-02-07)
        self.assertEqual(mapping["run"], "2026-02-07-find-te-relocate2-real-illumina")
        [entry] = mapping["bundle"]
        self.assertEqual(legacy._run_date(entry), "2026-02-07")
        for text in ("2025-11-01/02", "2026-02-07/10", "2026-10-19", "30094904",
                     "A123_2, EG4_2, EG4_4, NB_1, NB_3", "rerun script not found",
                     "relocate2 2.0.1 is assumed", "(--bam)", ">mPing#DNA/Harbinger",
                     "did not produce these files"):
            self.assertIn(text, entry["notes"])
        legacy._check_entry(entry)
        cfg = legacy._entry_config(entry, ROOT)
        self.assertEqual(legacy._expand(entry), [("real_illumina", "relocate2")])
        self.assertIs(cfg["datasets"]["real_illumina"]["truth"], False)
        self.assertEqual(caller_params(cfg["callers"]["relocate2"], "relocate2"),
                         {"aligner": "blat", "size": 250, "mismatch": 2})
        self.assertEqual((entry["tier"], entry["version"]), ("legacy", "2.0.1"))
        concordance = load_config(ROOT / "config" / "benchmark.longread.toml")["concordance"]
        self.assertEqual(entry["calls_template"],
                         concordance["relocate2_calls"].replace("{library}", "{sample}"))


    def test_draft_run_record_is_ready_for_the_mapping_run(self):
        path = ROOT / "config" / "legacy_import_relocate2_real_illumina.toml"
        run_id = tomllib.loads(path.read_text())["run"]
        draft = ROOT / "docs" / "run-records" / f"{run_id}.run.md"
        text = draft.read_text()
        self.assertIn(f"Run id: `{run_id}`", text)
        with tempfile.TemporaryDirectory() as tmp:
            runs.new_run(tmp, run_id, title="draft", created="t")
            with self.assertRaises(BenchError):
                runs.require_ready(tmp, run_id)
            (Path(tmp) / "runs" / run_id / "run.md").write_text(text)
            runs.require_ready(tmp, run_id)


if __name__ == "__main__":
    unittest.main()
