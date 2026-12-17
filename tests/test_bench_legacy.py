# tests/test_bench_legacy.py
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source  # noqa: E402

from bench import cli  # noqa: E402
from bench.io import BenchError  # noqa: E402
from bench.legacy import import_legacy  # noqa: E402


class LegacyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)            # mapping paths are repo-relative
        self.src = self.repo / "src"
        self.cfg = make_source(self.src)
        self.results = self.repo / "results"
        self.mapping = self.repo / "map.toml"
        self.mapping.write_text(self.mapping_text(self.cfg.relative_to(self.repo)))

    @staticmethod
    def mapping_text(config_path) -> str:
        return f'''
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
        self.assertFalse(self.results.exists())

    def test_dry_run_writes_nothing(self):
        lines = self.run_import(dry_run=True)
        self.assertIn("would save toy/toycaller/1.0", lines)
        self.assertFalse(self.results.exists())

    def test_import_then_rerun_skips(self):
        lines = self.run_import()
        self.assertIn("saved toy/toycaller/1.0", lines)
        m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json").read_text())
        self.assertEqual(m["provenance"]["golden_report"], "reports/golden/toy")
        self.assertEqual(m["provenance"]["import"], "legacy")
        self.assertIs(m["dirty"], False)
        self.assertIn("skip (exists) toy/toycaller/1.0", self.run_import())

    def test_dirty_entry_gets_dirty_suffix(self):
        self.mapping.write_text(self.mapping.read_text().replace(
            'dirty = false', 'dirty = true'))
        self.assertIn("saved toy/toycaller/1.0-dirty", self.run_import())
        m = json.loads((self.results / "bundles/toy/toycaller/1.0-dirty/manifest.json")
                       .read_text())
        self.assertIs(m["dirty"], True)

    def test_missing_keys_refuse(self):
        self.mapping.write_text('[[bundle]]\nconfig = "x"\n')
        with self.assertRaisesRegex(BenchError, "missing"):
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
        self.assertFalse(self.results.exists())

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
                self.assertFalse(self.results.exists())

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
        with contextlib.redirect_stdout(out):
            rc = cli.main(["--results-root", str(self.results), "import-legacy",
                           "--mapping", str(self.mapping), "--source-root", str(self.src),
                           "--dry-run"])
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("would save toy/toycaller/1.0", out.getvalue())
        self.assertFalse(self.results.exists())

    def test_run_date_key(self):
        for value in ('"2026-10-07"', "2026-10-07"):  # string or TOML date
            with self.subTest(value=value):
                self.edit_mapping('notes = "imported"', f'notes = "imported"\nrun_date = {value}')
                self.run_import()
                m = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json")
                               .read_text())
                self.assertEqual(m["run_date"], "2026-10-07")
                import shutil
                shutil.rmtree(self.results)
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


if __name__ == "__main__":
    unittest.main()
