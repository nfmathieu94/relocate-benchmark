# tests/test_write_caller_version.py
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline import write_caller_version  # noqa: E402
from pipeline.write_caller_version import describe, main  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


class DescribeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.email", "t@example.invalid")
        git(self.repo, "config", "user.name", "t")
        (self.repo / "f.py").write_text("x = 1\n")
        git(self.repo, "add", "f.py")
        git(self.repo, "commit", "-qm", "init")
        self.adapter = Path(self.tmp.name) / "adapter"
        self.adapter.mkdir()
        (self.adapter / "pixi.lock").write_text("lock\n")
        self.cfg = {"callers": {"rt3": {}, "rt2": {"version": "2.0.1"}, "other": {}}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_repo_short_rev(self):
        d = describe(self.cfg, "rt3", str(self.repo), self.adapter)
        self.assertEqual(d["version"], d["caller_git_rev"][:7])
        self.assertFalse(d["dirty"])
        self.assertIn("pixi.lock", d["lock_sha256"])
        self.assertEqual(d["version_source"], "git")

    def test_tagged_repo(self):
        git(self.repo, "tag", "v0.3.0")
        d = describe(self.cfg, "rt3", str(self.repo), self.adapter)
        self.assertEqual(d["version"], "v0.3.0+" + d["caller_git_rev"][:7])

    def test_dirty_repo(self):
        (self.repo / "f.py").write_text("x = 2\n")
        d = describe(self.cfg, "rt3", str(self.repo), self.adapter)
        self.assertTrue(d["dirty"])
        self.assertTrue(d["version"].endswith("-dirty"))

    def test_declared_version_without_repo(self):
        d = describe(self.cfg, "rt2", "", self.adapter)
        self.assertEqual(d["version"], "2.0.1")
        self.assertEqual(d["version_source"], "config")
        self.assertNotIn("dirty", d)  # nothing checked the source tree

    def test_no_version_source_gives_null(self):
        d = describe(self.cfg, "other", "", self.adapter)
        self.assertIsNone(d["version"])
        self.assertIsNone(d["version_source"])
        self.assertNotIn("dirty", d)

    def test_failed_git_status_is_an_error_not_clean(self):
        real = write_caller_version._git

        def fake(repo, *args):
            return None if args[0] == "status" else real(repo, *args)
        with mock.patch.object(write_caller_version, "_git", side_effect=fake):
            with self.assertRaises(SystemExit) as cm:
                describe(self.cfg, "rt3", str(self.repo), self.adapter)
        self.assertIn("git status", str(cm.exception.code))

    def test_mode_run_replay_frozen(self):
        cfg = {"callers": {
            "rt3": {"adapter": "callers/relocate3"},
            "rep": {"adapter": "callers/relocate3-replay", "replay_manifest": "config/r.json"},
            "fz": {"adapter": "callers/frozen"},
            "fz-slash": {"adapter": "./callers/frozen/"},
            "notfrozen": {"adapter": "callers/frozen-like"}}}
        expected = {"rt3": "run", "rep": "replay", "fz": "frozen", "fz-slash": "frozen",
                    "notfrozen": "run"}
        for caller, mode in expected.items():
            with self.subTest(caller=caller):
                self.assertEqual(describe(cfg, caller, "", self.adapter)["mode"], mode)

    def test_unknown_caller_is_a_clean_error(self):
        with self.assertRaises(SystemExit) as cm:
            describe(self.cfg, "nope", "", self.adapter)
        self.assertIn("'nope'", str(cm.exception.code))


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.cfg = self.base / "c.toml"
        self.cfg.write_text('[callers.rt3]\nadapter = "a"\n')
        self.adapter = self.base / "adapter"
        self.adapter.mkdir()
        self.out = self.base / "res" / "s1.caller_version.json"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, repo):
        with contextlib.redirect_stdout(io.StringIO()):
            return main(["--config", str(self.cfg), "--caller", "rt3", "--repo", str(repo),
                         "--adapter-dir", str(self.adapter), "--out", str(self.out)])

    def test_non_git_folder_fails_without_output(self):
        plain = self.base / "plain"
        plain.mkdir()
        with self.assertRaises(SystemExit) as cm:
            self.run_main(plain)
        self.assertNotEqual(cm.exception.code, 0)
        msg = str(cm.exception.code)
        self.assertIn("not a git checkout", msg)
        self.assertIn("dubious ownership", msg)
        self.assertFalse(self.out.exists())

    def test_writes_record_for_git_repo(self):
        repo = self.base / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "t@example.invalid")
        git(repo, "config", "user.name", "t")
        (repo / "f.py").write_text("x = 1\n")
        git(repo, "add", "f.py")
        git(repo, "commit", "-qm", "init")
        self.assertEqual(self.run_main(repo), 0)
        record = json.loads(self.out.read_text())
        self.assertEqual(set(record), {"caller", "version", "version_source", "caller_git_rev",
                                       "dirty", "lock_sha256", "mode"})
        self.assertEqual(record["mode"], "run")
        self.assertEqual(record["version_source"], "git")
        self.assertIs(record["dirty"], False)
        self.assertEqual(list(self.out.parent.iterdir()), [self.out])  # no leftover .tmp


class ArrayHookTest(unittest.TestCase):
    def test_array_records_version_before_running_adapter(self):
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        hook = text.index("pipeline/write_caller_version.py")
        self.assertLess(hook, text.index('/usr/bin/time -v -o "$TIME_FILE"'))
        self.assertIn('VERSION_FILE="$RES_DIR/${SAMPLE}.caller_version.json"', text)
        self.assertIn('--out "$VERSION_FILE"', text)

    def test_stale_record_removed_before_hook(self):
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        self.assertLess(text.index('rm -f "$VERSION_FILE"'),
                        text.index("pipeline/write_caller_version.py"))

    def test_hook_is_non_fatal(self):
        # The script runs under set -euo pipefail: an unguarded failure aborts the task.
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        self.assertIn('if ! "$PY" pipeline/write_caller_version.py', text)


if __name__ == "__main__":
    unittest.main()
