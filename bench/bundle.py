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
            try:
                record = json.loads(path.read_text())
            except json.JSONDecodeError as exc:
                raise BenchError(f"{path} is not valid JSON: {exc}") from exc
            if not isinstance(record, dict):
                raise BenchError(f"{path} must hold a JSON object, "
                                 f"not {type(record).__name__}")
            found[s] = record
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
        if not rows:
            res_missing.append(s)
            continue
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
