"""Long vs short reads tab: locations, optional loader, and pure transforms."""
import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from dashboard.config import (
    LONGREAD_CONFIG_ENV,
    commit_tag,
    longread_config_path,
    longread_locations,
)
from dashboard.data.loaders import LongReadBundle, load_longread_bundle
from dashboard.data.transforms import (
    REAL_TECH_ILLUMINA,
    REAL_TECH_ONT_L8,
    REAL_TECH_ONT_PRE,
    TECH_HIFI_L8,
    TECH_HIFI_PRE,
    TECH_ONT_L8,
    TECH_ONT_PRE,
    TECH_ORDER,
    TECH_SHORT,
    long_tech_label,
    lr_drop_callers,
    lr_long_callers,
    lr_class_recall,
    lr_concordance_bars,
    lr_control_counts,
    lr_jaccard_ranges,
    lr_lines_without_concordance,
    lr_real_resources,
    lr_sample_precision,
    lr_sample_recall,
    lr_sample_resources,
    lr_short_vs_r2,
    lr_sim_summary,
    lr_somatic_fraction_recall,
    short_tech_label,
    lr_status_agreement,
    lr_te_group_recall,
    lr_technology_frame,
    lr_union_table,
)
from dashboard.data.validation import ReportValidationError


FIXTURE = Path(__file__).parent / "fixtures" / "longread_reports"
PRE_L8 = "relocate3-longread"
L8 = "relocate3-longread-l8"
LONG_TECHS = {TECH_ONT_PRE, TECH_HIFI_PRE, TECH_ONT_L8, TECH_HIFI_L8}
CONFIG = FIXTURE / "benchmark.longread.toml"
HAS_PLOTLY = importlib.util.find_spec("plotly") is not None


def _write_config(path: Path, report_root: Path, baseline: Path | None) -> Path:
    text = f'[run]\nreport_root = "{report_root}"\n'
    if baseline is not None:
        text += (
            "[dashboard]\n"
            f'short_baseline = "{baseline}"\n'
            'short_baseline_caller = "relocate3-blat-bwaaln"\n'
        )
    path.write_text(text)
    return path


class TestLongReadLocations(unittest.TestCase):
    def test_config_path_default_and_env_override(self):
        self.assertEqual(
            longread_config_path(environ={}), Path("config/benchmark.longread.toml")
        )
        self.assertEqual(
            longread_config_path(environ={LONGREAD_CONFIG_ENV: "x/y.toml"}),
            Path("x/y.toml"),
        )

    def test_reads_report_root_and_baseline(self):
        loc = longread_locations(CONFIG)
        self.assertEqual(loc.report_root, Path("tests/fixtures/longread_reports/reports"))
        self.assertEqual(
            loc.short_baseline, Path("tests/fixtures/longread_reports/checkpoint_ricetelib")
        )
        self.assertEqual(loc.short_baseline_caller, "relocate3-blat-bwaaln")

    def test_commit_tag_from_path_names(self):
        self.assertEqual(commit_tag("reports/checkpoint-213a0df/datasets/ricetelib"), "213a0df")
        self.assertEqual(commit_tag("/x/RelocaTE3-bench-2dcbaac"), "2dcbaac")
        self.assertIsNone(commit_tag("reports/longread"))
        self.assertIsNone(commit_tag(None))

    def test_profile_caller_commits(self):
        loc = longread_locations(Path("config/benchmark.longread.toml"))
        self.assertEqual(
            loc.caller_commits,
            {
                "relocate3-longread": "fad14a5",
                "relocate3-longread-l8": "1fa4314",
                "relocate3-blat-bwaaln": "2dcbaac",
            },
        )
        self.assertEqual(longread_locations(CONFIG).caller_commits, {})

    def test_short_tech_label_from_baseline_path(self):
        self.assertEqual(short_tech_label(Path("r/checkpoint-213a0df/datasets/x")), TECH_SHORT)
        self.assertEqual(short_tech_label(Path("r/checkpoint-abc1234/x")), "Short-read R3 (abc1234)")
        self.assertEqual(short_tech_label(Path("tests/plain")), "Short-read R3 (baseline)")
        self.assertEqual(short_tech_label(None), "Short-read R3 (baseline)")

    def test_real_lines_from_long_dataset_panel(self):
        # Expected real lines = samples of [concordance].long_dataset's panel.
        with tempfile.TemporaryDirectory() as tmp:
            panel = Path(tmp) / "ont"
            panel.mkdir()
            (panel / "panel_manifest.tsv").write_text(
                "sample\tcoverage\treplicate\treads\n"
                "HEG4\t0\t1\tr/HEG4.fq.gz\nA123\t0\t1\tr/A123.fq.gz\n"
                "NB\t0\t1\tr/NB.fq.gz\n"
            )
            cfg = Path(tmp) / "c.toml"
            cfg.write_text(
                f'[run]\nreport_root = "{tmp}/r"\n'
                f'[datasets.ont_lines]\nread_type = "ont-hq"\npanel_root = "{panel}"\n'
                '[concordance]\nlong_dataset = "ont_lines"\n'
            )
            self.assertEqual(longread_locations(cfg).real_lines, ("HEG4", "A123", "NB"))

    def test_real_lines_empty_without_panel(self):
        self.assertEqual(longread_locations(CONFIG).real_lines, ())
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "c.toml"
            cfg.write_text(
                '[datasets.real_ont]\npanel_root = "does/not/exist"\n'
                '[concordance]\nlong_dataset = "real_ont"\n'
            )
            self.assertEqual(longread_locations(cfg).real_lines, ())

    def test_missing_config_is_none(self):
        self.assertIsNone(longread_locations(Path("does/not/exist.toml")))

    def test_profile_declares_dashboard_section(self):
        loc = longread_locations(Path("config/benchmark.longread.toml"))
        self.assertEqual(loc.report_root, Path("reports/longread"))
        self.assertEqual(
            loc.short_baseline, Path("reports/checkpoint-213a0df/datasets/ricetelib")
        )
        self.assertEqual(loc.short_baseline_caller, "relocate3-blat-bwaaln")


class TestLongReadLoader(unittest.TestCase):
    def test_loads_every_fixture_table(self):
        bundle = load_longread_bundle(longread_locations(CONFIG))
        self.assertIsInstance(bundle, LongReadBundle)
        for name in (
            "sim_correctness", "sim_precision", "sim_resources",
            "short_correctness", "short_precision", "short_resources",
            "ont_resources", "illumina_resources", "pairs", "control",
        ):
            with self.subTest(table=name):
                self.assertIsNotNone(getattr(bundle, name))
        # Raw caller keys are kept (the transforms filter on them).
        self.assertIn("relocate2", set(bundle.short_correctness["caller"]))
        self.assertTrue(pd.api.types.is_integer_dtype(bundle.pairs["shared"]))
        self.assertTrue(pd.api.types.is_float_dtype(bundle.pairs["jaccard"]))

    def test_missing_tables_are_none_not_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = _write_config(Path(tmp) / "c.toml", Path(tmp) / "absent", None)
            bundle = load_longread_bundle(longread_locations(cfg))
        self.assertIsNone(bundle.sim_correctness)
        self.assertIsNone(bundle.short_correctness)
        self.assertIsNone(bundle.pairs)
        self.assertIsNone(bundle.ont_resources)

    def test_header_only_table_counts_as_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reports"
            shutil.copytree(FIXTURE / "reports", root)
            pairs = root / "concordance" / "pairs.tsv"
            pairs.write_text(pairs.read_text().splitlines()[0] + "\n")
            (root / "concordance" / "control.tsv").write_text("")
            cfg = _write_config(Path(tmp) / "c.toml", root, None)
            bundle = load_longread_bundle(longread_locations(cfg))
        self.assertIsNone(bundle.pairs)
        self.assertIsNone(bundle.control)
        self.assertIsNotNone(bundle.sim_correctness)

    def test_present_table_missing_columns_raises(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "reports"
            shutil.copytree(FIXTURE / "reports", root)
            (root / "concordance" / "pairs.tsv").write_text("line\twindow\nHEG4\t10\n")
            cfg = _write_config(Path(tmp) / "c.toml", root, None)
            with self.assertRaisesRegex(ReportValidationError, "pairs.tsv.*shared"):
                load_longread_bundle(longread_locations(cfg))


class TestLongReadTransforms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = load_longread_bundle(longread_locations(CONFIG))
        cls.caller = "relocate3-blat-bwaaln"

    def test_lines_without_concordance(self):
        # Fixture pairs cover HEG4 and NB; A123 has not run yet.
        self.assertEqual(
            lr_lines_without_concordance(self.bundle.pairs, ("HEG4", "A123", "NB", "EG4")),
            ["A123", "EG4"],
        )
        self.assertEqual(lr_lines_without_concordance(self.bundle.pairs, ("HEG4", "NB")), [])
        self.assertEqual(lr_lines_without_concordance(self.bundle.pairs, ()), [])
        self.assertEqual(lr_lines_without_concordance(None, ("HEG4",)), ["HEG4"])

    def _tech(self, kind):
        b = self.bundle
        return lr_technology_frame(
            getattr(b, f"short_{kind}"), getattr(b, f"sim_{kind}"), self.caller
        )

    def test_technology_labels_split_by_platform_and_caller(self):
        self.assertEqual(TECH_ONT_PRE, "Long-read R3 ONT-HQ (pre-L8)")
        self.assertEqual(TECH_HIFI_PRE, "Long-read R3 HiFi (pre-L8)")
        self.assertEqual(TECH_ONT_L8, "Long-read R3 ONT-HQ (L8)")
        self.assertEqual(TECH_HIFI_L8, "Long-read R3 HiFi (L8)")
        # Short first, then pre-L8, then L8.
        self.assertEqual(
            TECH_ORDER, (TECH_SHORT, TECH_ONT_PRE, TECH_HIFI_PRE, TECH_ONT_L8, TECH_HIFI_L8)
        )
        # An unknown long caller or platform keeps a readable generic label.
        self.assertEqual(long_tech_label("clr", "relocate3-x"), "Long-read R3 clr (relocate3-x)")

    def test_technology_labels_and_short_caller_filter(self):
        frame = self._tech("correctness")
        self.assertEqual(set(frame["technology"]), {TECH_SHORT} | LONG_TECHS)
        short = frame[frame["technology"] == TECH_SHORT]
        self.assertEqual(set(short["caller"]), {self.caller})
        self.assertEqual(set(short["sample"]), {"cov5x_rep1", "cov30x_rep1"})
        self.assertEqual(
            set(frame.loc[frame["technology"] == TECH_HIFI_PRE, "sample"]),
            {"hifi_cov5x_rep1", "hifi_cov30x_rep1"},
        )
        self.assertEqual(
            set(frame.loc[frame["technology"] == TECH_HIFI_L8, "sample"]),
            {"hifi_cov30x_rep1"},
        )
        self.assertEqual(set(frame.loc[frame["technology"] == TECH_ONT_L8, "caller"]), {L8})

    def test_platform_falls_back_to_sample_prefix(self):
        long = self.bundle.sim_correctness.drop(columns=["platform"])
        frame = lr_technology_frame(None, long, self.caller)
        self.assertEqual(set(frame["technology"]), LONG_TECHS)

    def test_only_one_long_caller(self):
        long = self.bundle.sim_correctness
        frame = lr_technology_frame(None, long[long["caller"] == L8], self.caller)
        self.assertEqual(set(frame["technology"]), {TECH_ONT_L8, TECH_HIFI_L8})
        frame = lr_technology_frame(None, long[long["caller"] == PRE_L8], self.caller)
        self.assertEqual(set(frame["technology"]), {TECH_ONT_PRE, TECH_HIFI_PRE})

    def test_long_callers_present_in_display_order(self):
        b = self.bundle
        self.assertEqual(lr_long_callers(b.sim_correctness, b.ont_resources), [PRE_L8, L8])
        only_l8 = b.sim_correctness[b.sim_correctness["caller"] == L8]
        self.assertEqual(lr_long_callers(only_l8, None), [L8])
        self.assertEqual(lr_long_callers(None, None), [])

    def test_drop_callers_hides_pre_l8_rows(self):
        kept = lr_drop_callers(self.bundle.sim_correctness, [PRE_L8])
        self.assertEqual(set(kept["caller"]), {L8})
        self.assertIsNone(lr_drop_callers(None, [PRE_L8]))
        same = lr_drop_callers(self.bundle.sim_correctness, [])
        self.assertEqual(len(same), len(self.bundle.sim_correctness))

    def test_either_side_may_be_missing(self):
        frame = lr_technology_frame(self.bundle.short_correctness, None, self.caller)
        self.assertEqual(set(frame["technology"]), {TECH_SHORT})
        self.assertTrue(lr_technology_frame(None, None, self.caller).empty)

    def test_per_sample_recall_sums_counts(self):
        data = lr_sample_recall(self._tech("correctness")).set_index(["technology", "sample"])
        self.assertAlmostEqual(data.loc[(TECH_ONT_PRE, "ont-hq_cov5x_rep1"), "recall"], 24 / 60)
        self.assertAlmostEqual(data.loc[(TECH_ONT_L8, "ont-hq_cov5x_rep1"), "recall"], 24 / 60)
        self.assertAlmostEqual(data.loc[(TECH_HIFI_PRE, "hifi_cov30x_rep1"), "recall"], 52 / 60)
        self.assertAlmostEqual(data.loc[(TECH_SHORT, "cov5x_rep1"), "recall"], 26 / 60)
        # 2 short + 5 pre-L8 + 2 L8 samples.
        self.assertEqual(len(data), 9)

    def test_precision_from_precision_table(self):
        data = lr_sample_precision(self._tech("precision")).set_index(["technology", "sample"])
        self.assertAlmostEqual(data.loc[(TECH_ONT_PRE, "ont-hq_cov5x_rep1"), "precision"], 24 / 30)
        self.assertAlmostEqual(data.loc[(TECH_ONT_L8, "ont-hq_cov5x_rep1"), "precision"], 0.96)
        self.assertAlmostEqual(data.loc[(TECH_SHORT, "cov30x_rep1"), "precision"], 47 / 48)

    def test_resources_unit_conversion(self):
        data = lr_sample_resources(self._tech("resources")).set_index(["technology", "sample"])
        self.assertAlmostEqual(data.loc[(TECH_ONT_PRE, "ont-hq_cov5x_rep1"), "wall_hours"], 1.0)
        self.assertAlmostEqual(data.loc[(TECH_ONT_PRE, "ont-hq_cov5x_rep1"), "rss_gib"], 2.0)
        self.assertAlmostEqual(data.loc[(TECH_ONT_L8, "ont-hq_cov5x_rep1"), "wall_hours"], 1.5)
        self.assertAlmostEqual(data.loc[(TECH_SHORT, "cov30x_rep1"), "wall_hours"], 20.0)
        self.assertAlmostEqual(data.loc[(TECH_SHORT, "cov30x_rep1"), "rss_gib"], 20.0)

    def test_class_recall_pools_replicates(self):
        data = lr_class_recall(self._tech("correctness"))
        self.assertEqual(
            set(data["class_label"]), {"hom", "het", "somatic (CF 0.2 pooled)"}
        )
        row = data.query(
            "technology == @TECH_ONT_PRE and coverage == 5 and class_label == 'hom'"
        )
        self.assertAlmostEqual(row["recall"].iloc[0], (8 + 6 + 9 + 7) / 40)

    def test_somatic_label_names_pooled_fractions(self):
        frame = self._tech("correctness")
        self.assertIn("somatic (CF 0.2 pooled)", set(lr_class_recall(frame)["class_label"]))
        multi = frame.copy()
        somatic = multi["biological_class"] == "somatic_insertion"
        multi.loc[somatic & (multi["te_group"] == "hAT"), "cellular_fraction"] = 0.4
        multi.loc[somatic & (multi["te_group"] == "LTR_Gypsy"), "cellular_fraction"] = 0.1
        labels = set(lr_class_recall(multi)["class_label"])
        self.assertIn("somatic (CF 0.1/0.4 pooled)", labels)
        self.assertTrue({"hom", "het"} <= labels)

    def test_somatic_recall_by_cellular_fraction(self):
        frame = self._tech("correctness").copy()
        somatic = frame["biological_class"] == "somatic_insertion"
        frame.loc[somatic & (frame["te_group"] == "hAT"), "cellular_fraction"] = 0.4
        data = lr_somatic_fraction_recall(frame)
        self.assertEqual(set(data["cellular_fraction"]), {0.2, 0.4})
        row = data.query(
            "technology == @TECH_ONT_PRE and coverage == 5 and cellular_fraction == 0.4"
        )
        self.assertAlmostEqual(row["recall"].iloc[0], (1 + 2) / 20)
        # Somatic rows only: one row per fraction, never the hom/het CF of 1.0.
        self.assertEqual(len(data.query("technology == @TECH_ONT_PRE and coverage == 5")), 2)

    def test_short_label_override(self):
        frame = lr_technology_frame(
            self.bundle.short_correctness, None, self.caller, short_label="Short-read R3 (x)"
        )
        self.assertEqual(set(frame["technology"]), {"Short-read R3 (x)"})

    def test_te_group_recall(self):
        data = lr_te_group_recall(self._tech("correctness"))
        row = data.query(
            "technology == @TECH_SHORT and coverage == 30 and te_group == 'hAT'"
        )
        self.assertAlmostEqual(row["recall"].iloc[0], (10 + 10 + 4) / 30)

    def test_summary_table(self):
        summary = lr_sim_summary(
            lr_sample_recall(self._tech("correctness")),
            lr_sample_precision(self._tech("precision")),
            lr_sample_resources(self._tech("resources")),
        ).set_index(["technology", "coverage"])
        row = summary.loc[(TECH_ONT_PRE, 5)]
        self.assertAlmostEqual(row["mean_recall"], (24 / 60 + 30 / 60) / 2)
        self.assertAlmostEqual(row["mean_precision"], (0.8 + 0.75) / 2)
        self.assertAlmostEqual(row["mean_wall_hours"], 1.5)
        self.assertAlmostEqual(row["mean_rss_gib"], 3.0)
        row = summary.loc[(TECH_ONT_L8, 5)]
        self.assertAlmostEqual(row["mean_precision"], 0.96)
        self.assertAlmostEqual(row["mean_wall_hours"], 1.5)
        # Short first, then pre-L8 (ONT-HQ, HiFi), then L8 (ONT-HQ, HiFi).
        order = list(dict.fromkeys(summary.reset_index()["technology"]))
        self.assertEqual(order, list(TECH_ORDER))

    def test_concordance_bars(self):
        bars = lr_concordance_bars(self.bundle.pairs, 10)
        heg4 = bars[(bars["line"] == "HEG4")]
        short = heg4[heg4["comparison"] == "long_vs_short_union"].set_index("category")
        self.assertEqual(short.loc["Shared", "calls"], 85)
        self.assertEqual(short.loc["Long-read only", "calls"], 15)
        self.assertEqual(short.loc["Short-read only", "calls"], 25)
        r2 = heg4[heg4["comparison"] == "long_vs_r2_union"].set_index("category")
        self.assertEqual(r2.loc["RelocaTE2 only", "calls"], 23)
        self.assertEqual(set(bars["comparison"]), {"long_vs_short_union", "long_vs_r2_union"})
        wide = lr_concordance_bars(self.bundle.pairs, 100)
        self.assertEqual(
            wide.query("line == 'HEG4' and comparison == 'long_vs_short_union' "
                       "and category == 'Shared'")["calls"].iloc[0],
            87,
        )

    def test_jaccard_ranges(self):
        table = lr_jaccard_ranges(self.bundle.pairs, 10).set_index(["line", "comparison"])
        row = table.loc[("HEG4", "long_vs_short")]
        self.assertEqual(row["pairs"], 2)
        self.assertAlmostEqual(row["min_jaccard"], 0.5)
        self.assertAlmostEqual(row["max_jaccard"], 0.727273)
        self.assertAlmostEqual(table.loc[("HEG4", "short_vs_short"), "min_jaccard"], 0.7)
        self.assertNotIn(("NB", "short_vs_short"), table.index)
        # R2 parity rows: short R3 vs R2 on the same library, long vs each R2 library.
        self.assertAlmostEqual(table.loc[("HEG4", "short_vs_r2"), "median_jaccard"], 0.85)
        self.assertEqual(table.loc[("HEG4", "long_vs_r2"), "pairs"], 1)

    def test_short_vs_r2_per_library(self):
        data = lr_short_vs_r2(self.bundle.pairs, 100).set_index("library")
        self.assertEqual(list(data.index), ["HEG4_1"])
        row = data.loc["HEG4_1"]
        self.assertEqual(row["line"], "HEG4")
        self.assertEqual((row["shared"], row["a_only"], row["b_only"]), (87, 3, 8))
        self.assertAlmostEqual(row["jaccard"], 87 / 98, places=5)

    def test_union_table(self):
        table = lr_union_table(self.bundle.pairs, 10).set_index(["line", "comparison"])
        row = table.loc[("HEG4", "long_vs_short_union")]
        self.assertEqual(
            (row["libraries"], row["shared"], row["long_only"], row["other_only"]),
            (2, 85, 15, 25),
        )
        self.assertEqual(row["other_label"], "Short-read only")
        self.assertEqual(table.loc[("HEG4", "long_vs_r2_union"), "other_label"], "RelocaTE2 only")

    def test_summary_puts_derived_short_label_first(self):
        tech = lr_technology_frame(
            self.bundle.short_correctness, self.bundle.sim_correctness, self.caller,
            short_label="Short-read R3 (baseline)",
        )
        summary = lr_sim_summary(lr_sample_recall(tech), None, None)
        self.assertEqual(summary["technology"].iloc[0], "Short-read R3 (baseline)")
        self.assertEqual(summary["technology"].iloc[-1], TECH_HIFI_L8)

    def test_union_member_counts(self):
        bars = lr_concordance_bars(self.bundle.pairs, 10)
        libs = bars.groupby(["line", "comparison"])["libraries"].first()
        self.assertEqual(libs[("HEG4", "long_vs_short_union")], 2)
        self.assertEqual(libs[("HEG4", "long_vs_r2_union")], 1)
        agree = lr_status_agreement(self.bundle.pairs, 10).set_index(["line", "comparison"])
        self.assertEqual(agree.loc[("NB", "long_vs_short_union"), "libraries"], 1)
        no_members = self.bundle.pairs.drop(columns=["members"])
        self.assertTrue(lr_concordance_bars(no_members, 10)["libraries"].isna().all())

    def test_status_agreement_share(self):
        data = lr_status_agreement(self.bundle.pairs, 10).set_index(["line", "comparison"])
        self.assertAlmostEqual(
            data.loc[("HEG4", "long_vs_short_union"), "same_status_share"], 80 / 85
        )
        # shared == 0 -> undefined share, not a division error.
        self.assertTrue(pd.isna(data.loc[("NB", "long_vs_r2_union"), "same_status_share"]))

    def test_control_counts(self):
        data = lr_control_counts(self.bundle.control)
        self.assertEqual(
            dict(zip(data["set_label"], data["nonref_calls"])),
            {"Long-read R3 (L8)": 3, "Short-read R3": 5, "RelocaTE2": 4},
        )

    def test_real_resources_grouped_by_line(self):
        data = lr_real_resources(self.bundle.ont_resources, self.bundle.illumina_resources)
        self.assertEqual(REAL_TECH_ONT_PRE, "Long-read R3 (ONT, per line, pre-L8)")
        self.assertEqual(REAL_TECH_ONT_L8, "Long-read R3 (ONT, per line, L8)")
        self.assertEqual(REAL_TECH_ILLUMINA, "Short-read R3 (Illumina, per library)")
        self.assertEqual(
            set(data["technology"]), {REAL_TECH_ONT_PRE, REAL_TECH_ONT_L8, REAL_TECH_ILLUMINA}
        )
        heg4 = data[data["line"] == "HEG4"].set_index(["technology", "sample"])
        self.assertEqual(
            set(heg4.index),
            {(REAL_TECH_ONT_PRE, "HEG4"), (REAL_TECH_ONT_L8, "HEG4"),
             (REAL_TECH_ILLUMINA, "HEG4_1"), (REAL_TECH_ILLUMINA, "HEG4_2")},
        )
        self.assertAlmostEqual(heg4.loc[(REAL_TECH_ONT_PRE, "HEG4"), "wall_hours"], 24.0)
        self.assertAlmostEqual(heg4.loc[(REAL_TECH_ONT_PRE, "HEG4"), "rss_gib"], 32.0)
        self.assertAlmostEqual(heg4.loc[(REAL_TECH_ONT_L8, "HEG4"), "wall_hours"], 20.0)
        self.assertAlmostEqual(heg4.loc[(REAL_TECH_ILLUMINA, "HEG4_2"), "wall_hours"], 1.5)
        nb = data[data["line"] == "NB"]
        self.assertEqual(set(nb["technology"]), {REAL_TECH_ONT_PRE, REAL_TECH_ILLUMINA})
        self.assertTrue(lr_real_resources(None, None).empty)


@unittest.skipUnless(HAS_PLOTLY, "plotly is not installed")
class TestLongReadPlots(unittest.TestCase):
    def test_figures_build(self):
        from dashboard.plots import longread as plots

        bundle = load_longread_bundle(longread_locations(CONFIG))
        tech = lr_technology_frame(bundle.short_correctness, bundle.sim_correctness,
                                   "relocate3-blat-bwaaln")
        recall = lr_sample_recall(tech)
        fig = plots.coverage_points_figure(recall, "recall", "Detection recall")
        names = {trace.name for trace in fig.data}
        self.assertTrue({TECH_SHORT} | LONG_TECHS <= names)
        # Each technology keeps its own colour; L8 and pre-L8 never share one.
        colors = {plots._color(tech) for tech in LONG_TECHS}
        self.assertEqual(len(colors), 4)
        self.assertNotIn(None, colors)
        plots.class_recall_figure(lr_class_recall(tech))
        plots.somatic_fraction_figure(lr_somatic_fraction_recall(tech))
        plots.te_group_recall_figure(lr_te_group_recall(tech).query("coverage == 30"))
        plots.concordance_figure(lr_concordance_bars(bundle.pairs, 10))
        plots.status_agreement_figure(lr_status_agreement(bundle.pairs, 10))
        plots.control_figure(lr_control_counts(bundle.control))
        real = lr_real_resources(bundle.ont_resources, bundle.illumina_resources)
        fig = plots.real_resource_figure(real, "wall_hours", "Wall time (h)")
        self.assertEqual(
            {trace.name for trace in fig.data},
            {REAL_TECH_ONT_PRE, REAL_TECH_ONT_L8, REAL_TECH_ILLUMINA},
        )


if __name__ == "__main__":
    unittest.main()
