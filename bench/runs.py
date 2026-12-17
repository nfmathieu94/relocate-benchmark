"""Run records: why a benchmark run was made, and which bundles it produced.

results/runs/<id>/run.md    human: why this run, how it differs, what it should determine
results/runs/<id>/run.toml  machine: id, title, created, configs, slurm_jobs, bundles, prunes

Caller versions, parameters and datasets are not duplicated here; `show_run`
derives them from the listed bundles' manifests. Every bundle belongs to exactly
one run (`check_runs`).
"""
from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from bench.io import BenchError, staged_dir, write_files
from bench.manifest import RUN_ID, bundle_id, caller_params, params_sha256
from bench.rescore import iter_bundles

PURPOSE_TODO = "<!-- TODO: describe why this run exists -->"
PURPOSE_HEADING = "## Why this run"
TOML_KEYS = ("id", "title", "created", "configs", "slurm_jobs", "bundles", "prunes")
_JOB_ID = re.compile(r"^[0-9]+(_[0-9]+)?$")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_COMMENT = re.compile(r"<!--.*?-->", re.S)

TEMPLATE = """# {title}

Run id: `{id}`

{purpose_heading}

{purpose_todo}

## How it differs from earlier runs

## What it should determine

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show {id}`.

## Notes
"""


def check_run_id(run_id) -> str:
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise BenchError(f"run id must match {RUN_ID.pattern} (YYYY-MM-DD-slug), "
                         f"not {run_id!r}")
    return run_id


def run_dir(results_root, run_id) -> Path:
    return Path(results_root) / "runs" / check_run_id(run_id)


def _toml_value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # JSON string escapes are valid TOML
    if isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + "".join(f"  {_toml_value(v)},\n" for v in value) + "]"
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            key = k if _BARE_KEY.fullmatch(k) else json.dumps(k, ensure_ascii=False)
            items.append(f"{key} = {_toml_value(v)}")
        return "{" + ", ".join(items) + "}"
    raise BenchError(f"cannot write {type(value).__name__} to run.toml")


def toml_bytes(data: dict) -> bytes:
    lines = [f"{k} = {_toml_value(data[k])}" for k in TOML_KEYS if k in data]
    lines += [f"{k} = {_toml_value(v)}" for k, v in data.items() if k not in TOML_KEYS]
    return ("\n".join(lines) + "\n").encode()


def write_run_toml(results_root, run_id, data: dict) -> None:
    """Replace run.toml atomically (write a temporary sibling, then os.replace)."""
    directory = run_dir(results_root, run_id)
    tmp = directory / ".run.toml.tmp"
    write_files(directory, {tmp.name: toml_bytes(data)})
    os.replace(tmp, directory / "run.toml")


def load_run(results_root, run_id) -> dict:
    path = run_dir(results_root, run_id) / "run.toml"
    if not path.is_file():
        raise BenchError(f"no run record {run_id} ({path}); create it with: "
                         f"bench run new {run_id} --title \"...\"")
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise BenchError(f"{path}: invalid TOML: {exc}") from exc
    for key in TOML_KEYS:
        if key not in data:
            raise BenchError(f"{path}: missing key {key}")
    for key in ("configs", "slurm_jobs", "bundles", "prunes"):
        if not isinstance(data[key], list):
            raise BenchError(f"{path}: {key} must be a list")
    return data


def new_run(results_root, run_id, *, title: str, created: str) -> Path:
    """Create results/runs/<id>/ with a run.md template and an empty run.toml."""
    target = run_dir(results_root, run_id)
    if not isinstance(title, str) or not title.strip():
        raise BenchError("run title must be a non-empty string")
    if target.exists():
        raise BenchError(f"run record {run_id} already exists: {target}")
    md = TEMPLATE.format(title=title.strip(), id=run_id, purpose_heading=PURPOSE_HEADING,
                         purpose_todo=PURPOSE_TODO)
    data = {"id": run_id, "title": title, "created": created, "configs": [],
            "slurm_jobs": [], "bundles": [], "prunes": []}
    with staged_dir(target) as tmp:
        write_files(tmp, {"run.md": md.encode(), "run.toml": toml_bytes(data)})
    return target


def add_job(results_root, run_id, job_id: str, note: str = "") -> bool:
    """Append a SLURM job id; return False (no change) if it is already listed."""
    if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
        raise BenchError(f"SLURM job id must be digits (or digits_digits), not {job_id!r}")
    data = load_run(results_root, run_id)
    if any(job.get("id") == job_id for job in data["slurm_jobs"]):
        return False
    data["slurm_jobs"].append({"id": job_id, "note": note})
    write_run_toml(results_root, run_id, data)
    return True


def purpose(results_root, run_id) -> str:
    """The text of run.md's "Why this run" section, without HTML comments."""
    path = run_dir(results_root, run_id) / "run.md"
    if not path.is_file():
        raise BenchError(f"no run record {run_id} ({path}); create it with: "
                         f"bench run new {run_id} --title \"...\"")
    text = path.read_text()
    if PURPOSE_HEADING not in text:
        return ""
    section = text.split(PURPOSE_HEADING, 1)[1]
    section = re.split(r"^## ", section, maxsplit=1, flags=re.M)[0]
    return _COMMENT.sub("", section).strip()


def require_ready(results_root, run_id) -> None:
    """Refuse saving into a run whose purpose is not documented yet."""
    load_run(results_root, run_id)
    path = run_dir(results_root, run_id) / "run.md"
    if PURPOSE_TODO in (path.read_text() if path.is_file() else "") or not purpose(
            results_root, run_id):
        raise BenchError(f"run {run_id}: fill in \"{PURPOSE_HEADING}\" in {path} "
                         "(and remove the TODO line) before saving results into it")


def _run_ids(results_root) -> list[str]:
    root = Path(results_root) / "runs"
    if not root.is_dir():
        return []
    return sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))


def _check_bundle_id(bid) -> str:
    parts = bid.split("/") if isinstance(bid, str) else []
    if len(parts) != 3:
        raise BenchError(f"bundle id must be <dataset>/<caller>/<version>, not {bid!r}")
    return bundle_id(*parts)


def _manifest(results_root, bid) -> dict:
    path = Path(results_root) / "bundles" / bid / "manifest.json"
    if not path.is_file():
        raise BenchError(f"no bundle {bid} ({path})")
    return json.loads(path.read_text())


def link_bundles(results_root, run_id, bids, config_path: str | None = None) -> list[str]:
    """List existing bundles in run.toml (bundles are not modified); all or nothing."""
    data = load_run(results_root, run_id)
    others = {other: load_run(results_root, other)["bundles"]
              for other in _run_ids(results_root) if other != run_id}
    lines, new = [], []
    for bid in bids:
        bid = _check_bundle_id(bid)
        manifest = _manifest(results_root, bid)
        if manifest.get("run_id", run_id) != run_id:
            raise BenchError(f"{bid} has run_id {manifest['run_id']}; it belongs to that run")
        owner = next((o for o, listed in others.items() if bid in listed), None)
        if owner:
            raise BenchError(f"{bid} is already listed in run {owner}")
        if bid in data["bundles"] or bid in new:
            lines.append(f"skip (listed) {bid}")
            continue
        new.append(bid)
        lines.append(f"linked {bid}")
    changed = bool(new)
    data["bundles"] += new
    if config_path and config_path not in data["configs"]:
        data["configs"].append(config_path)
        changed = True
    if changed:
        write_run_toml(results_root, run_id, data)
    return lines


def check_runs(results_root) -> list[str]:
    """Run/bundle linkage errors (empty list: consistent)."""
    errors = []
    listed: dict[str, list[str]] = {}
    for run_id in _run_ids(results_root):
        try:
            check_run_id(run_id)
            data = load_run(results_root, run_id)
        except BenchError as exc:
            errors.append(f"run {run_id}: {exc}")
            continue
        if data["id"] != run_id:
            errors.append(f"run {run_id}: run.toml id {data['id']!r} does not match "
                          "its directory")
        for bid in data["bundles"]:
            listed.setdefault(bid, []).append(run_id)
            if not (Path(results_root) / "bundles" / str(bid) / "manifest.json").is_file():
                errors.append(f"run {run_id} lists {bid}, which does not exist")
    bundles_root = Path(results_root) / "bundles"
    for bundle_dir in iter_bundles(results_root):
        bid = bundle_dir.relative_to(bundles_root).as_posix()
        owners = listed.get(bid, [])
        manifest = json.loads((bundle_dir / "manifest.json").read_text())
        if not owners:
            errors.append(f"{bid} is not listed in any run record")
        elif len(owners) > 1:
            errors.append(f"{bid} is listed in more than one run record: {', '.join(owners)}")
        elif "run_id" in manifest and manifest["run_id"] != owners[0]:
            errors.append(f"{bid} has run_id {manifest['run_id']} but is listed in run "
                          f"{owners[0]}")
    return errors


def show_run(results_root, run_id) -> list[str]:
    """Title, purpose, configs, SLURM jobs, and one table row per listed bundle."""
    data = load_run(results_root, run_id)
    lines = [f"{data['title']} ({run_id})", "", "Why this run:"]
    lines += ["  " + line for line in purpose(results_root, run_id).splitlines()]
    lines.append("")
    lines += [f"config: {c}" for c in data["configs"]]
    lines += [f"slurm job: {j.get('id')}" + (f"  {j['note']}" if j.get("note") else "")
              for j in data["slurm_jobs"]]
    header = ("dataset", "caller", "version", "tier", "dirty", "params", "samples", "run_date")
    rows = []
    for bid in data["bundles"]:
        m = _manifest(results_root, bid)
        prov = m.get("provenance", {})
        sha = prov.get("params_sha256") or params_sha256(
            caller_params(prov.get("caller_config", {})))
        rows.append((m["dataset"], m["caller"], m["version"], m["tier"],
                     str(m["dirty"]).lower(), sha[:12], str(len(m["samples"])),
                     m.get("run_date", "-")))
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]

    def fmt(row):
        return "  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip()
    lines += ["", fmt(header), fmt(tuple("-" * w for w in widths)), *map(fmt, rows)]
    return lines
