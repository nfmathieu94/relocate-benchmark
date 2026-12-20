"""config/benchmark.longread.toml: dataset/caller pairing and isolated roots.

The main profile's task list is pinned separately by the golden test in
tests/test_dataset_pairing.py.
"""
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

_spec = importlib.util.spec_from_file_location(
    "config_env", REPO_ROOT / "pipeline" / "config_env.py"
)
config_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(config_env)

from lib.config import load_config  # noqa: E402

PROFILE = REPO_ROOT / "config" / "benchmark.longread.toml"
PINNED_RT3 = (
    "/bigdata/stajichlab/nmath020/github/github_tools/RelocaTE/"
    "RelocaTE3_jason/RelocaTE3-bench-2dcbaac"
)
# The long-read caller moved to RelocaTE3 fad14a5 (PR #79, long-read L7);
# the short-read caller stays on 2dcbaac (its 22 real runs used it).
PINNED_RT3_LONG = PINNED_RT3.replace("bench-2dcbaac", "bench-fad14a5")
# The L8 caller (RelocaTE3 main 1fa4314, PR #80: lr-call ghost-call filters)
# reruns the same long-read samples under its own key, so the pre-L8 results
# stay side by side for comparison.
PINNED_RT3_L8 = PINNED_RT3.replace("bench-2dcbaac", "bench-1fa4314")
LONG_CALLERS = ["relocate3-longread", "relocate3-longread-l8"]
PINNED = {
    "relocate3-longread": PINNED_RT3_LONG,
    "relocate3-longread-l8": PINNED_RT3_L8,
    "relocate3-blat-bwaaln": PINNED_RT3,
}


class TestLongreadProfile(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(PROFILE)

    def test_dataset_caller_pairing(self):
        expected = {
            # competitor batch 1 (TLDR, TELR) runs on the simulated panel only, for now
            "ricetelib_lr": ("long", True, LONG_CALLERS + ["telr", "tldr"]),
            "real_ont": ("ont-hq", False, LONG_CALLERS),
            "real_illumina": ("short", False, ["relocate3-blat-bwaaln"]),
        }
        self.assertEqual(set(self.cfg["datasets"]), set(expected))
        for name, (read_type, truth, callers) in expected.items():
            with self.subTest(dataset=name):
                settings = config_env.dataset_settings(self.cfg, name)
                self.assertEqual(settings["read_type"], read_type)
                self.assertEqual(settings["truth"], truth)
                self.assertEqual(settings["callers"], callers)
        self.assertEqual(config_env._default_dataset(self.cfg), "ricetelib_lr")

    def test_three_callers_all_pinned(self):
        # RelocaTE3 callers: exactly the pinned three, enabled. Competitor callers (batch 1,
        # docs/plans/2026-12-19-competitor-batch1.md) carry a version and their own adapter;
        # they are enabled only for approved runs.
        competitors = {"telr": "1.1", "tldr": "46d9718"}
        callers = {n: t for n, t in self.cfg["callers"].items() if n not in competitors}
        for name, version in competitors.items():
            with self.subTest(caller=name):
                table = self.cfg["callers"][name]
                self.assertEqual(table["version"], version)
                self.assertEqual(table["adapter"], f"callers/{name}")
        self.assertEqual(set(callers), set(PINNED))
        for name, table in callers.items():
            with self.subTest(caller=name):
                self.assertIs(table["enabled"], True)
                self.assertEqual(table["repo"], PINNED[name])
        for name in LONG_CALLERS:
            with self.subTest(caller=name):
                self.assertEqual(callers[name]["adapter"], "callers/relocate3-longread")
                self.assertEqual(callers[name]["consensus_engine"], "abpoa")
        self.assertEqual(callers["relocate3-longread-l8"]["label"], "RelocaTE3 long-read L8")
        short = callers["relocate3-blat-bwaaln"]
        main = load_config(REPO_ROOT / "config" / "benchmark.toml")["callers"][
            "relocate3-blat-bwaaln"
        ]
        for key in ("adapter", "tsd", "te_aligner", "genome_aligner", "require_both_junctions"):
            self.assertEqual(short[key], main[key], key)

    def test_tldr_size_limits_are_the_library_length_range(self):
        # User decision 2026-12-19 (TLDR Option A), before any TLDR run: TLDR's defaults
        # (200 / 10000 bp) would drop 54 of riceTElib's 500 families, so min_te_len /
        # max_te_len are the library's shortest and longest element.
        tldr = self.cfg["callers"]["tldr"]
        self.assertEqual((tldr["min_te_len"], tldr["max_te_len"]), (80, 16547))
        lib = Path(self.cfg["datasets"]["ricetelib_lr"]["te_library"])
        if not lib.is_file():
            self.skipTest(f"library not on this machine: {lib}")
        lengths, n = [], None
        for line in lib.read_text().splitlines():
            if line.startswith(">"):
                lengths.append(0)
            else:
                lengths[-1] += len(line.strip())
        self.assertEqual((min(lengths), max(lengths)), (80, 16547))

    def test_short_and_long_sim_inputs_match(self):
        ds = self.cfg["datasets"]
        main = load_config(REPO_ROOT / "config" / "benchmark.toml")["datasets"]["ricetelib"]
        for key in ("reference", "te_library", "repeatmasker", "repeatmasker_gff", "te_name"):
            self.assertEqual(ds["ricetelib_lr"][key], main[key], key)
        for key in ("reference", "te_library", "repeatmasker", "te_name"):
            self.assertEqual(ds["real_ont"][key], ds["real_illumina"][key], key)

    def test_concordance_uses_l8_long_caller(self):
        self.assertEqual(self.cfg["concordance"]["long_caller"], "relocate3-longread-l8")
        self.assertEqual(self.cfg["concordance"]["short_caller"], "relocate3-blat-bwaaln")

    def test_labels_mode_reads_config_label(self):
        out = config_env.run(
            ["--config", str(PROFILE), "--dataset", "full", "labels"]
        ).splitlines()
        labels = dict(line.split("\t") for line in out)
        self.assertEqual(labels["relocate3-longread"], "RelocaTE3 long-read")
        self.assertEqual(labels["relocate3-longread-l8"], "RelocaTE3 long-read L8")

    def test_l8_only_submission_selects_rerun_tasks(self):
        # submit_benchmark.sh --caller relocate3-longread-l8 --dataset full:
        # 18 simulated + 5 real ONT tasks, never a pre-L8 or short-read task.
        # panels/real_* are built per checkout (gitignored), so the real
        # panels are stand-in manifests: the five ONT lines, one library each.
        lines = ["HEG4", "A119", "A123", "EG4", "NB"]
        with tempfile.TemporaryDirectory() as tmp:
            text = PROFILE.read_text()
            ont, illumina = Path(tmp) / "real_ont", Path(tmp) / "real_illumina"
            ont.mkdir()
            illumina.mkdir()
            (ont / "panel_manifest.tsv").write_text(
                "sample\tcoverage\treplicate\treads\n"
                + "".join(f"{x}\t0\t1\treads/{x}.ont.fq.gz\n" for x in lines)
            )
            (illumina / "panel_manifest.tsv").write_text(
                "sample\tcoverage\treplicate\tr1\tr2\n"
                + "".join(f"{x}_1\t0\t1\t{x}_1/R1.fq.gz\t{x}_1/R2.fq.gz\n" for x in lines)
            )
            for name, panel in (("real_ont", ont), ("real_illumina", illumina)):
                self.assertIn(f'"panels/{name}"', text)
                text = text.replace(f'"panels/{name}"', f'"{panel}"')
            config = Path(tmp) / "benchmark.longread.toml"
            config.write_text(text)
            records = config_env._task_records(load_config(config), "full")
            out = config_env.run(
                ["--config", str(config), "--dataset", "full",
                 "--caller", "relocate3-longread-l8", "indices"]
            ).strip()
        l8 = [records[int(i)] for i in out.split(",")]
        self.assertEqual({r["caller"] for r in l8}, {"relocate3-longread-l8"})
        datasets = [r["dataset"] for r in l8]
        self.assertEqual(datasets.count("ricetelib_lr"), 18)
        self.assertEqual([r["sample"] for r in l8 if r["dataset"] == "real_ont"], lines)
        self.assertEqual(len(l8), 23)

    def test_scoring_matches_checkpoint_baseline(self):
        checkpoint = load_config(REPO_ROOT / "config" / "benchmark.checkpoint-213a0df.toml")
        self.assertEqual(self.cfg["scoring"], checkpoint["scoring"])

    def test_roots_never_collide_with_other_profiles(self):
        run = self.cfg["run"]
        mine = {run["work_root"], run["report_root"], run["truth_root"]}
        self.assertEqual(len(mine), 3)
        others = sorted(p for p in (REPO_ROOT / "config").glob("benchmark*.toml") if p != PROFILE)
        self.assertTrue(others)
        for path in others:
            other = load_config(path)
            with self.subTest(profile=path.name):
                theirs = {
                    other["run"]["work_root"],
                    other["run"].get("report_root", "reports"),
                    other["run"].get("truth_root", "truth"),
                }
                self.assertFalse(mine & theirs)
                # A dataset dir of another profile (root/<dataset>) must never
                # be one of ours, e.g. a dataset named "longread" under runs/.
                datasets = config_env._dataset_tables(other)
                for root in theirs:
                    for dataset in datasets:
                        self.assertNotIn(str(Path(root) / dataset), mine)
                        self.assertNotIn(
                            str(Path(root) / "datasets" / dataset), mine
                        )


if __name__ == "__main__":
    unittest.main()
