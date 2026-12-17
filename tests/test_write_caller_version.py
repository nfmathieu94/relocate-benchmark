# tests/test_write_caller_version.py
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline.write_caller_version import describe  # noqa: E402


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
        self.assertEqual(describe(self.cfg, "rt2", "", self.adapter)["version"], "2.0.1")

    def test_no_version_source_gives_null(self):
        self.assertIsNone(describe(self.cfg, "other", "", self.adapter)["version"])


class ArrayHookTest(unittest.TestCase):
    def test_array_records_version_before_running_adapter(self):
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        hook = text.index("pipeline/write_caller_version.py")
        self.assertLess(hook, text.index('/usr/bin/time -v -o "$TIME_FILE"'))
        self.assertIn('--out "$RES_DIR/${SAMPLE}.caller_version.json"', text)


if __name__ == "__main__":
    unittest.main()
