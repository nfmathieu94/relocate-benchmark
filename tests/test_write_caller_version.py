# tests/test_write_caller_version.py
import contextlib
import datetime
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

    def test_competitor_env_lock_is_recorded(self):
        # competitor callers: adapter <repo>/callers/<name>, lock <repo>/env/callers/<name>/
        repo = Path(self.tmp.name) / "bench"
        adapter = repo / "callers" / "temp2"
        adapter.mkdir(parents=True)
        lock = repo / "env" / "callers" / "temp2" / "pixi.lock"
        lock.parent.mkdir(parents=True)
        lock.write_text("competitor lock\n")
        d = describe(self.cfg, "rt2", "", adapter)
        import hashlib
        self.assertEqual(d["lock_sha256"], {"env/callers/temp2/pixi.lock":
                                            hashlib.sha256(b"competitor lock\n").hexdigest()})

    def test_no_env_lock_records_nothing_extra(self):
        d = describe(self.cfg, "rt2", "", self.adapter)
        self.assertEqual(sorted(d["lock_sha256"]), ["pixi.lock"])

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
            "notfrozen": {"adapter": "callers/frozen-like"},
            "fz-typed": {"adapter_type": "frozen", "adapter": "callers/frozen-v2"},
            "frozen": {}}}  # no adapter key: the pipeline uses callers/<caller>
        expected = {"rt3": "run", "rep": "replay", "fz": "frozen", "fz-slash": "frozen",
                    "notfrozen": "run", "fz-typed": "frozen", "frozen": "frozen"}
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
                                       "dirty", "lock_sha256", "mode", "recorded_at"})
        self.assertEqual(record["mode"], "run")
        stamp = datetime.datetime.fromisoformat(record["recorded_at"])
        self.assertEqual(stamp.utcoffset(), datetime.timedelta(0))  # UTC, tz-aware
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

    def test_completed_sample_check_guards_removal(self):
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        self.assertLess(text.index('if [[ -e "$OUTDIR/.run_complete" ]]'),
                        text.index('rm -f "$VERSION_FILE"'))

    def test_hook_is_non_fatal(self):
        # The script runs under set -euo pipefail: an unguarded failure aborts the task.
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        self.assertIn('if ! "$PY" pipeline/write_caller_version.py', text)


HOOK_START = "# >>> caller version hook"
HOOK_END = "# <<< caller version hook"
FAKE_PY = """#!/usr/bin/env bash
# stands in for "$PY pipeline/write_caller_version.py ... --out FILE"
echo called >> "$CALLS"
[[ "${FAKE_FAIL:-0}" == 1 ]] && exit 3
while [[ $# -gt 0 ]]; do
  if [[ "$1" == --out ]]; then echo '{"new": true}' > "$2"; fi
  shift
done
"""


class ArrayHookRunTest(unittest.TestCase):
    """Run the hook block extracted from run_benchmark_array.sh under bash -euo pipefail."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.outdir = base / "runs/toy/c/s1"
        self.outdir.mkdir(parents=True)
        self.res = base / "res"
        self.res.mkdir()
        self.version_file = self.res / "s1.caller_version.json"
        self.calls = base / "calls.log"
        self.fake = base / "fakepy"
        self.fake.write_text(FAKE_PY)
        self.fake.chmod(0o755)
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        start, end = text.index(HOOK_START), text.index(HOOK_END)
        self.hook = text[start:end]

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, fail=False):
        env = {"PATH": "/usr/bin:/bin", "PY": str(self.fake), "CALLS": str(self.calls),
               "OUTDIR": str(self.outdir), "RES_DIR": str(self.res),
               "VERSION_FILE": str(self.version_file), "CONFIG": "c.toml", "CALLER": "c",
               "ADAPTER": "callers/c", "FAKE_FAIL": "1" if fail else "0"}
        return subprocess.run(["bash", "-euo", "pipefail", "-c", self.hook], env=env,
                              capture_output=True, text=True, cwd=self.tmp.name)

    def called(self):
        return self.calls.is_file()

    def test_completed_sample_keeps_existing_record(self):
        (self.outdir / ".run_complete").write_text("done\n")
        self.version_file.write_text('{"old": true}\n')
        r = self.run_hook()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.version_file.read_text(), '{"old": true}\n')
        self.assertFalse(self.called())

    def test_completed_sample_without_record_writes_none(self):
        (self.outdir / ".run_complete").write_text("done\n")
        r = self.run_hook()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.version_file.exists())
        self.assertFalse(self.called())

    def test_incomplete_sample_replaces_stale_record(self):
        self.version_file.write_text('{"old": true}\n')
        r = self.run_hook()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.version_file.read_text(), '{"new": true}\n')
        self.assertTrue(self.called())

    def test_failed_record_is_non_fatal_and_leaves_no_stale_record(self):
        self.version_file.write_text('{"old": true}\n')
        r = self.run_hook(fail=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(self.version_file.exists())
        self.assertIn("WARNING", r.stderr)


RESOURCE_START = "# >>> adapter and resource hook"
RESOURCE_END = "# <<< adapter and resource hook"
FAKE_PY_ANY = """#!/usr/bin/env bash
# stands in for every "$PY <script> ... --out FILE" call in the array task
echo "$1" >> "$CALLS"
while [[ $# -gt 0 ]]; do
  if [[ "$1" == --out ]]; then echo fresh > "$2"; fi
  shift
done
"""


class ArrayResourceRunTest(unittest.TestCase):
    """Run the version hook plus the adapter/resource block under bash -euo pipefail.

    A completed sample is skipped by its adapter, so timing it would record
    near-zero resources; the task must keep the existing time-v and .tsv rows.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.outdir = base / "runs/toy/c/s1"
        self.outdir.mkdir(parents=True)
        self.res = base / "res"
        self.res.mkdir()
        self.adapter = base / "callers/c"
        self.adapter.mkdir(parents=True)
        (self.adapter / "run.sh").write_text('echo ran >> "$CALLS"\n')
        self.time_file = self.res / "s1.time-v.txt"
        self.tsv = self.res / "s1.tsv"
        self.calls = base / "calls.log"
        self.fake = base / "fakepy"
        self.fake.write_text(FAKE_PY_ANY)
        self.fake.chmod(0o755)
        text = (ROOT / "pipeline/run_benchmark_array.sh").read_text()
        hook = text[text.index(HOOK_START):text.index(HOOK_END)]
        block = text[text.index(RESOURCE_START):text.index(RESOURCE_END)]
        self.script = "score_or_publish_calls() { echo score >> \"$CALLS\"; }\n" + hook + block

    def tearDown(self):
        self.tmp.cleanup()

    def run_block(self):
        env = {"PATH": "/usr/bin:/bin", "PY": str(self.fake), "CALLS": str(self.calls),
               "OUTDIR": str(self.outdir), "RES_DIR": str(self.res),
               "VERSION_FILE": str(self.res / "s1.caller_version.json"),
               "TIME_FILE": str(self.time_file), "CONFIG": "c.toml", "CALLER": "c",
               "ADAPTER": str(self.adapter), "SAMPLE": "s1", "TE_NAME": "te",
               "COVERAGE": "10", "REPLICATE": "1", "TASK_ID": "0", "DATASET": "toy"}
        return subprocess.run(["bash", "-euo", "pipefail", "-c", self.script], env=env,
                              capture_output=True, text=True, cwd=self.tmp.name)

    def calls_log(self):
        return self.calls.read_text().split() if self.calls.is_file() else []

    def test_completed_sample_keeps_time_v_and_resource_row(self):
        (self.outdir / ".run_complete").write_text("done\n")
        self.time_file.write_text("old time-v\n")
        self.tsv.write_text("old row\n")
        r = self.run_block()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.time_file.read_text(), "old time-v\n")
        self.assertEqual(self.tsv.read_text(), "old row\n")
        self.assertIn("keeping existing resource rows", r.stdout)
        calls = self.calls_log()
        self.assertIn("ran", calls)          # adapter still runs (it skips itself)
        self.assertIn("score", calls)        # normalize/score unchanged
        self.assertNotIn("scoring/parse_time_v.py", calls)
        self.assertEqual(sorted(p.name for p in self.res.iterdir()),
                         ["s1.time-v.txt", "s1.tsv"])  # no leftover temp timing file

    def test_incomplete_sample_writes_time_v_and_resource_row(self):
        self.time_file.write_text("old time-v\n")
        self.tsv.write_text("old row\n")
        r = self.run_block()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Elapsed (wall clock)", self.time_file.read_text())
        self.assertEqual(self.tsv.read_text(), "fresh\n")
        calls = self.calls_log()
        self.assertIn("ran", calls)
        self.assertIn("scoring/parse_time_v.py", calls)


if __name__ == "__main__":
    unittest.main()
