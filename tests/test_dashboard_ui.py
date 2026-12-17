import csv
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


HAS_STREAMLIT = importlib.util.find_spec("streamlit") is not None
FIXTURE_DIR = Path(__file__).parent / "fixtures" / "dashboard_reports"
LONGREAD_CONFIG = Path(__file__).parent / "fixtures" / "longread_reports" / "benchmark.longread.toml"
LONGREAD_PAGE = Path("dashboard/pages/06_long_vs_short.py")
# path -> (expected title, renders the shared sidebar data filters). The
# Information page is a static glossary and intentionally has no data filters.
ENTRYPOINTS = {
    Path("dashboard/app.py"): ("RelocaTE benchmark dashboard", True),
    # The cross-dataset page compares datasets side by side, so it uses the
    # whole suite and deliberately renders no per-dataset sidebar filters.
    Path("dashboard/pages/00_R3_vs_R2.py"): ("RelocaTE3 vs RelocaTE2", False),
    Path("dashboard/pages/01_information.py"): ("Information & metrics glossary", False),
    Path("dashboard/pages/02_accuracy.py"): ("Accuracy", True),
    Path("dashboard/pages/03_somatic.py"): ("Somatic insertion performance", True),
    Path("dashboard/pages/04_te_groups.py"): ("Performance by TE group", True),
    Path("dashboard/pages/04_resources.py"): ("Computational resources", True),
    Path("dashboard/pages/05_provenance.py"): ("Provenance and interpretation", True),
    # Reads the long-read profile's report root, not the sidebar dataset.
    LONGREAD_PAGE: ("Long vs short reads", False),
}


@unittest.skipUnless(HAS_STREAMLIT, "streamlit is not installed")
class TestDashboardUI(unittest.TestCase):
    def test_every_page_renders_fixture_reports_without_exception(self):
        from streamlit.testing.v1 import AppTest

        for path, (expected_title, has_filters) in ENTRYPOINTS.items():
            with self.subTest(page=str(path)):
                app = AppTest.from_file(path, default_timeout=20)
                with patch.dict(
                    os.environ,
                    {
                        "RELOCATE_REPORT_DIR": str(FIXTURE_DIR),
                        "RELOCATE_LONGREAD_CONFIG": str(LONGREAD_CONFIG),
                    },
                ):
                    app.run()
                self.assertEqual(list(app.exception), [])
                self.assertIn(expected_title, [title.value for title in app.title])
                if has_filters:
                    self.assertEqual(len(app.sidebar.multiselect), 6)
                    self.assertEqual(len(app.sidebar.button), 1)

    def test_long_vs_short_page_with_fixtures_has_no_missing_data_info(self):
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_file(LONGREAD_PAGE, default_timeout=30)
        with patch.dict(os.environ, {"RELOCATE_LONGREAD_CONFIG": str(LONGREAD_CONFIG)}):
            app.run()
            self.assertEqual(list(app.exception), [])
            infos = " ".join(message.value for message in app.info)
            self.assertNotIn("not found", infos)
            subheaders = [header.value for header in app.subheader]
            self.assertIn("Simulated riceTElib (same 500-insertion truth)", subheaders)
            self.assertIn("Real rice lines (no truth)", subheaders)
            # Switch the concordance window; the page must re-render cleanly.
            app.radio(key="lr_window").set_value(100).run()
            self.assertEqual(list(app.exception), [])

    def test_long_vs_short_page_pre_l8_toggle(self):
        # Both long-read callers in the fixtures: a sidebar checkbox (default
        # on) shows the pre-L8 rows; turning it off must re-render cleanly.
        from streamlit.testing.v1 import AppTest

        app = AppTest.from_file(LONGREAD_PAGE, default_timeout=30)
        with patch.dict(os.environ, {"RELOCATE_LONGREAD_CONFIG": str(LONGREAD_CONFIG)}):
            app.run()
            self.assertEqual(list(app.exception), [])
            box = app.sidebar.checkbox(key="lr_show_pre_l8")
            self.assertTrue(box.value)
            box.uncheck().run()
            self.assertEqual(list(app.exception), [])
            infos = " ".join(message.value for message in app.info)
            self.assertNotIn("not found", infos)

    def test_long_vs_short_page_with_one_long_caller(self):
        # Only the L8 caller has data: the page works and offers no toggle.
        from streamlit.testing.v1 import AppTest

        with tempfile.TemporaryDirectory() as tmp:
            fixture = LONGREAD_CONFIG.parent
            root = Path(tmp) / "reports"
            shutil.copytree(fixture / "reports", root)
            for path in root.glob("datasets/*/*.tsv"):
                with path.open() as handle:
                    rows = list(csv.reader(handle, delimiter="\t"))
                if not rows or rows[0][0] != "caller":
                    continue
                kept = [rows[0]] + [r for r in rows[1:] if r[0] != "relocate3-longread"]
                with path.open("w", newline="") as handle:
                    csv.writer(handle, delimiter="\t", lineterminator="\n").writerows(kept)
            text = LONGREAD_CONFIG.read_text().replace(
                '"tests/fixtures/longread_reports/reports"', f'"{root}"'
            ).replace(
                '"tests/fixtures/longread_reports/checkpoint_ricetelib"',
                f'"{(fixture / "checkpoint_ricetelib").resolve()}"',
            )
            config = Path(tmp) / "benchmark.longread.toml"
            config.write_text(text)
            app = AppTest.from_file(LONGREAD_PAGE, default_timeout=30)
            with patch.dict(os.environ, {"RELOCATE_LONGREAD_CONFIG": str(config)}):
                app.run()
            self.assertEqual(list(app.exception), [])
            self.assertEqual(len(app.sidebar.checkbox), 0)
            infos = " ".join(message.value for message in app.info)
            self.assertNotIn("not found", infos)

    def test_long_vs_short_page_baseline_without_caller_rows_shows_info(self):
        from streamlit.testing.v1 import AppTest

        text = LONGREAD_CONFIG.read_text().replace(
            '"relocate3-blat-bwaaln"', '"relocate3-not-run"'
        )
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "benchmark.longread.toml"
            config.write_text(text)
            app = AppTest.from_file(LONGREAD_PAGE, default_timeout=30)
            with patch.dict(os.environ, {"RELOCATE_LONGREAD_CONFIG": str(config)}):
                app.run()
        self.assertEqual(list(app.exception), [])
        infos = " ".join(message.value for message in app.info)
        self.assertIn("no rows for caller `relocate3-not-run`", infos)

    def test_long_vs_short_page_without_long_read_data_shows_info(self):
        from streamlit.testing.v1 import AppTest

        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "benchmark.longread.toml"
            config.write_text(f'[run]\nreport_root = "{Path(tmp) / "absent"}"\n')
            for env_config in (config, Path(tmp) / "no_such_profile.toml"):
                with self.subTest(config=env_config.name):
                    app = AppTest.from_file(LONGREAD_PAGE, default_timeout=30)
                    with patch.dict(
                        os.environ, {"RELOCATE_LONGREAD_CONFIG": str(env_config)}
                    ):
                        app.run()
                    self.assertEqual(list(app.exception), [])
                    self.assertIn("Long vs short reads", [t.value for t in app.title])
                    self.assertTrue(app.info, "expected an info message for missing data")

    def test_switching_dataset_does_not_leak_stale_sample_filter(self):
        # Regression: two datasets with disjoint sample names. The sidebar
        # filter widgets are keyed, so switching the dataset selector used to
        # carry the first dataset's sample selection into the second. None of
        # those samples exist in the second dataset, so the Sample filter
        # collapsed to empty and `isin([])` zeroed every row, rendering
        # "No accuracy rows match the active filters." for a fully populated
        # dataset.
        from streamlit.testing.v1 import AppTest

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reports"
            (root / "datasets").mkdir(parents=True)
            shutil.copytree(FIXTURE_DIR, root / "datasets" / "alpha")
            shutil.copytree(FIXTURE_DIR, root / "datasets" / "beta")
            # Make beta's samples disjoint from alpha's by prefixing them.
            for name in ("correctness.tsv", "precision.tsv", "resources.tsv"):
                path = root / "datasets" / "beta" / name
                with path.open(newline="") as handle:
                    reader = csv.DictReader(handle, delimiter="\t")
                    fields = reader.fieldnames
                    rows = list(reader)
                for row in rows:
                    row["sample"] = f"beta_{row['sample']}"
                with path.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=fields, delimiter="\t")
                    writer.writeheader()
                    writer.writerows(rows)
            (root / "datasets.tsv").write_text(
                "dataset\tlabel\treport_dir\n"
                "alpha\tAlpha panel\tdatasets/alpha\n"
                "beta\tBeta panel\tdatasets/beta\n"
            )

            app = AppTest.from_file("dashboard/pages/02_accuracy.py", default_timeout=30)
            with patch.dict(os.environ, {"RELOCATE_REPORT_DIR": str(root)}):
                app.run()
                app.sidebar.selectbox[0].set_value("Beta panel").run()

            self.assertEqual(list(app.exception), [])
            sample_widget = [m for m in app.sidebar.multiselect if m.label == "Sample"]
            self.assertTrue(sample_widget, "Sample filter widget missing")
            self.assertNotEqual(
                sample_widget[0].value,
                [],
                "Sample filter leaked to empty after switching datasets",
            )
            self.assertNotIn(
                "No accuracy rows match the active filters.",
                [message.value for message in app.info],
            )


if __name__ == "__main__":
    unittest.main()
