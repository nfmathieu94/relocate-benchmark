"""config/benchmark.longread.toml: dataset/caller pairing and isolated roots.

The main profile's task list is pinned separately by the golden test in
tests/test_dataset_pairing.py.
"""
import importlib.util
import sys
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
PINNED = {"relocate3-longread": PINNED_RT3_LONG, "relocate3-blat-bwaaln": PINNED_RT3}


class TestLongreadProfile(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config(PROFILE)

    def test_dataset_caller_pairing(self):
        expected = {
            "ricetelib_lr": ("long", True, ["relocate3-longread"]),
            "real_ont": ("ont-hq", False, ["relocate3-longread"]),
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

    def test_only_two_callers_both_pinned(self):
        callers = self.cfg["callers"]
        self.assertEqual(set(callers), {"relocate3-longread", "relocate3-blat-bwaaln"})
        for name, table in callers.items():
            with self.subTest(caller=name):
                self.assertIs(table["enabled"], True)
                self.assertEqual(table["repo"], PINNED[name])
        self.assertEqual(callers["relocate3-longread"]["adapter"], "callers/relocate3-longread")
        self.assertEqual(callers["relocate3-longread"]["consensus_engine"], "abpoa")
        short = callers["relocate3-blat-bwaaln"]
        main = load_config(REPO_ROOT / "config" / "benchmark.toml")["callers"][
            "relocate3-blat-bwaaln"
        ]
        for key in ("adapter", "tsd", "te_aligner", "genome_aligner", "require_both_junctions"):
            self.assertEqual(short[key], main[key], key)

    def test_short_and_long_sim_inputs_match(self):
        ds = self.cfg["datasets"]
        main = load_config(REPO_ROOT / "config" / "benchmark.toml")["datasets"]["ricetelib"]
        for key in ("reference", "te_library", "repeatmasker", "repeatmasker_gff", "te_name"):
            self.assertEqual(ds["ricetelib_lr"][key], main[key], key)
        for key in ("reference", "te_library", "repeatmasker", "te_name"):
            self.assertEqual(ds["real_ont"][key], ds["real_illumina"][key], key)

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
