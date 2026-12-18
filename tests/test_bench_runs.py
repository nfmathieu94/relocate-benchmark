import contextlib
import io
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import add_truthless_dataset, make_source  # noqa: E402

from bench import runs  # noqa: E402
from bench.bundle import save_bundle  # noqa: E402
from bench.cli import main  # noqa: E402
from bench.datasets import register_dataset  # noqa: E402
from bench.io import BenchError, gz_bytes  # noqa: E402
from bench.manifest import caller_params, params_sha256  # noqa: E402
from lib.config import load_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RUN = "2026-12-17-toy-run"
OTHER = "2026-12-18-other-run"
CREATED = "2026-12-17T00:00:00+00:00"


def fill_purpose(results, run_id, text="Test whether toycaller finds mPing insertions."):
    path = Path(results) / "runs" / run_id / "run.md"
    path.write_text(path.read_text().replace(runs.PURPOSE_TODO, text))


class RunsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src))
        register_dataset(self.cfg, "toy", self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def new(self, run_id=RUN, title="Toy run", fill=True):
        runs.new_run(self.results, run_id, title=title, created=CREATED)
        if fill:
            fill_purpose(self.results, run_id)

    def save(self, version="1.0", **kw):
        return save_bundle(cfg=self.cfg, dataset="toy", caller="toycaller",
                           results_root=self.results, source_root=self.src, version=version,
                           tier="full", dirty=False, benchmark_git_rev="f" * 40,
                           created=CREATED, repo_root=self.src, **kw)

    def toml(self, run_id=RUN):
        return tomllib.loads((self.results / "runs" / run_id / "run.toml").read_text())

    # 1. bench run new
    def test_new_creates_template_and_toml(self):
        self.new(fill=False)
        md = (self.results / "runs" / RUN / "run.md").read_text()
        for heading in ("## Why this run", "## How it differs from earlier runs",
                        "## What it should determine", "## Datasets and callers", "## Notes"):
            self.assertIn(heading, md)
        self.assertIn("# Toy run", md)
        self.assertIn(runs.PURPOSE_TODO, md)
        self.assertLess(md.index("## Why this run"), md.index(runs.PURPOSE_TODO))
        self.assertLess(md.index(runs.PURPOSE_TODO), md.index("## How it differs"))
        self.assertEqual(self.toml(), {"id": RUN, "title": "Toy run", "created": CREATED,
                                       "configs": [], "slurm_jobs": [], "bundles": [],
                                       "prunes": []})

    def test_new_refuses_bad_id(self):
        for bad in ("toy", "2026-12-17", "2026-12-17-Toy", "2026-12-17--x", "2026-12-17-a_b",
                    "../2026-12-17-x"):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(BenchError, "run id"):
                    runs.new_run(self.results, bad, title="t", created=CREATED)
        self.assertFalse((self.results / "runs").exists())

    def test_new_refuses_existing(self):
        self.new()
        with self.assertRaisesRegex(BenchError, "already exists"):
            self.new()
        self.assertIn("Test whether", (self.results / "runs" / RUN / "run.md").read_text())

    def test_title_round_trips_special_characters(self):
        title = 'RelocaTE3 "checkpoint" \\ 213a0df — ünïcode\ttab'
        self.new(title=title)
        self.assertEqual(self.toml()["title"], title)

    def test_title_must_be_nonempty(self):
        with self.assertRaisesRegex(BenchError, "title"):
            runs.new_run(self.results, RUN, title="  ", created=CREATED)

    # 2. add-job
    def test_add_job_appends(self):
        self.new()
        self.assertTrue(runs.add_job(self.results, RUN, "123456", note="mping array"))
        self.assertTrue(runs.add_job(self.results, RUN, "123457_4"))
        self.assertEqual(self.toml()["slurm_jobs"], [{"id": "123456", "note": "mping array"},
                                                     {"id": "123457_4", "note": ""}])

    def test_add_job_rerun_is_noop(self):
        self.new()
        runs.add_job(self.results, RUN, "123456", note="a")
        self.assertFalse(runs.add_job(self.results, RUN, "123456", note="b"))
        self.assertEqual(self.toml()["slurm_jobs"], [{"id": "123456", "note": "a"}])

    def test_add_job_refuses_bad_id_and_missing_run(self):
        self.new()
        with self.assertRaisesRegex(BenchError, "job id"):
            runs.add_job(self.results, RUN, "12x")
        with self.assertRaisesRegex(BenchError, "no run record"):
            runs.add_job(self.results, OTHER, "1")

    # 3. readiness for saving
    def test_require_ready_refuses_template_purpose(self):
        self.new(fill=False)
        with self.assertRaisesRegex(BenchError, "Why this run"):
            runs.require_ready(self.results, RUN)

    def test_require_ready_refuses_empty_purpose(self):
        self.new(fill=False)
        path = self.results / "runs" / RUN / "run.md"
        path.write_text(path.read_text().replace(runs.PURPOSE_TODO, "<!-- x -->\n"))
        with self.assertRaisesRegex(BenchError, "Why this run"):
            runs.require_ready(self.results, RUN)

    def test_require_ready_accepts_filled_purpose(self):
        self.new()
        runs.require_ready(self.results, RUN)
        self.assertEqual(runs.purpose(self.results, RUN),
                         "Test whether toycaller finds mPing insertions.")

    def test_require_ready_refuses_missing_run(self):
        with self.assertRaisesRegex(BenchError, "no run record.*bench run new"):
            runs.require_ready(self.results, RUN)

    # 4. save --run
    def test_save_with_run_records_and_links(self):
        self.new()
        bid = self.save(run_id=RUN, config_path="config/x.toml")
        m = json.loads((self.results / "bundles" / bid / "manifest.json").read_text())
        self.assertEqual(m["run_id"], RUN)
        self.assertNotIn("run_id", m["provenance"])
        self.assertEqual(self.toml()["bundles"], [bid])
        self.assertEqual(self.toml()["configs"], ["config/x.toml"])
        self.save(version="2.0", run_id=RUN, config_path="config/x.toml")
        self.assertEqual(self.toml()["bundles"], [bid, "toy/toycaller/2.0"])
        self.assertEqual(self.toml()["configs"], ["config/x.toml"])

    def test_save_refuses_unfilled_run(self):
        self.new(fill=False)
        with self.assertRaisesRegex(BenchError, "Why this run"):
            self.save(run_id=RUN)
        self.assertFalse((self.results / "bundles").exists())

    def test_save_refuses_missing_run(self):
        with self.assertRaisesRegex(BenchError, "no run record"):
            self.save(run_id=RUN)
        self.assertFalse((self.results / "bundles").exists())

    def test_dry_run_save_does_not_link(self):
        self.new()
        self.save(run_id=RUN, dry_run=True)
        self.assertEqual(self.toml()["bundles"], [])

    def test_run_toml_written_atomically(self):
        self.new()
        self.save(run_id=RUN)
        leftovers = [p.name for p in (self.results / "runs" / RUN).iterdir()
                     if p.name not in ("run.md", "run.toml")]
        self.assertEqual(leftovers, [])

    # 5. link
    def test_link_existing_bundles(self):
        self.new()
        a, b = self.save("1.0"), self.save("2.0")
        lines = runs.link_bundles(self.results, RUN, [a, b])
        self.assertEqual(lines, [f"linked {a}", f"linked {b}"])
        self.assertEqual(self.toml()["bundles"], [a, b])
        self.assertEqual(runs.link_bundles(self.results, RUN, [a]), [f"skip (listed) {a}"])
        self.assertEqual(self.toml()["bundles"], [a, b])

    def test_link_does_not_touch_bundles(self):
        self.new()
        a = self.save()
        before = (self.results / "bundles" / a / "manifest.json").read_bytes()
        runs.link_bundles(self.results, RUN, [a])
        self.assertEqual((self.results / "bundles" / a / "manifest.json").read_bytes(), before)

    def test_link_refuses_missing_bundle(self):
        self.new()
        with self.assertRaisesRegex(BenchError, "no bundle"):
            runs.link_bundles(self.results, RUN, ["toy/toycaller/9.9"])
        self.assertEqual(self.toml()["bundles"], [])

    def test_link_refuses_bundle_of_another_run(self):
        self.new()
        self.new(OTHER)
        a = self.save()
        runs.link_bundles(self.results, OTHER, [a])
        with self.assertRaisesRegex(BenchError, f"already listed in run {OTHER}"):
            runs.link_bundles(self.results, RUN, [a])

    def test_link_refuses_manifest_run_id_mismatch(self):
        self.new()
        self.new(OTHER)
        a = self.save(run_id=OTHER)
        with self.assertRaisesRegex(BenchError, "run_id"):
            runs.link_bundles(self.results, RUN, [a])

    def test_link_is_all_or_nothing(self):
        self.new()
        a = self.save()
        with self.assertRaises(BenchError):
            runs.link_bundles(self.results, RUN, [a, "toy/toycaller/9.9"])
        self.assertEqual(self.toml()["bundles"], [])

    # 6. check
    def test_check_passes(self):
        self.new()
        self.save(run_id=RUN)
        runs.link_bundles(self.results, RUN, [self.save("2.0")])  # no run_id: accepted
        self.assertEqual(runs.check_runs(self.results), [])

    def test_check_unlisted_bundle(self):
        self.save()
        self.assertEqual(runs.check_runs(self.results),
                         ["toy/toycaller/1.0 is not listed in any run record"])

    def test_check_bundle_listed_twice(self):
        self.new()
        self.new(OTHER)
        a = self.save()
        runs.link_bundles(self.results, RUN, [a])
        data = self.toml(OTHER)
        data["bundles"] = [a]
        runs.write_run_toml(self.results, OTHER, data)
        self.assertEqual(runs.check_runs(self.results),
                         [f"{a} is listed in more than one run record: {RUN}, {OTHER}"])

    def test_check_listed_bundle_missing(self):
        self.new()
        data = self.toml()
        data["bundles"] = ["toy/toycaller/9.9"]
        runs.write_run_toml(self.results, RUN, data)
        self.assertEqual(runs.check_runs(self.results),
                         [f"run {RUN} lists toy/toycaller/9.9, which does not exist"])

    def test_check_run_id_mismatch(self):
        self.new()
        self.new(OTHER)
        a = self.save(run_id=OTHER)
        for run_id in (OTHER, RUN):  # move the listing to the wrong run
            data = self.toml(run_id)
            data["bundles"] = [a] if run_id == RUN else []
            runs.write_run_toml(self.results, run_id, data)
        self.assertEqual(runs.check_runs(self.results),
                         [f"{a} has run_id {OTHER} but is listed in run {RUN}"])

    def test_check_toml_id_must_match_directory(self):
        self.new()
        data = self.toml()
        data["id"] = OTHER
        runs.write_run_toml(self.results, RUN, data)
        self.assertEqual(runs.check_runs(self.results),
                         [f"run {RUN}: run.toml id {OTHER!r} does not match its directory"])

    # 7. show
    def test_show(self):
        self.new()
        self.save(run_id=RUN, run_date="2026-12-01")
        lines = runs.show_run(self.results, RUN)
        text = "\n".join(lines)
        self.assertIn("Toy run", lines[0])
        self.assertIn("Test whether toycaller finds mPing insertions.", text)
        header = next(i for i, line in enumerate(lines) if line.startswith("dataset"))
        self.assertEqual(lines[header].split(), ["dataset", "caller", "version", "tier",
                                                 "dirty", "params", "samples", "run_date"])
        prov = json.loads((self.results / "bundles/toy/toycaller/1.0/manifest.json")
                          .read_text())["provenance"]
        self.assertEqual(lines[header + 2].split(),
                         ["toy", "toycaller", "1.0", "full", "false",
                          prov["params_sha256"][:12], "2", "2026-12-01"])

    def test_show_bundle_without_params_sha_or_run_date(self):
        self.new()
        bid = self.save()
        path = self.results / "bundles" / bid / "manifest.json"
        m = json.loads(path.read_text())
        sha = m["provenance"].pop("params_sha256")
        path.write_text(json.dumps(m))
        runs.link_bundles(self.results, RUN, [bid])
        row = runs.show_run(self.results, RUN)[-1].split()
        self.assertEqual(row[5], sha[:12])  # derived from the stored caller_config
        self.assertEqual(row[7], "-")

    # review fixes: locking, verified atomic writes, clearer checks
    def lock_path(self, run_id=RUN):
        return self.results / "runs" / run_id / ".run.lock"

    def test_held_lock_times_out_with_removal_hint(self):
        self.new()
        self.lock_path().write_text("pid 1 on otherhost at 2026-12-17T00:00:00+00:00\n")
        with mock.patch.object(runs, "LOCK_TIMEOUT", 0.3):
            with self.assertRaisesRegex(BenchError, "locked.*otherhost.*rm .*\\.run\\.lock"):
                runs.add_job(self.results, RUN, "1")
            a = self.save()
            with self.assertRaisesRegex(BenchError, "locked"):
                runs.link_bundles(self.results, RUN, [a])
        self.assertTrue(self.lock_path().exists())  # someone else's lock is never removed
        self.assertEqual(self.toml()["slurm_jobs"], [])
        self.assertEqual(self.toml()["bundles"], [])

    def test_lock_is_released_after_success_and_failure(self):
        self.new()
        runs.add_job(self.results, RUN, "1")
        self.assertFalse(self.lock_path().exists())
        with self.assertRaises(BenchError):
            runs.link_bundles(self.results, RUN, ["toy/toycaller/9.9"])
        self.assertFalse(self.lock_path().exists())

    def test_lock_taken_over_by_another_writer_is_left_with_warning(self):
        self.new()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with runs.run_lock(self.results, RUN):
                # e.g. someone removed our lock as stale and another writer took it
                self.lock_path().write_text("pid 2 on otherhost at 2026-12-17T00:00:00+00:00\n")
        self.assertEqual(self.lock_path().read_text(),
                         "pid 2 on otherhost at 2026-12-17T00:00:00+00:00\n")
        self.assertIn("WARNING", err.getvalue())
        self.assertIn("otherhost", err.getvalue())

    def test_lock_removed_by_someone_else_is_fine(self):
        self.new()
        with runs.run_lock(self.results, RUN):
            self.lock_path().unlink()
        self.assertFalse(self.lock_path().exists())

    def test_own_lock_is_removed(self):
        self.new()
        with runs.run_lock(self.results, RUN):
            self.assertIn(f"pid {__import__('os').getpid()} on", self.lock_path().read_text())
        self.assertFalse(self.lock_path().exists())

    def test_load_run_refuses_non_string_bundles_and_configs(self):
        self.new()
        clean = self.toml()
        for key, value in (("bundles", [1]), ("configs", [{"a": "b"}]), ("bundles", [["x"]])):
            with self.subTest(key=key, value=value):
                data = dict(clean)
                data[key] = value
                (self.results / "runs" / RUN / "run.toml").write_bytes(runs.toml_bytes(data))
                with self.assertRaisesRegex(BenchError, f"{key}.*string"):
                    runs.load_run(self.results, RUN)
                errors = runs.check_runs(self.results)  # reported, not a crash
                self.assertEqual(len(errors), 1)
                self.assertIn("string", errors[0])

    def test_load_run_refuses_malformed_slurm_jobs(self):
        self.new()
        clean = self.toml()
        for jobs in (["33246718"], [{"note": "x"}], [{"id": "abc"}], [{"id": 5}],
                     [{"id": "1", "note": 3}]):
            with self.subTest(jobs=jobs):
                data = dict(clean, slurm_jobs=jobs)
                (self.results / "runs" / RUN / "run.toml").write_bytes(runs.toml_bytes(data))
                with self.assertRaisesRegex(BenchError, "slurm_jobs"):
                    runs.load_run(self.results, RUN)
                self.assertEqual(len(runs.check_runs(self.results)), 1)

    def test_lock_timeout_names_running_commands(self):
        self.new()
        self.lock_path().write_text("pid 1 on otherhost at 2026-12-17T00:00:00+00:00\n")
        with mock.patch.object(runs, "LOCK_TIMEOUT", 0.1):
            with self.assertRaisesRegex(BenchError, "prune.*minutes"):
                runs.add_job(self.results, RUN, "1")

    def test_waits_for_a_lock_that_is_released(self):
        import threading
        self.new()
        self.lock_path().write_text("held")
        timer = threading.Timer(0.3, self.lock_path().unlink)
        timer.start()
        try:
            with mock.patch.object(runs, "LOCK_TIMEOUT", 5):
                self.assertTrue(runs.add_job(self.results, RUN, "1"))
        finally:
            timer.cancel()
        self.assertEqual(self.toml()["slurm_jobs"], [{"id": "1", "note": ""}])

    def test_concurrent_add_jobs_lose_nothing(self):
        from concurrent.futures import ThreadPoolExecutor
        self.new()
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: runs.add_job(self.results, RUN, str(i)), range(24)))
        self.assertEqual(sorted(int(j["id"]) for j in self.toml()["slurm_jobs"]),
                         list(range(24)))

    def test_round_trip_verification_refuses_bad_output(self):
        self.new()
        before = (self.results / "runs" / RUN / "run.toml").read_bytes()
        with mock.patch.object(runs, "toml_bytes", return_value=b'id = "x"\n'):
            with self.assertRaisesRegex(BenchError, "round trip"):
                runs.add_job(self.results, RUN, "1")
        self.assertEqual((self.results / "runs" / RUN / "run.toml").read_bytes(), before)
        self.assertEqual([p.name for p in (self.results / "runs" / RUN).iterdir()
                          if p.name.startswith(".")], [])

    def test_delete_character_round_trips(self):
        self.new(title="a\x7fb")
        self.assertEqual(self.toml()["title"], "a\x7fb")

    def write_raw_toml(self, text):
        (self.results / "runs" / RUN / "run.toml").write_text(text)

    RAW = ('id = "{id}"\ntitle = {title}\ncreated = {created}\nconfigs = []\n'
           'slurm_jobs = [{jobs}]\nbundles = []\nprunes = []\n')

    def test_toml_datetime_created_loaded_as_iso_string(self):
        self.new()
        for raw, want in (("2026-12-17T00:00:00Z", "2026-12-17T00:00:00+00:00"),
                          ("2026-12-17T08:30:00", "2026-12-17T08:30:00"),
                          ("2026-12-17", "2026-12-17")):
            self.write_raw_toml(self.RAW.format(id=RUN, title='"t"', created=raw, jobs=""))
            data = runs.load_run(self.results, RUN)
            self.assertEqual(data["created"], want)
        runs.add_job(self.results, RUN, "1")   # read-modify-write stores a string
        self.assertEqual(self.toml()["created"], "2026-12-17")

    def test_toml_date_elsewhere_refused(self):
        self.new()
        for title, jobs in (("2026-12-17", ""), ('"t"', '{id = "1", note = 2026-12-17}')):
            self.write_raw_toml(self.RAW.format(id=RUN, title=title, created=f'"{CREATED}"',
                                                jobs=jobs))
            with self.assertRaisesRegex(BenchError, "date/time"):
                runs.load_run(self.results, RUN)

    def test_prune_samples_written_on_one_line_and_round_trip(self):
        self.new()
        data = runs.load_run(self.results, RUN)
        data["prunes"].append({"date": CREATED, "samples": ["a/b/1/s1", "a/b/1/s2"],
                               "bytes_freed": 10, "files_removed": 2,
                               "failed": [{"sample": "a/b/1/s3", "reason": "x"}]})
        runs.write_run_toml(self.results, RUN, data)
        text = (self.results / "runs" / RUN / "run.toml").read_text()
        self.assertIn('samples = ["a/b/1/s1", "a/b/1/s2"]', text)
        line = next(x for x in text.splitlines() if "samples =" in x)
        self.assertIn("files_removed = 2", line)   # the whole entry is one line
        self.assertEqual(runs.load_run(self.results, RUN), data)

    def test_lone_surrogate_refused(self):
        self.new()
        with self.assertRaisesRegex(BenchError, "run.toml"):
            runs.add_job(self.results, RUN, "1", note="bad \ud800")
        self.assertEqual(self.toml()["slurm_jobs"], [])

    def test_check_duplicate_within_one_run(self):
        self.new()
        a = self.save()
        data = self.toml()
        data["bundles"] = [a, a]
        runs.write_run_toml(self.results, RUN, data)
        self.assertEqual(runs.check_runs(self.results), [f"run {RUN} lists {a} more than once"])

    def corrupt(self, bid):
        (self.results / "bundles" / bid / "manifest.json").write_text("{not json")

    def test_corrupt_manifest_is_a_bench_error(self):
        self.new()
        a = self.save()
        runs.link_bundles(self.results, RUN, [a])
        self.corrupt(a)
        with self.assertRaisesRegex(BenchError, "manifest.json.*not valid JSON"):
            runs.show_run(self.results, RUN)
        with self.assertRaisesRegex(BenchError, "not valid JSON"):
            self.save("2.0")  # check_params reads every bundle of the caller
        errors = runs.check_runs(self.results)
        self.assertEqual(len(errors), 1)
        self.assertIn("not valid JSON", errors[0])

    def test_show_rows_sorted_by_dataset_and_caller(self):
        self.new()
        self.cfg["callers"]["acaller"] = {"adapter": "callers/acaller"}
        import shutil
        shutil.copytree(self.src / "runs/toy/toycaller", self.src / "runs/toy/acaller")
        shutil.copytree(self.src / "callers/toycaller", self.src / "callers/acaller")
        b = self.save()
        a = save_bundle(cfg=self.cfg, dataset="toy", caller="acaller",
                        results_root=self.results, source_root=self.src, version="1.0",
                        tier="dev", benchmark_git_rev="f" * 40, created=CREATED,
                        repo_root=self.src)
        runs.link_bundles(self.results, RUN, [b, a])
        rows = [line.split()[1] for line in runs.show_run(self.results, RUN)[-2:]]
        self.assertEqual(rows, ["acaller", "toycaller"])

    # save --run: ownership checked before anything is written
    def test_save_refuses_bundle_listed_in_another_run_before_writing(self):
        self.new()
        self.new(OTHER)
        data = self.toml(OTHER)
        data["bundles"] = ["toy/toycaller/1.0"]  # a stale listing
        runs.write_run_toml(self.results, OTHER, data)
        with self.assertRaisesRegex(BenchError, f"already listed in run {OTHER}"):
            self.save(run_id=RUN)
        self.assertFalse((self.results / "bundles").exists())

    def test_save_refuses_unreadable_other_run_before_writing(self):
        self.new()
        self.new(OTHER)
        (self.results / "runs" / OTHER / "run.toml").write_text("id = [\n")
        with self.assertRaisesRegex(BenchError, "invalid TOML"):
            self.save(run_id=RUN)
        self.assertFalse((self.results / "bundles").exists())

    def test_save_link_failure_names_repair_command(self):
        import bench.bundle
        self.new()
        with mock.patch.object(bench.bundle, "link_bundles", side_effect=BenchError("boom")):
            with self.assertRaisesRegex(
                    BenchError, f"bundle toy/toycaller/1.0 saved but not listed; run: "
                    f"bench run link {RUN} toy/toycaller/1.0 --config config/x.toml"):
                self.save(run_id=RUN, config_path="config/x.toml")
        self.assertTrue((self.results / "bundles/toy/toycaller/1.0").is_dir())


class RepoBundlesTest(unittest.TestCase):
    """The committed bundles under results/: parameter hashes are stable."""

    def test_params_sha256_matches_recomputation(self):
        """A stored params_sha256 equals the hash of the normalized params recomputed from
        provenance.caller_config. Bundles without one (imported checkpoint bundles) were
        saved from configs that state every defaulted key, so for them normalizing must
        not change the hash: run show's fallback hash then equals the raw config hash.
        (A config that omits defaulted keys, e.g. ricetelib_lr/relocate3-longread-l8,
        has normalized != raw; that is why save stores the normalized hash.)"""
        manifests = sorted((ROOT / "results" / "bundles").glob("*/*/*/manifest.json"))
        self.assertGreaterEqual(len(manifests), 18)
        stored = unstored = 0
        for path in manifests:
            m = json.loads(path.read_text())
            block = m["provenance"]["caller_config"]
            raw = {k: v for k, v in block.items()
                   if k not in ("enabled", "repo", "label", "adapter", "adapter_type",
                                "version")}
            with self.subTest(bundle=m["bundle_id"]):
                normalized = params_sha256(caller_params(block, m["caller"]))
                if "params_sha256" in m["provenance"]:
                    stored += 1
                    self.assertEqual(m["provenance"]["params_sha256"], normalized)
                else:
                    unstored += 1
                    self.assertEqual(normalized, params_sha256(raw))
        self.assertGreaterEqual(unstored, 18)  # the imported checkpoint bundles
        self.assertGreaterEqual(stored, 1)     # ricetelib_lr/relocate3-longread-l8/1fa4314


class RunCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.cfg = str(make_source(self.src))
        self.results = str(Path(self.tmp.name) / "results")
        # keep lists are read from REPO_ROOT; the fixture source has callers/toycaller/keep.txt
        from bench import cli
        patcher = mock.patch.object(cli, "REPO_ROOT", self.src)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            code = main(["--results-root", self.results, *args])
        return code, out.getvalue(), err.getvalue()

    def test_mixed_truth_and_truthless_run(self):
        add_truthless_dataset(self.src)
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.assertEqual(self.run_cli("run", "new", RUN, "--title", "Mixed")[0], 0)
        fill_purpose(self.results, RUN)
        for d in ("toy", "toyreal"):
            self.assertEqual(self.run_cli("dataset-add", "--dataset", d, *common)[0], 0)
            code, _, err = self.run_cli("save", "--dataset", d, "--caller", "toycaller",
                                        "--version", "1.0", "--clean", "--run", RUN, *common)
            self.assertEqual(code, 0, err)
        code, out, err = self.run_cli("run", "show", RUN)
        self.assertEqual(code, 0, err)
        rows = [line.split() for line in out.splitlines()
                if line.startswith(("toy ", "toyreal "))]
        self.assertEqual([r[0] for r in rows], ["toy", "toyreal"])
        self.assertEqual(rows[0][5], rows[1][5])  # one params hash per caller name
        self.assertEqual(self.run_cli("check")[0], 0)
        code, out, err = self.run_cli("rescore", "--check")
        self.assertEqual(code, 0, err)
        self.assertIn("no scores (truthless dataset) toyreal/toycaller/1.0", out)

    def test_lifecycle(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.assertEqual(self.run_cli("run", "new", RUN, "--title", "Toy run")[0], 0)
        save = ["save", "--dataset", "toy", "--caller", "toycaller", "--version", "1.0",
                "--clean", "--run", RUN, *common]
        self.assertEqual(self.run_cli("dataset-add", "--dataset", "toy", *common)[0], 0)
        code, _, err = self.run_cli(*save)
        self.assertEqual(code, 1)
        self.assertIn("Why this run", err)
        fill_purpose(self.results, RUN)
        code, _, err = self.run_cli(*save)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.run_cli("run", "add-job", RUN, "4242", "--note", "array")[0], 0)
        code, out, err = self.run_cli("run", "show", RUN)
        self.assertEqual(code, 0, err)
        self.assertIn("toycaller", out)
        self.assertIn("4242", out)
        code, out, err = self.run_cli("check")
        self.assertEqual(code, 0, err)
        toml = tomllib.loads((Path(self.results) / "runs" / RUN / "run.toml").read_text())
        self.assertEqual(toml["configs"], [self.cfg])
        self.assertEqual(toml["slurm_jobs"], [{"id": "4242", "note": "array"}])

    def test_save_requires_run(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            main(["save", "--dataset", "toy", "--caller", "toycaller", "--version", "1"])

    def test_link_and_check_failures(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.run_cli("run", "new", RUN, "--title", "Toy run")
        fill_purpose(self.results, RUN)
        cfg = load_config(self.cfg)
        bid = save_bundle(cfg=cfg, dataset="toy", caller="toycaller", results_root=self.results,
                          source_root=self.src, version="1.0", dirty=False,
                          benchmark_git_rev="f" * 40, created=CREATED, repo_root=self.src)
        code, _, err = self.run_cli("check")
        self.assertEqual(code, 1)
        self.assertIn(f"{bid} is not listed in any run record", err)
        code, out, err = self.run_cli("run", "link", RUN, bid)
        self.assertEqual(code, 0, err)
        self.assertIn(f"linked {bid}", out)
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_link_records_config(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.run_cli("dataset-add", "--dataset", "toy", *common)
        self.run_cli("run", "new", RUN, "--title", "Toy run")
        bid = save_bundle(cfg=load_config(self.cfg), dataset="toy", caller="toycaller",
                          results_root=self.results, source_root=self.src, version="1.0",
                          dirty=False, benchmark_git_rev="f" * 40, created=CREATED,
                          repo_root=self.src)
        code, _, err = self.run_cli("run", "link", RUN, bid, "--config", "config/x.toml")
        self.assertEqual(code, 0, err)
        toml = tomllib.loads((Path(self.results) / "runs" / RUN / "run.toml").read_text())
        self.assertEqual(toml["configs"], ["config/x.toml"])

    def test_new_refuses_existing(self):
        self.run_cli("run", "new", RUN, "--title", "t")
        code, _, err = self.run_cli("run", "new", RUN, "--title", "t")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)


class TruthlessCheckTest(unittest.TestCase):
    """bench check on truthless bundles: no scores/, truthless dataset, intact files."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        make_source(self.src)
        self.cfg = load_config(add_truthless_dataset(self.src))
        for d in ("toy", "toyreal"):
            register_dataset(self.cfg, d, self.results, self.src)
        runs.new_run(self.results, RUN, title="Mixed", created=CREATED)
        fill_purpose(self.results, RUN)
        for d in ("toy", "toyreal"):
            save_bundle(cfg=self.cfg, dataset=d, caller="toycaller",
                        results_root=self.results, source_root=self.src, version="1.0",
                        tier="full", dirty=False, benchmark_git_rev="f" * 40,
                        created=CREATED, repo_root=self.src, run_id=RUN)
        self.bdir = self.results / "bundles/toyreal/toycaller/1.0"

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self, **changes):
        path = self.bdir / "manifest.json"
        m = json.loads(path.read_text())
        m.update(changes)
        path.write_text(json.dumps(m))

    def errors(self):
        return "\n".join(runs.check_runs(self.results))

    def test_mixed_run_is_consistent(self):
        self.assertEqual(runs.check_runs(self.results), [])

    def test_truthless_bundle_with_scores_is_an_error(self):
        (self.bdir / "scores").mkdir()
        (self.bdir / "scores/precision.tsv").write_text("x\n")
        self.assertIn("toyreal/toycaller/1.0: a truthless bundle has no scores/",
                      self.errors())

    def test_truthless_bundle_of_truth_dataset_is_an_error(self):
        meta = self.results / "datasets/toyreal/dataset.json"
        m = json.loads(meta.read_text())
        meta.write_text(json.dumps({**m, "truth": True}))
        self.assertIn("is truthless but dataset toyreal is not", self.errors())

    def test_truthless_bundle_of_unregistered_dataset_is_an_error(self):
        (self.results / "datasets/toyreal/dataset.json").unlink()
        self.assertIn("dataset 'toyreal' is not registered", self.errors())

    def test_truth_bundle_of_truthless_dataset_is_an_error(self):
        m = json.loads((self.bdir / "manifest.json").read_text())
        del m["truthless"]
        m["truth_sha256"] = {s: "a" * 64 for s in m["samples"]}
        (self.bdir / "manifest.json").write_text(json.dumps(m))
        self.assertIn("dataset toyreal is truthless but the bundle is not", self.errors())

    def test_invalid_truthless_manifest_is_an_error(self):
        self.manifest(truth_sha256={"LINE_A": "a" * 64, "LINE_B": "b" * 64})
        self.assertIn("truth_sha256 must be empty for a truthless bundle", self.errors())

    def test_truthless_calls_checksum_is_checked(self):
        (self.bdir / "calls/LINE_A.tsv.gz").write_bytes(gz_bytes(b"tampered\n"))
        self.assertIn("calls/LINE_A.tsv.gz fails calls_sha256", self.errors())

    def test_truthless_samples_must_equal_registered(self):
        samples = self.results / "datasets/toyreal/samples.tsv"
        samples.write_text(samples.read_text() + "LINE_C\t0\t1\tillumina\tshort\n")
        self.assertIn("samples differ from registered dataset toyreal", self.errors())

    def test_truthless_corrupt_calls_gz_is_an_error(self):
        (self.bdir / "calls/LINE_A.tsv.gz").write_bytes(b"not gzip")
        self.assertIn("calls/LINE_A.tsv.gz is unreadable", self.errors())

    def test_truthless_truncated_calls_gz_is_an_error(self):
        path = self.bdir / "calls/LINE_A.tsv.gz"
        path.write_bytes(path.read_bytes()[:-12])
        self.assertIn("calls/LINE_A.tsv.gz is unreadable", self.errors())

    def test_truthless_symlinked_calls_is_an_error(self):
        path = self.bdir / "calls/LINE_A.tsv.gz"
        target = self.bdir.parent / "LINE_A.tsv.gz"
        path.rename(target)
        path.symlink_to(target)
        self.assertIn("calls/LINE_A.tsv.gz fails calls_sha256 (or is missing", self.errors())

    def test_truthless_time_v_integrity_is_checked(self):
        self.manifest(provenance={**json.loads((self.bdir / "manifest.json").read_text())
                                  ["provenance"], "time_v_sha256": {"LINE_A": "a" * 64}})
        self.assertIn("resources/time-v/LINE_A.txt.gz is missing", self.errors())


if __name__ == "__main__":
    unittest.main()
