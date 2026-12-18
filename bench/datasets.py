# bench/datasets.py
"""Register a dataset's truth and sample metadata under results/datasets/<d>/.

A truth = false dataset (real reads) stores sample metadata only: samples.tsv from
its panel manifest and dataset.json with "truth": false, "scoring": null.
"""
from __future__ import annotations

import json
from pathlib import Path

from bench.io import (BenchError, gz_bytes, json_bytes, parse_tsv, read_content,
                      sha256_bytes, staged_dir, tsv_bytes, write_files)
from lib.panel import read_panel_manifest
# _TRUTHLESS_SHORT_FILL stays private in combine_reports.py: that file is hashed into
# rescore.scoring_version, so renaming or annotating it there would mark every stored
# score stale. Shared here so the registered samples.tsv matches the pipeline's.
from scoring.combine_reports import _TRUTHLESS_SHORT_FILL, SAMPLE_META_FIELDS

COORDINATE_POLICIES = ("legacy", "tsd-interval")


def scoring_params(cfg: dict) -> dict:
    """Validated scoring parameters; registration is irreversible, so refuse bad values.

    Both keys are required. The pipeline defaults a missing coordinate_policy
    to "legacy" (pipeline/config_env.py), but a dataset's scoring is fixed at
    registration, so the policy must be stated, never defaulted.
    """
    scoring = cfg.get("scoring", {})
    if "match_window" not in scoring:
        raise BenchError("config [scoring] has no match_window")
    window = scoring["match_window"]
    if not isinstance(window, int) or isinstance(window, bool) or window < 0:
        raise BenchError(f"[scoring] match_window must be an integer >= 0, not {window!r}")
    if "coordinate_policy" not in scoring:
        raise BenchError(f"config [scoring] has no coordinate_policy; state one of "
                         f"{COORDINATE_POLICIES} (registration fixes it for good)")
    policy = scoring["coordinate_policy"]
    if policy not in COORDINATE_POLICIES:
        raise BenchError(f"[scoring] coordinate_policy must be one of "
                         f"{COORDINATE_POLICIES}, not {policy!r}")
    return {"match_window": window, "coordinate_policy": policy}


def build_dataset_files(cfg: dict, dataset: str, source_root=".") -> dict[str, bytes]:
    """Return the registration files for one dataset, read from the source tree."""
    ds = cfg.get("datasets", {}).get(dataset)
    if ds is None:
        raise BenchError(f"dataset {dataset!r} is not in the config")
    truth = ds.get("truth", True)
    if not isinstance(truth, bool):
        raise BenchError(f"dataset {dataset!r}: truth must be true or false, not {truth!r}")
    if not truth:
        return _truthless_files(ds, dataset, source_root)
    scoring = scoring_params(cfg)
    truth_dir = Path(source_root) / cfg.get("run", {}).get("truth_root", "truth") / dataset
    samples_path = truth_dir / "samples.tsv"
    if not samples_path.is_file():
        raise BenchError(f"missing exported truth manifest: {samples_path}")
    fields, rows = parse_tsv(samples_path.read_bytes())
    rows.sort(key=lambda r: r["sample"])
    keep = ["sample"] + [f for f in SAMPLE_META_FIELDS if f in fields]
    files: dict[str, bytes] = {}
    index = []
    digests: dict[str, str] = {}
    for row in rows:
        path = truth_dir / "per_sample" / f"{row['sample']}.tsv"
        if not path.is_file():
            raise BenchError(f"missing per-sample truth: {path}")
        data = path.read_bytes()
        if not data:
            raise BenchError(f"per-sample truth is empty: {path}")
        digest = sha256_bytes(data)
        name = f"truth/{digest[:16]}.tsv.gz"
        if name in digests and digests[name] != digest:
            raise BenchError(f"truth digests {digests[name]} and {digest} share the "
                             f"16-character prefix used for {name}")
        digests[name] = digest
        files[name] = gz_bytes(data)
        index.append({"sample": row["sample"], "truth_sha256": digest})
    files["samples.tsv"] = tsv_bytes(keep, rows)
    files["truth_index.tsv"] = tsv_bytes(["sample", "truth_sha256"], index)
    files["dataset.json"] = json_bytes({
        "dataset": dataset,
        "label": ds.get("label", dataset),
        "te_name": ds.get("te_name", ""),
        "read_type": ds.get("read_type", "short"),
        "truth": True,
        "scoring": scoring,
        "source_panel_root": ds.get("panel_root", ""),
        "description": "",
        "doi": None,
    })
    return files


def _truthless_files(ds: dict, dataset: str, source_root) -> dict[str, bytes]:
    """samples.tsv and dataset.json for a truth = false dataset.

    Rows come from the panel manifest, read and filled as combine_reports --no-truth
    writes its samples.tsv (_write_truthless_samples: short-read rows get read_type
    "short" and platform "illumina" unless stated); samples.tsv keeps sample plus the
    SAMPLE_META_FIELDS present. A relative panel_root is under source_root. dataset.json
    records the panel manifest's resolved path and sha256 as provenance (not compared
    on re-registration)."""
    panel_root = ds.get("panel_root")
    if not isinstance(panel_root, str) or not panel_root:
        raise BenchError(f"dataset {dataset!r} has truth = false and no panel_root")
    read_type = ds.get("read_type", "short")
    manifest = (Path(source_root) / panel_root / "panel_manifest.tsv").resolve()
    try:
        rows = read_panel_manifest(manifest.parent, read_type)
        manifest_sha = sha256_bytes(manifest.read_bytes())
    except (OSError, ValueError) as exc:
        raise BenchError(f"dataset {dataset!r}: cannot read the panel manifest: {exc}") from exc
    if read_type == "short":
        for row in rows:
            for field, value in _TRUTHLESS_SHORT_FILL.items():
                if not (row.get(field) or "").strip():
                    row[field] = value
    rows.sort(key=lambda r: r["sample"])
    keep = ["sample"] + [f for f in SAMPLE_META_FIELDS if any(f in r for r in rows)]
    return {
        "samples.tsv": tsv_bytes(keep, rows),
        "dataset.json": json_bytes({
            "dataset": dataset,
            "label": ds.get("label", dataset),
            "te_name": ds.get("te_name", ""),
            "read_type": read_type,
            "truth": False,
            "scoring": None,
            "source_panel_root": panel_root,
            "source_panel_manifest": str(manifest),
            "source_panel_manifest_sha256": manifest_sha,
            "description": "",
            "doi": None,
        }),
    }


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
    # dataset.json first, so a flipped truth flag or changed scoring is named as such.
    # description/doi/label are hand-curated after registration; only the truth flag
    # and the scoring parameters must never change.
    path = target / "dataset.json"
    if not path.is_file():
        raise BenchError(f"dataset {dataset!r}: {path} is missing; "
                         "the registration is incomplete: restore it from git")
    try:
        old = json.loads(path.read_text())
        old_truth, old_scoring = old.get("truth", True), old.get("scoring")
    except (json.JSONDecodeError, AttributeError) as exc:
        raise BenchError(f"dataset {dataset!r}: registered {path} is not "
                         f"a valid dataset.json: {exc}") from exc
    new = json.loads(files["dataset.json"])
    if old_truth != new["truth"]:
        raise BenchError(f"dataset {dataset!r} is registered with truth = "
                         f"{str(old_truth).lower()}; this config has truth = "
                         f"{str(new['truth']).lower()}; refusing to change it")
    if old_scoring != new["scoring"]:
        raise BenchError(f"dataset {dataset!r} is registered with scoring {old_scoring}; "
                         f"this config has {new['scoring']}")
    for name, data in files.items():
        path = target / name
        if name != "dataset.json" and (not path.is_file() or path.read_bytes() != data):
            raise BenchError(f"dataset {dataset!r} is registered with a different "
                             f"{name}; refusing to change it")


def load_dataset(results_root, dataset: str) -> dict:
    root = Path(results_root) / "datasets" / dataset
    if not (root / "dataset.json").is_file():
        raise BenchError(f"dataset {dataset!r} is not registered; "
                         f"run: bench dataset-add --dataset {dataset}")
    meta = json.loads((root / "dataset.json").read_text())
    if meta.get("truth", True) is False:
        _, rows = parse_tsv((root / "samples.tsv").read_bytes())
        return {"root": root, "meta": meta, "truth": {}, "truthless": True,
                "samples": sorted(r["sample"] for r in rows)}
    _, index = parse_tsv((root / "truth_index.tsv").read_bytes())
    truth = {r["sample"]: r["truth_sha256"] for r in index}
    return {"root": root, "meta": meta, "truth": truth, "truthless": False,
            "samples": sorted(truth)}


def truth_bytes(ds: dict, sample: str) -> bytes:
    digest = ds["truth"][sample]
    data = read_content(ds["root"] / "truth" / f"{digest[:16]}.tsv.gz")
    if sha256_bytes(data) != digest:
        raise BenchError(f"stored truth for {sample} fails its checksum")
    return data
