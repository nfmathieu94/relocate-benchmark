"""Per-dataset ``read_type``, ``callers`` and ``truth`` keys.

The golden files under tests/fixtures/task_enumeration/ were generated from the
pre-change config_env.py (``config_env.py --config <profile> [--dataset full]
tasks``) and pin that existing profiles enumerate byte-identical task lists.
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

GOLDEN_DIR = REPO_ROOT / "tests" / "fixtures" / "task_enumeration"
PROFILES = (
    "benchmark",
    "benchmark.checkpoint-213a0df",
    "benchmark.dev",
    "benchmark.bisect",
    "benchmark.chr3fixes",
    "benchmark.full-aligners",
)

MANIFEST = (
    "sample\tcoverage\treplicate\tr1\tr2\n"
    "s1\t5\t1\treads/s1/R1.fastq\treads/s1/R2.fastq\n"
    "s2\t15\t2\treads/s2/R1.fastq\treads/s2/R2.fastq\n"
)


# The golden files hold this machine's absolute panel paths, so where the
# panels are absent the guard skips the comparison (reported as a skip).
def _panels_available(cfg_path: Path) -> bool:
    tables = config_env._dataset_tables(load_config(cfg_path))
    return all(
        (Path(t["panel_root"]) / "panel_manifest.tsv").is_file()
        for t in tables.values()
        if t.get("enabled", True) is True
    )


class TestExistingProfilesUnchanged(unittest.TestCase):
    def test_task_enumeration_is_byte_identical(self):
        for profile in PROFILES:
            cfg_path = REPO_ROOT / "config" / f"{profile}.toml"
            for selection in ("default", "full"):
                with self.subTest(profile=profile, selection=selection):
                    if not _panels_available(cfg_path):
                        self.skipTest(f"panel manifests for {profile} not on disk")
                    argv = ["--config", str(cfg_path)]
                    if selection == "full":
                        argv += ["--dataset", "full"]
                    out = config_env.run(argv + ["tasks"])
                    golden = (GOLDEN_DIR / f"{profile}.{selection}.tsv").read_text()
                    self.assertEqual(out, golden)


def _write_config(tmp: Path, datasets: str) -> Path:
    for name in ("a", "b"):
        panel = tmp / name
        panel.mkdir()
        (panel / "panel_manifest.tsv").write_text(MANIFEST)
    cfg = tmp / "benchmark.toml"
    cfg.write_text(
        f"""
[benchmark]
default_dataset = "a"

{datasets}

[run]
work_root = "runs"
threads   = 2

[scoring]
match_window = 10

[callers.c1]
enabled = true
adapter = "callers/relocate3"

[callers.c2]
enabled = true
adapter = "callers/relocate3"

[callers.c3]
enabled = false
adapter = "callers/relocate3"
"""
    )
    return cfg


def _dataset(tmp: Path, name: str, extra: str = "") -> str:
    return f"""
[datasets.{name}]
panel_root   = "{tmp / name}"
reference    = "/ref.fa"
te_library   = "/te.fa"
repeatmasker = "/rm.out"
te_name      = "mPing"
{extra}
"""


def _pairs(out: str) -> list[tuple[str, str]]:
    return sorted({tuple(ln.split("\t")[:2]) for ln in out.splitlines() if ln})


class TestDatasetCallerPairing(unittest.TestCase):
    def test_absent_callers_means_every_enabled_caller(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a") + _dataset(tmp, "b"))
            out = config_env.run(["--config", str(cfg), "--dataset", "full", "tasks"])
            self.assertEqual(
                _pairs(out), [("a", "c1"), ("a", "c2"), ("b", "c1"), ("b", "c2")]
            )

    def test_callers_list_restricts_pairs(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(
                tmp,
                _dataset(tmp, "a", 'callers = ["c2"]')
                + _dataset(tmp, "b", 'callers = ["c1"]'),
            )
            out = config_env.run(["--config", str(cfg), "--dataset", "full", "tasks"])
            self.assertEqual(_pairs(out), [("a", "c2"), ("b", "c1")])
            self.assertEqual(
                config_env.run(["--config", str(cfg), "--dataset", "full", "count"]),
                "4\n",
            )
            self.assertEqual(
                config_env.run(
                    ["--config", str(cfg), "--dataset", "full", "indices", "--caller", "c1"]
                ),
                "2,3\n",
            )

    def test_unknown_caller_in_callers_is_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", 'callers = ["nope"]'))
            with self.assertRaisesRegex(ValueError, r"dataset 'a'.*unknown caller.*nope"):
                config_env.run(["--config", str(cfg), "tasks"])

    def test_disabled_caller_in_callers_is_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", 'callers = ["c1", "c3"]'))
            with self.assertRaisesRegex(ValueError, r"dataset 'a'.*disabled caller.*c3"):
                config_env.run(["--config", str(cfg), "tasks"])

    def test_empty_callers_is_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", "callers = []"))
            with self.assertRaisesRegex(ValueError, r"dataset 'a': callers must not be empty"):
                config_env.run(["--config", str(cfg), "tasks"])

    def test_callers_must_be_list_of_strings(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", 'callers = "c1"'))
            with self.assertRaisesRegex(ValueError, r"dataset 'a'.*callers"):
                config_env.run(["--config", str(cfg), "tasks"])


class TestReadTypeAndTruth(unittest.TestCase):
    def test_defaults(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = load_config(_write_config(tmp, _dataset(tmp, "a")))
            settings = config_env.dataset_settings(cfg, "a")
            self.assertEqual(settings["read_type"], "short")
            self.assertIs(settings["truth"], True)
            self.assertEqual(settings["callers"], ["c1", "c2"])

    def test_explicit_values(self):
        for read_type in ("short", "ont", "ont-hq", "hifi", "clr", "long"):
            with self.subTest(read_type=read_type), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                cfg = load_config(
                    _write_config(
                        tmp,
                        _dataset(
                            tmp,
                            "a",
                            f'read_type = "{read_type}"\ntruth = false\ncallers = ["c2"]',
                        ),
                    )
                )
                settings = config_env.dataset_settings(cfg, "a")
                self.assertEqual(settings["read_type"], read_type)
                self.assertIs(settings["truth"], False)
                self.assertEqual(settings["callers"], ["c2"])

    def test_unknown_read_type_is_error(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", 'read_type = "nanopore"'))
            with self.assertRaisesRegex(ValueError, r"dataset 'a'.*read_type.*nanopore"):
                config_env.run(["--config", str(cfg), "tasks"])

    def test_truth_must_be_bool(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            cfg = _write_config(tmp, _dataset(tmp, "a", 'truth = "no"'))
            with self.assertRaisesRegex(ValueError, r"dataset 'a'.*truth"):
                config_env.run(["--config", str(cfg), "tasks"])


if __name__ == "__main__":
    unittest.main()
