# Leaderboard Phase 1: Results Store — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Save every finished benchmark run as an immutable, re-scorable result bundle under `results/`, and import the existing checkpoint-213a0df results (RelocaTE2 + five RelocaTE3 aligner variants × three datasets).

**Architecture:** New stdlib-only package `bench/` with a `python -m bench` CLI (`dataset-add`, `save`, `rescore`, `import-legacy`). Bundles store normalized calls + resources + manifest; scores are derived by calling the existing `scoring/score_calls.score` and `scoring/combine_reports._combine_*` so there is exactly one scoring implementation. Dataset truth is registered once per dataset (deduplicated by sha256) so CI can rescore without the cluster.

**Tech Stack:** Python 3.12 stdlib (`csv`, `gzip`, `hashlib`, `json`, `tomllib`), `unittest`, pixi env `env/benchmark`, ruff.

**Design:** `docs/plans/2026-12-17-leaderboard-design.md` (sections 1, 2, 5).

**Worktree:** `../relocate-benchmark-leaderboard` on branch `feat/leaderboard`. All paths below are relative to it. Gitignored run data (`runs/`, `truth/*/`, `reports/**/resources/`) exists only in the main checkout `../relocate-benchmark`, so commands that read run data pass `--source-root ../relocate-benchmark`.

**Amendments (2026-12-17, after review of Tasks 1-4):** `compute_scores(results_root, bundle_dir)`, `scoring_version()` and `rescore(results_root, check=False)` take no `repo_root` (scoring_version hashes the imported scoring modules). `save_bundle` has no `repo_root` parameter. `validate_manifest` requires 64-hex checksums and safe sample names. Dataset registration requires `[scoring].match_window`. Code below is updated accordingly.

**Conventions:**
- Test command (from worktree root): `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest <module> -v`
- Lint: `ruff check bench pipeline/write_caller_version.py tests/test_bench_*.py`
- All user-facing refusals raise `bench.io.BenchError`; the CLI prints `ERROR: …` and exits 1.
- Never overwrite: bundles and dataset registrations refuse to change existing content.

---

### Task 0: Environment and baseline

**Step 1: Install the frozen benchmark env in the worktree** (compute node, not login node)

Run: `pixi install --frozen --manifest-path env/benchmark/pixi.toml`
Expected: completes; creates `env/benchmark/.pixi/` (gitignored).

**Step 2: Record the baseline test result**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests 2>&1 | tail -5`
Expected: note the `Ran N tests` / `OK` or failure count. Any pre-existing failures are recorded in the phase note (Task 12), not fixed here.

---

### Task 1: Deterministic file helpers (`bench/io.py`)

**Files:**
- Create: `bench/__init__.py` (empty), `bench/io.py`
- Test: `tests/test_bench_io.py`

**Step 1: Write the failing test**

```python
# tests/test_bench_io.py
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench.io import (BenchError, gz_bytes, parse_tsv, read_content,
                      sha256_bytes, staged_dir, tsv_bytes)


class GzTest(unittest.TestCase):
    def test_gzip_is_deterministic_and_round_trips(self):
        data = b"a\tb\n1\t2\n"
        self.assertEqual(gz_bytes(data), gz_bytes(data))
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.tsv.gz"
            p.write_bytes(gz_bytes(data))
            self.assertEqual(read_content(p), data)

    def test_read_content_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.tsv"
            p.write_bytes(b"hi")
            self.assertEqual(read_content(p), b"hi")

    def test_sha256(self):
        self.assertEqual(sha256_bytes(b"")[:8], "e3b0c442")


class TsvTest(unittest.TestCase):
    def test_round_trip(self):
        data = tsv_bytes(["a", "b"], [{"a": "1", "b": "2", "extra": "x"}])
        self.assertEqual(data, b"a\tb\n1\t2\n")
        self.assertEqual(parse_tsv(data), (["a", "b"], [{"a": "1", "b": "2"}]))


class StagedDirTest(unittest.TestCase):
    def test_success_moves_into_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with staged_dir(final) as work:
                (work / "f").write_text("x")
            self.assertEqual((final / "f").read_text(), "x")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["out"])

    def test_failure_leaves_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            with self.assertRaises(RuntimeError):
                with staged_dir(final) as work:
                    (work / "f").write_text("x")
                    raise RuntimeError("boom")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_refuses_existing(self):
        with tempfile.TemporaryDirectory() as tmp:
            final = Path(tmp) / "out"
            final.mkdir()
            with self.assertRaises(BenchError):
                with staged_dir(final):
                    pass


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_io -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench'`.

**Step 3: Implement**

```python
# bench/io.py
"""Deterministic file helpers shared by the result-bundle commands."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path


class BenchError(Exception):
    """A user-facing refusal: bad input, unsafe overwrite or incomplete run."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def gz_bytes(data: bytes) -> bytes:
    """Gzip with no name and mtime 0, so equal input gives identical bytes."""
    return gzip.compress(data, compresslevel=9, mtime=0)


def read_content(path) -> bytes:
    """Return a file's uncompressed bytes; *.gz files are decompressed."""
    path = Path(path)
    data = path.read_bytes()
    return gzip.decompress(data) if path.suffix == ".gz" else data


def parse_tsv(data: bytes) -> tuple[list[str], list[dict]]:
    reader = csv.DictReader(io.StringIO(data.decode()), delimiter="\t")
    rows = list(reader)
    return list(reader.fieldnames or []), rows


def tsv_bytes(fields: list[str], rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fields, delimiter="\t",
                            extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


def json_bytes(obj) -> bytes:
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


def write_files(directory, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        path = Path(directory) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


@contextmanager
def staged_dir(final):
    """Build a directory in a hidden sibling, then rename it into place.

    Refuses an existing target; on any error the partial directory is removed,
    so a target either exists complete or not at all.
    """
    final = Path(final)
    if final.exists():
        raise BenchError(f"refusing to overwrite existing {final}")
    final.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".{final.name}.tmp-", dir=final.parent))
    try:
        yield tmp
        os.rename(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_io -v`
Expected: 7 tests OK.

**Step 5: Commit**

```bash
git add bench/__init__.py bench/io.py tests/test_bench_io.py
git commit -m "feat(bench): deterministic file helpers for result bundles"
```

---

### Task 2: Manifest identity and validation (`bench/manifest.py`)

**Files:**
- Create: `bench/manifest.py`
- Test: `tests/test_bench_manifest.py`

**Step 1: Write the failing test**

```python
# tests/test_bench_manifest.py
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bench.io import BenchError
from bench.manifest import SCHEMA_VERSION, bundle_id, validate_manifest


def good():
    return {
        "schema_version": SCHEMA_VERSION, "bundle_id": "toy/relocate3/abc1234",
        "dataset": "toy", "caller": "relocate3", "version": "abc1234",
        "tier": "full", "dirty": False, "caller_git_rev": "abc1234ffff",
        "benchmark_git_rev": "0" * 40, "samples": ["s1", "s2"],
        "truth_sha256": {"s1": "a", "s2": "b"}, "calls_sha256": {"s1": "c", "s2": "d"},
        "created": "2026-12-17T00:00:00+00:00", "provenance": {}, "notes": "",
    }


class BundleIdTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(bundle_id("ricetelib", "relocate2", "2.0.1"), "ricetelib/relocate2/2.0.1")
        self.assertEqual(bundle_id("d", "c", "v0.3.0+abc1234-dirty"), "d/c/v0.3.0+abc1234-dirty")

    def test_rejects_slashes_and_empty(self):
        for args in (("a/b", "c", "v"), ("a", "", "v"), ("a", "c", "../x")):
            with self.assertRaises(BenchError):
                bundle_id(*args)


class ValidateTest(unittest.TestCase):
    def test_good_manifest_has_no_errors(self):
        self.assertEqual(validate_manifest(good()), [])

    def test_missing_field(self):
        m = good(); del m["tier"]
        self.assertIn("missing field: tier", validate_manifest(m))

    def test_bad_tier(self):
        m = good(); m["tier"] = "gold"
        self.assertTrue(any("tier" in e for e in validate_manifest(m)))

    def test_dirty_suffix_must_match(self):
        m = good(); m["dirty"] = True
        self.assertTrue(any("-dirty" in e for e in validate_manifest(m)))

    def test_bundle_id_must_match_parts(self):
        m = good(); m["bundle_id"] = "toy/relocate3/other"
        self.assertTrue(any("bundle_id" in e for e in validate_manifest(m)))

    def test_checksums_must_cover_samples(self):
        m = good(); m["calls_sha256"] = {"s1": "c"}
        self.assertTrue(any("calls_sha256" in e for e in validate_manifest(m)))


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_manifest -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.manifest'`.

**Step 3: Implement**

```python
# bench/manifest.py
"""Result-bundle manifest: identity, provenance and checksums (immutable)."""
from __future__ import annotations

import re

from bench.io import BenchError

SCHEMA_VERSION = 1
TIERS = ("full", "dev", "legacy")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_FIELDS = {
    "schema_version": int, "bundle_id": str, "dataset": str, "caller": str,
    "version": str, "tier": str, "dirty": bool,
    "caller_git_rev": (str, type(None)), "benchmark_git_rev": str,
    "samples": list, "truth_sha256": dict, "calls_sha256": dict,
    "created": str, "provenance": dict, "notes": str,
}


def bundle_id(dataset: str, caller: str, version: str) -> str:
    for label, value, pattern in (("dataset", dataset, _NAME),
                                  ("caller", caller, _NAME),
                                  ("version", version, _VERSION)):
        if not pattern.match(value or ""):
            raise BenchError(f"invalid {label} name: {value!r}")
    return f"{dataset}/{caller}/{version}"


def validate_manifest(m: dict) -> list[str]:
    errors = []
    for key, kind in _FIELDS.items():
        if key not in m:
            errors.append(f"missing field: {key}")
        elif not isinstance(m[key], kind):
            errors.append(f"wrong type for {key}: {type(m[key]).__name__}")
    if errors:
        return errors
    if m["schema_version"] != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version {m['schema_version']}")
    if m["tier"] not in TIERS:
        errors.append(f"tier must be one of {TIERS}, not {m['tier']!r}")
    try:
        expected = bundle_id(m["dataset"], m["caller"], m["version"])
    except BenchError as exc:
        errors.append(str(exc))
    else:
        if m["bundle_id"] != expected:
            errors.append(f"bundle_id {m['bundle_id']!r} != {expected!r}")
    if m["dirty"] != m["version"].endswith("-dirty"):
        errors.append("version must end with '-dirty' exactly when dirty is true")
    samples = m["samples"]
    if not samples or samples != sorted(set(samples)):
        errors.append("samples must be a non-empty, sorted, unique list")
    for key in ("truth_sha256", "calls_sha256"):
        if sorted(m[key]) != sorted(samples):
            errors.append(f"{key} keys must equal samples")
    return errors
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_manifest -v`
Expected: 8 tests OK.

**Step 5: Commit**

```bash
git add bench/manifest.py tests/test_bench_manifest.py
git commit -m "feat(bench): bundle manifest identity and validation"
```

---

### Task 3: Shared test fixture + dataset registration (`bench/datasets.py`)

A registered dataset is `results/datasets/<d>/{dataset.json, samples.tsv, truth_index.tsv, truth/<sha16>.tsv.gz}`. Scoring parameters (`match_window`, `coordinate_policy`) come from the config used to register and are fixed per dataset, so every bundle on a dataset is scored the same way.

**Files:**
- Create: `tests/bench_fixtures.py`, `bench/datasets.py`
- Test: `tests/test_bench_datasets.py`

**Step 1: Write the fixture and the failing test**

```python
# tests/bench_fixtures.py
"""A tiny on-disk benchmark source tree (config, truth, run, resources)."""
from pathlib import Path

TRUTH_FIELDS = ["event_id", "chrom", "position", "te_family", "te_class", "te_order",
                "te_superfamily", "te_group", "biological_class", "cellular_fraction",
                "expected_vaf", "strand", "tsd", "tsd_length"]
TRUTH_ROWS = [
    ["E1", "Chr1", "1000", "mPing", "Class_II", "TIR", "PIF_Harbinger", "PIF_Harbinger",
     "homozygous", "1.0", "1.0", "+", "TTA", "3"],
    ["E2", "Chr1", "5000", "mPing", "Class_II", "TIR", "PIF_Harbinger", "PIF_Harbinger",
     "heterozygous", "1.0", "0.5", "+", "TAA", "3"],
]
CALL_FIELDS = ["chrom", "position", "te_family", "tsd", "strand", "status", "caller", "sample"]
SAMPLES = (("cov5x_rep1", "5", "1"), ("cov5x_rep2", "5", "2"))
CONFIG_TOML = """
[datasets.toy]
label = "Toy"
te_name = "mPing"
panel_root = "/nonexistent/panel"

[run]
work_root = "runs"
report_root = "reports"
truth_root = "truth"

[scoring]
match_window = 10
coordinate_policy = "tsd-interval"

[callers.toycaller]
adapter = "callers/toycaller"
"""


def write_tsv(path, header, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\t".join(header) + "\n" + "".join("\t".join(r) + "\n" for r in rows))


def make_source(root, *, caller="toycaller", calls=True, resources=True):
    """Create the source tree under root; return the config path."""
    root = Path(root)
    cfg = root / "benchmark.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(CONFIG_TOML)
    write_tsv(root / "truth/toy/samples.tsv", ["sample", "coverage", "replicate", "r1", "r2"],
              [[s, c, r, f"reads/{s}/R1.fq.gz", f"reads/{s}/R2.fq.gz"] for s, c, r in SAMPLES])
    for s, c, r in SAMPLES:
        write_tsv(root / f"truth/toy/per_sample/{s}.tsv", TRUTH_FIELDS, TRUTH_ROWS)
        if calls:
            write_tsv(root / f"runs/toy/{caller}/{s}/calls.normalized.tsv", CALL_FIELDS, [
                ["Chr1", "1000", "mPing", "TTA", "+", "homozygous", caller, s],
                ["Chr1", "9000", "mPing", "TTA", "+", "homozygous", caller, s]])
        if resources:
            write_tsv(root / f"reports/datasets/toy/resources/{caller}/{s}.tsv",
                      ["caller", "sample", "coverage", "replicate", "wall_seconds", "max_rss_kb"],
                      [[caller, s, c, r, "12.5", "1000"]])
    return cfg
```

```python
# tests/test_bench_datasets.py
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.datasets import load_dataset, register_dataset, truth_bytes
from bench.io import BenchError
from lib.config import load_config


class RegisterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src))

    def tearDown(self):
        self.tmp.cleanup()

    def test_register_writes_truth_samples_and_scoring(self):
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "registered")
        root = self.results / "datasets/toy"
        meta = json.loads((root / "dataset.json").read_text())
        self.assertEqual(meta["scoring"], {"match_window": 10, "coordinate_policy": "tsd-interval"})
        self.assertIsNone(meta["doi"])
        # identical per-sample truth is stored once
        self.assertEqual(len(list((root / "truth").iterdir())), 1)
        # read paths are dropped from samples.tsv
        self.assertEqual((root / "samples.tsv").read_text().splitlines()[0], "sample\tcoverage\treplicate")

    def test_reregister_identical_is_unchanged(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "unchanged")

    def test_reregister_with_hand_edited_doi_is_unchanged(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        p = self.results / "datasets/toy/dataset.json"
        meta = json.loads(p.read_text()); meta["doi"] = "10.5281/zenodo.1"
        p.write_text(json.dumps(meta))
        self.assertEqual(register_dataset(self.cfg, "toy", self.results, self.src), "unchanged")

    def test_reregister_with_different_scoring_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        self.cfg["scoring"]["coordinate_policy"] = "legacy"
        with self.assertRaisesRegex(BenchError, "scoring"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_reregister_with_changed_truth_refuses(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        p = self.src / "truth/toy/per_sample/cov5x_rep1.tsv"
        p.write_text(p.read_text() + "E3\tChr2\t1\tmPing\t\t\t\t\thomozygous\t1.0\t1.0\t+\tTTA\t3\n")
        with self.assertRaisesRegex(BenchError, "different"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_missing_truth_refuses(self):
        (self.src / "truth/toy/per_sample/cov5x_rep2.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "per-sample truth"):
            register_dataset(self.cfg, "toy", self.results, self.src)

    def test_load_and_truth_bytes(self):
        register_dataset(self.cfg, "toy", self.results, self.src)
        ds = load_dataset(self.results, "toy")
        self.assertEqual(sorted(ds["truth"]), ["cov5x_rep1", "cov5x_rep2"])
        self.assertEqual(truth_bytes(ds, "cov5x_rep1"),
                         (self.src / "truth/toy/per_sample/cov5x_rep1.tsv").read_bytes())

    def test_load_unregistered_refuses(self):
        with self.assertRaisesRegex(BenchError, "dataset-add"):
            load_dataset(self.results, "toy")


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_datasets -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.datasets'`.

**Step 3: Implement**

```python
# bench/datasets.py
"""Register a dataset's truth and sample metadata under results/datasets/<d>/."""
from __future__ import annotations

import json
from pathlib import Path

from bench.io import (BenchError, gz_bytes, json_bytes, parse_tsv, read_content,
                      sha256_bytes, staged_dir, tsv_bytes, write_files)
from scoring.combine_reports import SAMPLE_META_FIELDS


def build_dataset_files(cfg: dict, dataset: str, source_root=".") -> dict[str, bytes]:
    """Return the registration files for one dataset, read from the source tree."""
    ds = cfg.get("datasets", {}).get(dataset)
    if ds is None:
        raise BenchError(f"dataset {dataset!r} is not in the config")
    if not ds.get("truth", True):
        raise BenchError(f"dataset {dataset!r} has truth = false; "
                         "truthless datasets are not supported by bundles yet")
    truth_dir = Path(source_root) / cfg["run"]["truth_root"] / dataset
    samples_path = truth_dir / "samples.tsv"
    if not samples_path.is_file():
        raise BenchError(f"missing exported truth manifest: {samples_path}")
    fields, rows = parse_tsv(samples_path.read_bytes())
    rows.sort(key=lambda r: r["sample"])
    keep = ["sample"] + [f for f in SAMPLE_META_FIELDS if f in fields]
    files: dict[str, bytes] = {}
    index = []
    for row in rows:
        path = truth_dir / "per_sample" / f"{row['sample']}.tsv"
        if not path.is_file():
            raise BenchError(f"missing per-sample truth: {path}")
        data = path.read_bytes()
        digest = sha256_bytes(data)
        files[f"truth/{digest[:16]}.tsv.gz"] = gz_bytes(data)
        index.append({"sample": row["sample"], "truth_sha256": digest})
    scoring = cfg.get("scoring", {})
    files["samples.tsv"] = tsv_bytes(keep, rows)
    files["truth_index.tsv"] = tsv_bytes(["sample", "truth_sha256"], index)
    files["dataset.json"] = json_bytes({
        "dataset": dataset,
        "label": ds.get("label", dataset),
        "te_name": ds.get("te_name", ""),
        "read_type": ds.get("read_type", "short"),
        "truth": True,
        "scoring": {"match_window": int(scoring.get("match_window", 10)),
                    "coordinate_policy": scoring.get("coordinate_policy", "legacy")},
        "source_panel_root": ds.get("panel_root", ""),
        "description": "",
        "doi": None,
    })
    return files


def register_dataset(cfg: dict, dataset: str, results_root, source_root=".") -> str:
    """Register a dataset; return 'registered' or 'unchanged'. Refuses changes."""
    files = build_dataset_files(cfg, dataset, source_root)
    target = Path(results_root) / "datasets" / dataset
    if target.exists():
        _check_same(target, files, dataset)
        return "unchanged"
    with staged_dir(target) as tmp:
        write_files(tmp, files)
    return "registered"


def _check_same(target: Path, files: dict[str, bytes], dataset: str) -> None:
    for name, data in files.items():
        path = target / name
        if name == "dataset.json":
            # description/doi/label are hand-curated after registration;
            # only the scoring parameters must never change.
            old = json.loads(path.read_text()).get("scoring") if path.is_file() else None
            new = json.loads(data)["scoring"]
            if old != new:
                raise BenchError(f"dataset {dataset!r} is registered with scoring {old}; "
                                 f"this config has {new}")
        elif not path.is_file() or path.read_bytes() != data:
            raise BenchError(f"dataset {dataset!r} is registered with a different "
                             f"{name}; refusing to change it")


def load_dataset(results_root, dataset: str) -> dict:
    root = Path(results_root) / "datasets" / dataset
    if not (root / "dataset.json").is_file():
        raise BenchError(f"dataset {dataset!r} is not registered; "
                         f"run: bench dataset-add --dataset {dataset}")
    _, index = parse_tsv((root / "truth_index.tsv").read_bytes())
    return {"root": root,
            "meta": json.loads((root / "dataset.json").read_text()),
            "truth": {r["sample"]: r["truth_sha256"] for r in index}}


def truth_bytes(ds: dict, sample: str) -> bytes:
    digest = ds["truth"][sample]
    data = read_content(ds["root"] / "truth" / f"{digest[:16]}.tsv.gz")
    if sha256_bytes(data) != digest:
        raise BenchError(f"stored truth for {sample} fails its checksum")
    return data
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_datasets -v`
Expected: 8 tests OK.

**Step 5: Commit**

```bash
git add bench/datasets.py tests/bench_fixtures.py tests/test_bench_datasets.py
git commit -m "feat(bench): register dataset truth and scoring parameters"
```

---

### Task 4: Score one bundle from stored calls (`bench/rescore.py: compute_scores`)

Reuses the pipeline's own code: `scoring.score_calls.score` per sample, then `scoring.combine_reports._combine_correctness/_combine_precision` to join coverage/replicate exactly as `pipeline/aggregate.sh` does. No second scoring implementation.

**Files:**
- Create: `bench/rescore.py`
- Test: `tests/test_bench_rescore.py`

**Step 1: Write the failing test** (builds a bundle directory by hand; `save` comes in Task 5)

```python
# tests/test_bench_rescore.py
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.datasets import load_dataset, register_dataset
from bench.io import BenchError, gz_bytes, json_bytes, parse_tsv, sha256_bytes
from bench.rescore import compute_scores, scoring_version
from lib.config import load_config

ROOT = Path(__file__).resolve().parents[1]


def hand_bundle(results, src, caller="toycaller"):
    ds = load_dataset(results, "toy")
    bdir = results / "bundles/toy" / caller / "1.0"
    calls = {}
    for s in sorted(ds["truth"]):
        data = (src / f"runs/toy/{caller}/{s}/calls.normalized.tsv").read_bytes()
        calls[s] = sha256_bytes(data)
        (bdir / "calls").mkdir(parents=True, exist_ok=True)
        (bdir / "calls" / f"{s}.tsv.gz").write_bytes(gz_bytes(data))
    (bdir / "manifest.json").write_bytes(json_bytes({
        "bundle_id": f"toy/{caller}/1.0", "dataset": "toy", "caller": caller,
        "samples": sorted(ds["truth"]), "truth_sha256": dict(ds["truth"]),
        "calls_sha256": calls}))
    return bdir


class ComputeScoresTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        register_dataset(load_config(make_source(self.src)), "toy", self.results, self.src)
        self.bdir = hand_bundle(self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def test_scores_match_expected_metrics(self):
        out = compute_scores(self.results, self.bdir, ROOT)
        self.assertEqual(sorted(out), ["correctness.tsv", "precision.tsv", "scoring.json"])
        _, prec = parse_tsv(out["precision.tsv"])
        self.assertEqual([(r["sample"], r["coverage"], r["overall_precision"]) for r in prec],
                         [("cov5x_rep1", "5", "0.5"), ("cov5x_rep2", "5", "0.5")])
        _, corr = parse_tsv(out["correctness.tsv"])
        recall = {(r["sample"], r["biological_class"]): r["detection_recall"] for r in corr}
        self.assertEqual(recall[("cov5x_rep1", "homozygous")], "1.0")
        self.assertEqual(recall[("cov5x_rep1", "heterozygous")], "0.0")
        meta = json.loads(out["scoring.json"])
        self.assertEqual(meta["coordinate_policy"], "tsd-interval")
        self.assertEqual(meta["scoring_version"], scoring_version(ROOT))

    def test_deterministic(self):
        self.assertEqual(compute_scores(self.results, self.bdir, ROOT),
                         compute_scores(self.results, self.bdir, ROOT))

    def test_tampered_calls_refuse(self):
        (self.bdir / "calls/cov5x_rep1.tsv.gz").write_bytes(gz_bytes(b"chrom\n"))
        with self.assertRaisesRegex(BenchError, "checksum"):
            compute_scores(self.results, self.bdir, ROOT)


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_rescore -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.rescore'`.

**Step 3: Implement**

```python
# bench/rescore.py
"""Score result bundles from their stored calls using the pipeline's scoring code."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from bench.datasets import load_dataset, truth_bytes
from bench.io import BenchError, json_bytes, read_content, sha256_bytes, write_files
from scoring import combine_reports, score_calls

# Any change to these files changes scoring_version (recorded in scores/scoring.json).
SCORING_FILES = ("scoring/score_calls.py", "scoring/combine_reports.py")
SCORE_FILES = ("correctness.tsv", "precision.tsv", "scoring.json")


def scoring_version(repo_root=".") -> str:
    digest = hashlib.sha256()
    for rel in SCORING_FILES:
        digest.update(rel.encode() + b"\0" + (Path(repo_root) / rel).read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def compute_scores(results_root, bundle_dir, repo_root=".") -> dict[str, bytes]:
    bundle_dir = Path(bundle_dir)
    m = json.loads((bundle_dir / "manifest.json").read_text())
    ds = load_dataset(results_root, m["dataset"])
    scoring = ds["meta"]["scoring"]
    caller = m["caller"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        report_root = tmp / "report"
        for sample in m["samples"]:
            if ds["truth"].get(sample) != m["truth_sha256"][sample]:
                raise BenchError(f"{m['bundle_id']}: truth for {sample} differs "
                                 "from the registered dataset")
            calls = read_content(bundle_dir / "calls" / f"{sample}.tsv.gz")
            if sha256_bytes(calls) != m["calls_sha256"][sample]:
                raise BenchError(f"{m['bundle_id']}: calls for {sample} fail their checksum")
            truth_path = tmp / "truth" / f"{sample}.tsv"
            calls_path = tmp / "calls" / f"{sample}.tsv"
            write_files(tmp, {f"truth/{sample}.tsv": truth_bytes(ds, sample),
                              f"calls/{sample}.tsv": calls})
            summary, _matches, _fps, precision_row = score_calls.score(
                truth_path, calls_path, sample, caller,
                int(scoring["match_window"]), scoring["coordinate_policy"])
            out = report_root / "per_sample" / caller / sample
            out.mkdir(parents=True)
            score_calls._write(out / "correctness.tsv", summary)
            score_calls._write(out / "precision.tsv", [precision_row])
        samples_tsv = ds["root"] / "samples.tsv"
        combine_reports._combine_correctness(report_root, samples_tsv, tmp / "correctness.tsv")
        combine_reports._combine_precision(report_root, samples_tsv, tmp / "precision.tsv")
        return {
            "correctness.tsv": (tmp / "correctness.tsv").read_bytes(),
            "precision.tsv": (tmp / "precision.tsv").read_bytes(),
            "scoring.json": json_bytes({**scoring, "scoring_version": scoring_version(repo_root)}),
        }
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_rescore -v`
Expected: 3 tests OK.

**Step 5: Commit**

```bash
git add bench/rescore.py tests/test_bench_rescore.py
git commit -m "feat(bench): score a bundle from stored calls via existing scoring code"
```

---

### Task 5: Save a run as a bundle (`bench/bundle.py`)

Reads, for each registered sample: `<source>/<work_root>/<dataset>/<caller>/<sample>/calls.normalized.tsv`, the run's truth `<source>/<truth_root>/<dataset>/per_sample/<sample>.tsv`, resources `<source>/<report_root>/datasets/<dataset>/resources/<caller>/<sample>.tsv`, and (Task 8) `…/resources/<caller>/<sample>.caller_version.json`.

**Files:**
- Create: `bench/bundle.py`
- Test: `tests/test_bench_bundle.py`

**Step 1: Write the failing test**

```python
# tests/test_bench_bundle.py
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.bundle import BundleExists, save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError, parse_tsv
from bench.manifest import validate_manifest
from lib.config import load_config

ROOT = Path(__file__).resolve().parents[1]


class SaveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        self.cfg = load_config(make_source(self.src))
        register_dataset(self.cfg, "toy", self.results, self.src)

    def tearDown(self):
        self.tmp.cleanup()

    def save(self, **kw):
        args = dict(cfg=self.cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=self.src, version="1.0", tier="full",
                    benchmark_git_rev="f" * 40, created="2026-12-17T00:00:00+00:00")
        args.update(kw)
        return save_bundle(**args)

    def bdir(self, bid):
        return self.results / "bundles" / bid

    def test_save_writes_complete_valid_bundle(self):
        bid = self.save()
        self.assertEqual(bid, "toy/toycaller/1.0")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(validate_manifest(m), [])
        self.assertEqual(m["samples"], ["cov5x_rep1", "cov5x_rep2"])
        self.assertEqual(len(list((self.bdir(bid) / "calls").iterdir())), 2)
        _, res = parse_tsv((self.bdir(bid) / "resources.tsv").read_bytes())
        self.assertEqual(len(res), 2)
        self.assertTrue((self.bdir(bid) / "scores/precision.tsv").is_file())

    def test_refuses_existing_bundle(self):
        self.save()
        with self.assertRaises(BundleExists):
            self.save()

    def test_refuses_incomplete_run(self):
        (self.src / "runs/toy/toycaller/cov5x_rep2/calls.normalized.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "incomplete run.*cov5x_rep2"):
            self.save()
        self.assertFalse((self.results / "bundles").exists())

    def test_refuses_truth_mismatch(self):
        p = self.src / "truth/toy/per_sample/cov5x_rep1.tsv"
        p.write_text(p.read_text().replace("5000", "5001"))
        with self.assertRaisesRegex(BenchError, "differs from registered"):
            self.save()

    def test_full_tier_needs_resources_dev_does_not(self):
        (self.src / "reports/datasets/toy/resources/toycaller/cov5x_rep1.tsv").unlink()
        with self.assertRaisesRegex(BenchError, "resource rows"):
            self.save()
        bid = self.save(tier="dev")
        _, res = parse_tsv((self.bdir(bid) / "resources.tsv").read_bytes())
        self.assertEqual([r["sample"] for r in res], ["cov5x_rep2"])

    def test_requires_a_version(self):
        with self.assertRaisesRegex(BenchError, "--version"):
            self.save(version=None)

    def test_dirty_appends_suffix(self):
        self.assertEqual(self.save(dirty=True), "toy/toycaller/1.0-dirty")

    def test_recorded_caller_version_is_used(self):
        rec = {"caller": "toycaller", "version": "abc1234", "caller_git_rev": "abc1234" + "0" * 33,
               "dirty": False, "lock_sha256": {}}
        for s in ("cov5x_rep1", "cov5x_rep2"):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps(rec))
        bid = self.save(version=None)
        self.assertEqual(bid, "toy/toycaller/abc1234")
        m = json.loads((self.bdir(bid) / "manifest.json").read_text())
        self.assertEqual(m["caller_git_rev"], rec["caller_git_rev"])

    def test_mixed_recorded_versions_refuse(self):
        for s, v in (("cov5x_rep1", "aaa1111"), ("cov5x_rep2", "bbb2222")):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps({"version": v, "dirty": False}))
        with self.assertRaisesRegex(BenchError, "different caller versions"):
            self.save(version=None)

    def test_explicit_version_conflicting_with_record_refuses(self):
        for s in ("cov5x_rep1", "cov5x_rep2"):
            (self.src / f"reports/datasets/toy/resources/toycaller/{s}.caller_version.json"
             ).write_text(json.dumps({"version": "abc1234", "dirty": False}))
        with self.assertRaisesRegex(BenchError, "conflicts"):
            self.save(version="9.9")

    def test_dry_run_writes_nothing(self):
        self.assertEqual(self.save(dry_run=True), "toy/toycaller/1.0")
        self.assertFalse((self.results / "bundles").exists())

    def test_unknown_caller_refuses(self):
        with self.assertRaisesRegex(BenchError, "not in the config"):
            self.save(caller="nope")


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_bundle -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.bundle'`.

**Step 3: Implement**

```python
# bench/bundle.py
"""Save one finished caller run on one dataset as an immutable result bundle."""
from __future__ import annotations

import json
from pathlib import Path

from bench.datasets import load_dataset
from bench.io import (BenchError, gz_bytes, json_bytes, parse_tsv, sha256_bytes,
                      staged_dir, tsv_bytes, write_files)
from bench.manifest import SCHEMA_VERSION, TIERS, bundle_id, validate_manifest
from bench.rescore import compute_scores


class BundleExists(BenchError):
    """The target bundle already exists (bundles are never overwritten)."""


def read_caller_version(res_dir: Path, samples: list[str]) -> dict | None:
    """Return the run's recorded caller version, or None if none was recorded."""
    found = {}
    for s in samples:
        path = res_dir / f"{s}.caller_version.json"
        if path.is_file():
            found[s] = json.loads(path.read_text())
    if not found:
        return None
    missing = [s for s in samples if s not in found]
    if missing:
        raise BenchError("caller_version.json missing for: " + ", ".join(missing))
    if len({json.dumps(v, sort_keys=True) for v in found.values()}) != 1:
        raise BenchError("samples were run with different caller versions; "
                         "rerun them with one version before saving")
    return next(iter(found.values()))


def save_bundle(*, cfg: dict, dataset: str, caller: str, results_root, source_root=".",
                version: str | None = None, tier: str = "full",
                dirty: bool | None = None, caller_git_rev: str | None = None,
                notes: str = "", provenance: dict | None = None,
                benchmark_git_rev: str, created: str, dry_run: bool = False) -> str:
    """Validate a finished run and write it as a bundle; return its bundle id."""
    if tier not in TIERS:
        raise BenchError(f"tier must be one of {TIERS}")
    if caller not in cfg.get("callers", {}):
        raise BenchError(f"caller {caller!r} is not in the config")
    ds = load_dataset(results_root, dataset)
    samples = sorted(ds["truth"])
    run = cfg["run"]
    src = Path(source_root)
    work_dir = src / run["work_root"] / dataset / caller
    res_dir = src / run["report_root"] / "datasets" / dataset / "resources" / caller
    truth_dir = src / run["truth_root"] / dataset / "per_sample"

    missing = [s for s in samples if not (work_dir / s / "calls.normalized.tsv").is_file()]
    if missing:
        raise BenchError(f"incomplete run: no calls.normalized.tsv under {work_dir} "
                         f"for {len(missing)} sample(s): {', '.join(missing)}")
    for s in samples:
        path = truth_dir / f"{s}.tsv"
        if not path.is_file():
            raise BenchError(f"run truth missing: {path}")
        if sha256_bytes(path.read_bytes()) != ds["truth"][s]:
            raise BenchError(f"truth for {s} at {path} differs from registered dataset {dataset!r}")

    recorded = read_caller_version(res_dir, samples)
    if recorded:
        rec_version = recorded.get("version")
        if version and rec_version and version != rec_version:
            raise BenchError(f"--version {version} conflicts with recorded version {rec_version}")
        version = version or rec_version
        if dirty is None:
            dirty = bool(recorded.get("dirty"))
        caller_git_rev = caller_git_rev or recorded.get("caller_git_rev")
    if not version:
        raise BenchError("no caller version was recorded for this run; pass --version")
    dirty = bool(dirty)
    if dirty and not version.endswith("-dirty"):
        version += "-dirty"
    bid = bundle_id(dataset, caller, version)
    target = Path(results_root) / "bundles" / bid
    if target.exists():
        raise BundleExists(f"bundle already exists: {bid}")

    res_fields: list[str] = []
    res_rows: list[dict] = []
    res_missing = []
    for s in samples:
        path = res_dir / f"{s}.tsv"
        if not path.is_file():
            res_missing.append(s)
            continue
        fields, rows = parse_tsv(path.read_bytes())
        res_fields += [f for f in fields if f not in res_fields]
        res_rows += rows
    if tier == "full" and res_missing:
        raise BenchError("full tier needs resource rows; missing for: " + ", ".join(res_missing))

    files: dict[str, bytes] = {}
    calls_sha = {}
    for s in samples:
        data = (work_dir / s / "calls.normalized.tsv").read_bytes()
        calls_sha[s] = sha256_bytes(data)
        files[f"calls/{s}.tsv.gz"] = gz_bytes(data)
    if res_rows:
        files["resources.tsv"] = tsv_bytes(res_fields, res_rows)
    manifest = {
        "schema_version": SCHEMA_VERSION, "bundle_id": bid, "dataset": dataset,
        "caller": caller, "version": version, "tier": tier, "dirty": dirty,
        "caller_git_rev": caller_git_rev, "benchmark_git_rev": benchmark_git_rev,
        "samples": samples, "truth_sha256": {s: ds["truth"][s] for s in samples},
        "calls_sha256": calls_sha, "created": created, "notes": notes,
        "provenance": {"caller_config": cfg["callers"][caller],
                       "run_scoring": cfg.get("scoring", {}),
                       "work_dir": str(work_dir),
                       "recorded_caller_version": recorded,
                       **(provenance or {})},
    }
    errors = validate_manifest(manifest)
    if errors:
        raise BenchError("invalid manifest: " + "; ".join(errors))
    files["manifest.json"] = json_bytes(manifest)
    if dry_run:
        return bid
    with staged_dir(target) as tmp:
        write_files(tmp, files)
        write_files(tmp / "scores", compute_scores(results_root, tmp))
    return bid
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_bundle -v`
Expected: 12 tests OK.

**Step 5: Commit**

```bash
git add bench/bundle.py tests/test_bench_bundle.py
git commit -m "feat(bench): save a finished run as an immutable result bundle"
```

---

### Task 6: Rescore all bundles / check staleness (`bench/rescore.py: rescore`)

**Files:**
- Modify: `bench/rescore.py` (append)
- Test: `tests/test_bench_rescore.py` (append class)

**Step 1: Write the failing test** — append to `tests/test_bench_rescore.py` above `if __name__`:

```python
from bench.bundle import save_bundle
from bench.rescore import rescore


class RescoreAllTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        src = Path(self.tmp.name) / "src"
        self.results = Path(self.tmp.name) / "results"
        cfg = load_config(make_source(src))
        register_dataset(cfg, "toy", self.results, src)
        save_bundle(cfg=cfg, dataset="toy", caller="toycaller", results_root=self.results,
                    source_root=src, version="1.0",
                    benchmark_git_rev="f" * 40, created="t")
        self.scores = self.results / "bundles/toy/toycaller/1.0/scores"

    def tearDown(self):
        self.tmp.cleanup()

    def test_fresh_bundles_are_current(self):
        self.assertEqual(rescore(self.results, check=True), [])

    def test_check_reports_stale_without_writing(self):
        (self.scores / "precision.tsv").write_text("stale\n")
        self.assertEqual(rescore(self.results, check=True), ["toy/toycaller/1.0"])
        self.assertEqual((self.scores / "precision.tsv").read_text(), "stale\n")

    def test_rescore_rewrites_stale(self):
        (self.scores / "precision.tsv").write_text("stale\n")
        self.assertEqual(rescore(self.results), ["toy/toycaller/1.0"])
        self.assertEqual(rescore(self.results, check=True), [])
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_rescore -v`
Expected: FAIL — `ImportError: cannot import name 'rescore'`.

**Step 3: Implement** — append to `bench/rescore.py`:

```python
def iter_bundles(results_root) -> list[Path]:
    return sorted(p.parent for p in Path(results_root).glob("bundles/*/*/*/manifest.json"))


def rescore(results_root, check: bool = False) -> list[str]:
    """Recompute every bundle's scores/; return ids whose stored scores differ.

    With check=True nothing is written (used by CI).
    """
    stale = []
    bundles_root = Path(results_root) / "bundles"
    for bundle_dir in iter_bundles(results_root):
        new = compute_scores(results_root, bundle_dir)
        scores = bundle_dir / "scores"
        old = {n: (scores / n).read_bytes() for n in SCORE_FILES if (scores / n).is_file()}
        if old != new:
            stale.append(bundle_dir.relative_to(bundles_root).as_posix())
            if not check:
                write_files(scores, new)
    return stale
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_rescore -v`
Expected: 6 tests OK.

**Step 5: Commit**

```bash
git add bench/rescore.py tests/test_bench_rescore.py
git commit -m "feat(bench): rescore all bundles and detect stale scores"
```

---

### Task 7: CLI and pixi task (`bench/cli.py`)

**Files:**
- Create: `bench/cli.py`, `bench/__main__.py`
- Modify: `env/benchmark/pixi.toml` (`[tasks]`)
- Test: `tests/test_bench_cli.py`

**Step 1: Write the failing test**

```python
# tests/test_bench_cli.py
import contextlib, io, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.cli import main


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "src"
        self.cfg = str(make_source(self.src))
        self.results = str(Path(self.tmp.name) / "results")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = main(["--results-root", self.results, *args])
        return code, err.getvalue()

    def test_dataset_add_save_rescore_check(self):
        common = ["--config", self.cfg, "--source-root", str(self.src)]
        self.assertEqual(self.run_cli("dataset-add", "--dataset", "toy", *common)[0], 0)
        self.assertEqual(self.run_cli("save", "--dataset", "toy", "--caller", "toycaller",
                                      "--version", "1.0", *common)[0], 0)
        self.assertEqual(self.run_cli("rescore", "--check")[0], 0)
        p = Path(self.results) / "bundles/toy/toycaller/1.0/scores/precision.tsv"
        p.write_text("stale\n")
        code, err = self.run_cli("rescore", "--check")
        self.assertEqual(code, 1)
        self.assertIn("toy/toycaller/1.0", err)
        self.assertEqual(self.run_cli("rescore")[0], 0)
        self.assertEqual(self.run_cli("rescore", "--check")[0], 0)

    def test_refusal_prints_error_and_exits_1(self):
        code, err = self.run_cli("save", "--config", self.cfg, "--source-root", str(self.src),
                                 "--dataset", "toy", "--caller", "toycaller", "--version", "1")
        self.assertEqual(code, 1)
        self.assertIn("ERROR: dataset 'toy' is not registered", err)


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_cli -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.cli'`.

**Step 3: Implement**

```python
# bench/cli.py
"""bench: manage benchmark result bundles. Run from the repository root.

  bench dataset-add   register a dataset's truth + scoring parameters
  bench save          save a finished run as an immutable bundle
  bench rescore       recompute scores for every bundle (--check: report only)
  bench import-legacy import existing runs from an explicit mapping file
"""
from __future__ import annotations

import argparse
import datetime
import subprocess
import sys
from pathlib import Path

from bench.bundle import save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError
from bench.manifest import TIERS
from bench.rescore import rescore
from lib.config import load_config

REPO_ROOT = Path(".")


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def _git_rev(repo_root=REPO_ROOT) -> str:
    r = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def _log(msg: str) -> None:
    print(f"[{_now()}] {msg}")


def cmd_dataset_add(a) -> int:
    _log(f"dataset-add dataset={a.dataset} config={a.config} source_root={a.source_root}")
    status = register_dataset(load_config(a.config), a.dataset, a.results_root, a.source_root)
    _log(f"dataset {a.dataset}: {status}")
    return 0


def cmd_save(a) -> int:
    _log(f"save dataset={a.dataset} caller={a.caller} version={a.version} tier={a.tier} "
         f"config={a.config} source_root={a.source_root}")
    bid = save_bundle(cfg=load_config(a.config), dataset=a.dataset, caller=a.caller,
                      results_root=a.results_root, source_root=a.source_root,
                      version=a.version, tier=a.tier,
                      dirty=True if a.dirty else None, notes=a.notes,
                      provenance={"config": a.config},
                      benchmark_git_rev=_git_rev(), created=_now(), dry_run=a.dry_run)
    _log(("would save " if a.dry_run else "saved ") + bid)
    return 0


def cmd_rescore(a) -> int:
    _log(f"rescore results_root={a.results_root} check={a.check}")
    stale = rescore(a.results_root, check=a.check)
    for bid in stale:
        print(("STALE " if a.check else "rescored ") + bid, file=sys.stderr if a.check else sys.stdout)
    if a.check and stale:
        print(f"ERROR: {len(stale)} bundle(s) have stale scores; run: bench rescore",
              file=sys.stderr)
        return 1
    _log(f"{len(stale)} bundle(s) {'stale' if a.check else 'rescored'}")
    return 0


def cmd_import_legacy(a) -> int:
    from bench.legacy import import_legacy  # added in Task 9
    _log(f"import-legacy mapping={a.mapping} source_root={a.source_root} dry_run={a.dry_run}")
    for line in import_legacy(a.mapping, results_root=a.results_root,
                              source_root=a.source_root, repo_root=REPO_ROOT,
                              benchmark_git_rev=_git_rev(), created=_now(),
                              dry_run=a.dry_run):
        print(line)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bench", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--results-root", default="results")
    sub = p.add_subparsers(dest="command", required=True)

    def source_args(sp):
        sp.add_argument("--config", default="config/benchmark.toml")
        sp.add_argument("--source-root", default=".",
                        help="checkout holding runs/, truth/ and reports/ (default: .)")

    sp = sub.add_parser("dataset-add", help="register a dataset")
    source_args(sp)
    sp.add_argument("--dataset", required=True)
    sp.set_defaults(func=cmd_dataset_add)

    sp = sub.add_parser("save", help="save a finished run as a bundle")
    source_args(sp)
    sp.add_argument("--dataset", required=True)
    sp.add_argument("--caller", required=True)
    sp.add_argument("--version", help="required when the run recorded no caller version")
    sp.add_argument("--tier", choices=TIERS, default="full")
    sp.add_argument("--dirty", action="store_true", help="mark the caller source as modified")
    sp.add_argument("--notes", default="")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_save)

    sp = sub.add_parser("rescore", help="recompute scores for every bundle")
    sp.add_argument("--check", action="store_true", help="report stale bundles; write nothing")
    sp.set_defaults(func=cmd_rescore)

    sp = sub.add_parser("import-legacy", help="import existing runs from a mapping file")
    sp.add_argument("--mapping", default="config/legacy_import.toml")
    sp.add_argument("--source-root", default=".")
    sp.add_argument("--dry-run", action="store_true")
    sp.set_defaults(func=cmd_import_legacy)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BenchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
```

```python
# bench/__main__.py
from bench.cli import main

raise SystemExit(main())
```

Add to `env/benchmark/pixi.toml` under `[tasks]` (tasks do not change the lock file):

```toml
# Result bundles (bench/): run from the repository root.
bench = "cd ../.. && python -m bench"
```

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_cli -v`
Expected: 2 tests OK.
Then: `pixi run --manifest-path env/benchmark/pixi.toml bench --help`
Expected: usage listing `dataset-add, save, rescore, import-legacy`.

**Step 5: Commit**

```bash
git add bench/cli.py bench/__main__.py env/benchmark/pixi.toml tests/test_bench_cli.py
git commit -m "feat(bench): bench CLI (dataset-add, save, rescore) and pixi task"
```

---

### Task 8: Record the caller version in every array task

Writes `<RES_DIR>/<sample>.caller_version.json` **before** the adapter runs (records what was launched). It is written next to the resource rows, not into `OUTDIR`, because the long-read adapter refuses a non-empty run dir.

**Files:**
- Create: `pipeline/write_caller_version.py`
- Modify: `pipeline/run_benchmark_array.sh` (just before `/usr/bin/time -v`)
- Test: `tests/test_write_caller_version.py`

**Step 1: Write the failing test**

```python
# tests/test_write_caller_version.py
import json, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pipeline.write_caller_version import describe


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
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_write_caller_version -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'pipeline.write_caller_version'`. (`pipeline/` has no `__init__.py`; it imports as a namespace package because the test puts the repo root on `sys.path`.)

**Step 3: Implement**

```python
#!/usr/bin/env python3
# pipeline/write_caller_version.py
"""Record which caller version an array task is about to run.

Version: '<tag>+<shortrev>' if the caller repo HEAD is tagged, else '<shortrev>',
with '-dirty' when tracked files are modified; without a repo, the caller's
config `version` key; otherwise null (bench save then requires --version).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.config import load_config  # noqa: E402

LOCK_FILES = ("pixi.lock", "images.txt", "pinned-modules.txt")


def _git(repo, *args):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def describe(cfg: dict, caller: str, repo: str, adapter_dir) -> dict:
    block = cfg["callers"][caller]
    out = {"caller": caller, "version": None, "caller_git_rev": None,
           "dirty": False, "lock_sha256": {}}
    for name in LOCK_FILES:
        path = Path(adapter_dir) / name
        if path.is_file():
            out["lock_sha256"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if repo:
        rev = _git(repo, "rev-parse", "HEAD")
        if rev is None:
            raise SystemExit(f"ERROR: caller repo is not a git checkout: {repo}")
        out["caller_git_rev"] = rev
        out["dirty"] = bool(_git(repo, "status", "--porcelain", "--untracked-files=no"))
        tag = _git(repo, "describe", "--tags", "--exact-match", "HEAD")
        version = f"{tag}+{rev[:7]}" if tag else rev[:7]
        out["version"] = version + ("-dirty" if out["dirty"] else "")
    elif block.get("version"):
        out["version"] = str(block["version"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", required=True)
    ap.add_argument("--caller", required=True)
    ap.add_argument("--repo", default="", help="caller git checkout (RT3_REPO); empty if none")
    ap.add_argument("--adapter-dir", required=True)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    record = describe(load_config(a.config), a.caller, a.repo, a.adapter_dir)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    tmp = a.out.with_suffix(a.out.suffix + ".tmp")
    tmp.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, a.out)
    print(f"  caller version: {record['version']} (dirty={record['dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

In `pipeline/run_benchmark_array.sh`, replace

```bash
TIME_FILE="$RES_DIR/${SAMPLE}.time-v.txt"
```

with

```bash
TIME_FILE="$RES_DIR/${SAMPLE}.time-v.txt"
mkdir -p "$RES_DIR"
echo "[$(date)] recording caller version"
"$PY" pipeline/write_caller_version.py \
  --config "$CONFIG" \
  --caller "$CALLER" \
  --repo "${RT3_REPO:-}" \
  --adapter-dir "$ADAPTER" \
  --out "$RES_DIR/${SAMPLE}.caller_version.json"
```

Add `version = "2.0.1"` to every `[callers.relocate2]` block (`grep -l 'callers.relocate2\]' config/*.toml`) so RelocaTE2 runs record a version without a repo. **Exception:** leave `config/benchmark.checkpoint-213a0df.toml` unchanged: its sha256 is pinned in `config/checkpoint-213a0df.source.json` (verified 2026-12-17). The legacy import passes `version` explicitly instead.

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_write_caller_version tests.test_config_env -v`
Expected: all OK (`test_config_env` guards `CALLER_VARIABLES`; it must still pass).

**Step 5: Commit**

```bash
git add pipeline/write_caller_version.py pipeline/run_benchmark_array.sh tests/test_write_caller_version.py
git add $(git diff --name-only -- config/)   # relocate2 version keys; never the checkpoint config
git commit -m "feat(pipeline): record caller version per array task for bench save"
```

---

### Task 9: Legacy import from an explicit mapping (`bench/legacy.py`)

Mapping entries may list several datasets/callers; `golden_report` may contain `{dataset}`. Existing bundles are skipped (rerun-safe). `--dry-run` validates everything against a temporary copy of `results/datasets` and writes nothing.

**Files:**
- Create: `bench/legacy.py`
- Test: `tests/test_bench_legacy.py`

**Step 1: Write the failing test**

```python
# tests/test_bench_legacy.py
import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from bench_fixtures import make_source
from bench.io import BenchError
from bench.legacy import import_legacy


class LegacyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)            # mapping paths are repo-relative
        self.src = self.repo / "src"
        cfg = make_source(self.src)
        self.results = self.repo / "results"
        self.mapping = self.repo / "map.toml"
        self.mapping.write_text(f'''
[[bundle]]
config = "{cfg.relative_to(self.repo)}"
datasets = ["toy"]
callers = ["toycaller"]
version = "1.0"
tier = "full"
golden_report = "reports/golden/{{dataset}}"
notes = "imported"
''')

    def tearDown(self):
        self.tmp.cleanup()

    def run_import(self, dry_run=False):
        return import_legacy(self.mapping, results_root=self.results, source_root=self.src,
                             repo_root=self.repo, benchmark_git_rev="f" * 40,
                             created="t", dry_run=dry_run)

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
        self.assertIn("skip (exists) toy/toycaller/1.0", self.run_import())

    def test_missing_keys_refuse(self):
        self.mapping.write_text('[[bundle]]\nconfig = "x"\n')
        with self.assertRaisesRegex(BenchError, "missing"):
            self.run_import()

    def test_empty_mapping_refuses(self):
        self.mapping.write_text("")
        with self.assertRaisesRegex(BenchError, "no \\[\\[bundle\\]\\]"):
            self.run_import()


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run to verify it fails**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_legacy -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'bench.legacy'`.

**Step 3: Implement**

```python
# bench/legacy.py
"""One-time import of existing runs into result bundles, from an explicit mapping.

Mapping (TOML), one or more entries:
    [[bundle]]
    config        = "config/benchmark.checkpoint-213a0df.toml"   # repo-relative
    datasets      = ["mping", "ricetelib"]     # or dataset = "..."
    callers       = ["relocate2"]              # or caller = "..."
    version       = "2.0.1"
    tier          = "full"                     # full | dev | legacy
    caller_git_rev = "..."                     # optional
    dirty         = false                      # optional
    golden_report = "reports/checkpoint-213a0df/datasets/{dataset}"   # optional
    notes         = "..."                      # optional
"""
from __future__ import annotations

import shutil
import tempfile
import tomllib
from pathlib import Path

from bench.bundle import save_bundle
from bench.datasets import register_dataset
from bench.io import BenchError
from bench.manifest import bundle_id
from lib.config import load_config

REQUIRED = ("config", "version", "tier")


def _expand(entry: dict) -> list[tuple[str, str]]:
    datasets = entry.get("datasets") or ([entry["dataset"]] if "dataset" in entry else [])
    callers = entry.get("callers") or ([entry["caller"]] if "caller" in entry else [])
    if not datasets or not callers:
        raise BenchError(f"mapping entry missing dataset(s) or caller(s): {entry}")
    return [(d, c) for d in datasets for c in callers]


def import_legacy(mapping_path, *, results_root, source_root, repo_root,
                  benchmark_git_rev: str, created: str, dry_run: bool) -> list[str]:
    with open(mapping_path, "rb") as fh:
        entries = tomllib.load(fh).get("bundle", [])
    if not entries:
        raise BenchError(f"no [[bundle]] entries in {mapping_path}")
    for e in entries:
        missing = [k for k in REQUIRED if k not in e]
        if missing:
            raise BenchError(f"mapping entry missing {', '.join(missing)}: {e}")
    real_root = Path(results_root)
    work_root = Path(tempfile.mkdtemp(prefix="bench-dry-run-")) if dry_run else real_root
    try:
        if dry_run and (real_root / "datasets").is_dir():
            shutil.copytree(real_root / "datasets", work_root / "datasets")
        return _run(entries, real_root, work_root, source_root, repo_root,
                    benchmark_git_rev, created, dry_run)
    finally:
        if dry_run:
            shutil.rmtree(work_root, ignore_errors=True)


def _run(entries, real_root, work_root, source_root, repo_root,
         benchmark_git_rev, created, dry_run) -> list[str]:
    lines, registered = [], set()
    for e in entries:
        cfg = load_config(Path(repo_root) / e["config"])
        dirty = bool(e.get("dirty", False))
        for dataset, caller in _expand(e):
            if (e["config"], dataset) not in registered:
                status = register_dataset(cfg, dataset, work_root, source_root)
                lines.append(f"dataset {dataset}: {status}" + (" (dry run)" if dry_run else ""))
                registered.add((e["config"], dataset))
            version = e["version"] + ("-dirty" if dirty and not e["version"].endswith("-dirty") else "")
            bid = bundle_id(dataset, caller, version)
            if (real_root / "bundles" / bid).exists():
                lines.append(f"skip (exists) {bid}")
                continue
            provenance = {"import": "legacy", "source_config": e["config"]}
            if "golden_report" in e:
                provenance["golden_report"] = e["golden_report"].format(dataset=dataset)
            save_bundle(cfg=cfg, dataset=dataset, caller=caller, results_root=work_root,
                        source_root=source_root, version=e["version"],
                        tier=e["tier"], dirty=dirty, caller_git_rev=e.get("caller_git_rev"),
                        notes=e.get("notes", ""), provenance=provenance,
                        benchmark_git_rev=benchmark_git_rev, created=created,
                        dry_run=dry_run)
            lines.append(("would save " if dry_run else "saved ") + bid)
    return lines
```

Note: `save_bundle` passes the explicit `version`; if the old run dir also holds a `caller_version.json` that disagrees, the import refuses — correct (stop and investigate).

**Step 4: Run to verify it passes**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_legacy tests.test_bench_cli -v`
Expected: all OK.

**Step 5: Commit**

```bash
git add bench/legacy.py tests/test_bench_legacy.py
git commit -m "feat(bench): legacy import from an explicit mapping, with dry run"
```

---

### Task 10: Golden test — imported bundles reproduce the frozen reports

Runs on committed data only (bundles + tracked `reports/checkpoint-213a0df/datasets/*/{correctness,precision}.tsv`), so CI can run it. Skips until bundles with a `golden_report` exist.

**Files:**
- Create: `tests/test_bench_golden.py`

**Step 1: Write the test**

```python
# tests/test_bench_golden.py
"""Imported bundles must reproduce the frozen reports they were imported from."""
import json, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bench.io import parse_tsv


def golden_bundles():
    for mpath in sorted((ROOT / "results").glob("bundles/*/*/*/manifest.json")):
        m = json.loads(mpath.read_text())
        golden = m["provenance"].get("golden_report")
        if golden:
            yield mpath.parent, m, ROOT / golden


class GoldenTest(unittest.TestCase):
    def test_bundles_reproduce_frozen_reports(self):
        bundles = list(golden_bundles())
        if not bundles:
            self.skipTest("no imported bundles with a golden_report yet")
        for bdir, m, gdir in bundles:
            for name in ("correctness.tsv", "precision.tsv"):
                with self.subTest(bundle=m["bundle_id"], table=name):
                    _, got = parse_tsv((bdir / "scores" / name).read_bytes())
                    _, want = parse_tsv((gdir / name).read_bytes())
                    want = [r for r in want if r["caller"] == m["caller"]]
                    self.assertTrue(want, f"golden report has no rows for {m['caller']}")
                    self.assertEqual(got, want)


if __name__ == "__main__":
    unittest.main()
```

**Step 2: Run it**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_golden -v`
Expected: `skipped 'no imported bundles with a golden_report yet'` (goes red/green in Task 11).

**Step 3: Commit**

```bash
git add tests/test_bench_golden.py
git commit -m "test(bench): golden check that imported bundles reproduce frozen reports"
```

---

### Task 11: Import checkpoint-213a0df results (real data, cluster)

**Files:**
- Create: `config/legacy_import.toml`
- Create (generated): `results/datasets/{mping,ricetelib,ricetelib_divergence}/…`, `results/bundles/…` (18 bundles)

**Step 1: Write the mapping**

```toml
# config/legacy_import.toml
# One-time import of runs that predate bench save. Run:
#   pixi run --manifest-path env/benchmark/pixi.toml bench import-legacy \
#     --source-root ../relocate-benchmark --dry-run
# Scoring parameters come from the checkpoint config (match_window 10,
# coordinate_policy tsd-interval) and become each dataset's fixed scoring.

[[bundle]]
config        = "config/benchmark.checkpoint-213a0df.toml"
datasets      = ["mping", "ricetelib", "ricetelib_divergence"]
callers       = ["relocate2"]
version       = "2.0.1"
tier          = "full"
golden_report = "reports/checkpoint-213a0df/datasets/{dataset}"
notes         = "RelocaTE2 2.0.1 (digest-pinned BioContainer), checkpoint-213a0df run"

[[bundle]]
config         = "config/benchmark.checkpoint-213a0df.toml"
datasets       = ["mping", "ricetelib", "ricetelib_divergence"]
callers        = ["relocate3-minimap2-minimap2", "relocate3-bwa-bwa", "relocate3-bowtie2-bwa",
                  "relocate3-blat-bwa", "relocate3-blat-bwaaln"]
version        = "213a0df"
caller_git_rev = "213a0df99af71a57fffad726138593b152fc9a77"
tier           = "full"
golden_report  = "reports/checkpoint-213a0df/datasets/{dataset}"
notes          = "RelocaTE3 checkpoint 213a0df (source pinned by config/checkpoint-213a0df.source.json)"
```

**Step 2: Dry run**

Run: `pixi run --manifest-path env/benchmark/pixi.toml bench import-legacy --source-root ../relocate-benchmark --dry-run`
Expected: three `dataset …: registered (dry run)` lines and 18 `would save …` lines.

**STOP conditions — do not work around; report to the user and wait:**
- `full tier needs resource rows; missing for: …` — known risk: `reports/checkpoint-213a0df/datasets/ricetelib/resources/relocate2/` lacks some `<sample>.tsv` rows (e.g. `cov15x_rep1`). Decision for the user: recover the rows from the `*.time-v.txt` files with `scoring/parse_time_v.py`, or import those RelocaTE2 bundles as `tier = "legacy"`.
  - **Resolved 2026-12-17 (user decision):** the six samples without RelocaTE2 resource rows are recovered runs whose partial-rerun timings were deliberately excluded (`docs/2026-10-16-r2-recovery-setup.md` in the main checkout). They stay `tier = "full"` with an explicit, recorded exception list: `[bundle.missing_resources.<dataset>]` in `config/legacy_import.toml` (mping: cov30x_rep2, cov30x_rep3; ricetelib: cov15x_rep1, cov15x_rep3; ricetelib_divergence: div010_rep02_cov5x, div010_rep03_cov5x), stored as `provenance.missing_resources` in each manifest. Both mapping entries also state `dirty = false` (full-tier entries must). Neither row recovery nor the legacy tier was used.
- `incomplete run` or `truth … differs from registered` for any bundle.

**Step 3: Real import**

Run: `pixi run --manifest-path env/benchmark/pixi.toml bench import-legacy --source-root ../relocate-benchmark`
Expected: same lines with `saved …`. Then `du -sh results` → expect single-digit MB.

**Step 4: Golden and consistency checks**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_golden -v`
Expected: PASS for all 36 subtests (18 bundles × 2 tables). If any fail, use superpowers:systematic-debugging; likely causes are truth regenerated after the checkpoint run or a recovered RelocaTE2 run. Do not loosen the test.

Run: `pixi run --manifest-path env/benchmark/pixi.toml bench rescore --check`
Expected: `0 bundle(s) stale`, exit 0.

**Step 5: Commit**

```bash
git add config/legacy_import.toml results/
git commit -m "data: import checkpoint-213a0df RelocaTE2 + RelocaTE3 results as bundles"
```

---

### Task 12: Docs, full suite, lint

**Files:**
- Create: `docs/leaderboard.md`, `docs/2026-12-17-leaderboard-phase1.md`
- Modify: `README.md` (Layout block + one "Saving results" section linking `docs/leaderboard.md`)

**Step 1: Write `docs/leaderboard.md`** (command-first): what a bundle/dataset registration is; commands `dataset-add`, `save` (with `--source-root`, `--tier`, `--version`, `--dry-run`), `rescore [--check]`, `import-legacy`; refusal messages and what to do; rule that `results/bundles/**` is append-only except `scores/`.

**Step 2: Write the phase note** `docs/2026-12-17-leaderboard-phase1.md` with sections: Date/time, Purpose, Current status, Commands, Failures/issues (baseline failures from Task 0, any STOP outcome from Task 11), Decisions (per-dataset fixed scoring = tsd-interval; caller_version.json beside resources; legacy mapping), Next steps (phase 2 plan: site core).

**Step 3: Full suite and lint**

Run: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests 2>&1 | tail -5`
Expected: same baseline as Task 0 plus the new tests, no new failures.
Run: `ruff check bench pipeline/write_caller_version.py tests/test_bench_*.py tests/test_write_caller_version.py tests/bench_fixtures.py`
Expected: `All checks passed!`

**Step 4: Commit**

```bash
git add docs/leaderboard.md docs/2026-12-17-leaderboard-phase1.md README.md
git commit -m "docs: result bundles how-to and phase 1 progress note"
```

---

## Out of scope (later plans)

- Phase 2: static site (`bench preview`, `bench site --serve/--single-file`, leaderboard/dataset/methods pages, "what changed").
- Phase 3: GitHub Actions (`ci.yml` incl. append-only + `rescore --check` + golden test, Pages deploy).
- Phase 4: compare/UpSet/genome tracks, caller history, cost, `bench release`, Zenodo.
- Importing long-read (`fad14a5`), multi-aligner non-checkpoint and `dev-*` runs; truthless datasets.
