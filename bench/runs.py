"""Run records: why a benchmark run was made, and which bundles it produced.

results/runs/<id>/run.md    human: why this run, how it differs, what it should determine
results/runs/<id>/run.toml  machine: id, title, created, configs, slurm_jobs, bundles, prunes

Caller versions, parameters and datasets are not duplicated here; `show_run`
derives them from the listed bundles' manifests. Every bundle belongs to exactly
one run (`check_runs`).
"""
from __future__ import annotations

import datetime
import json
import os
import re
import socket
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

from bench.io import BenchError, read_content, sha256_bytes, staged_dir, write_files
from bench.datasets import load_dataset
from bench.manifest import (RUN_ID, bundle_id, caller_params, gz_problem, kept_file_errors,
                            params_sha256, read_manifest, validate_manifest)
from bench.rescore import iter_bundles

PURPOSE_TODO = "<!-- TODO: describe why this run exists -->"
PURPOSE_HEADING = "## Why this run"
TOML_KEYS = ("id", "title", "created", "configs", "slurm_jobs", "bundles", "prunes")
_JOB_ID = re.compile(r"^[0-9]+(_[0-9]+)?$")
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
LOCK_NAME = ".run.lock"
LOCK_TIMEOUT = 30.0   # seconds to wait for another writer's lock
LOCK_POLL = 0.1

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


def _toml_value(value, inline: bool = False) -> str:
    """TOML text for value. Top-level lists get one element per line; lists inside a
    table (inline=True) stay on one line, so each prunes entry is one line."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        # JSON string escapes are valid TOML; TOML also forbids a raw DEL (0x7f)
        return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
    if isinstance(value, list):
        if not value:
            return "[]"
        if inline:
            return "[" + ", ".join(_toml_value(v, inline=True) for v in value) + "]"
        return "[\n" + "".join(f"  {_toml_value(v)},\n" for v in value) + "]"
    if isinstance(value, dict):
        items = []
        for k, v in value.items():
            key = k if _BARE_KEY.fullmatch(k) else _toml_value(k)
            items.append(f"{key} = {_toml_value(v, inline=True)}")
        return "{" + ", ".join(items) + "}"
    raise BenchError(f"cannot write {type(value).__name__} to run.toml")


def toml_bytes(data: dict) -> bytes:
    lines = [f"{k} = {_toml_value(data[k])}" for k in TOML_KEYS if k in data]
    lines += [f"{k} = {_toml_value(v)}" for k, v in data.items() if k not in TOML_KEYS]
    return ("\n".join(lines) + "\n").encode()


def write_run_toml(results_root, run_id, data: dict) -> None:
    """Replace run.toml atomically after checking that it parses back to data.

    Writes a unique temporary sibling (mkstemp), fsyncs it, then os.replace. Callers
    that read-modify-write hold run_lock().
    """
    directory = run_dir(results_root, run_id)
    try:
        payload = toml_bytes(data)
        ok = tomllib.loads(payload.decode()) == data
    except (UnicodeError, tomllib.TOMLDecodeError):
        ok = False
    if not ok:
        raise BenchError(f"run {run_id}: run.toml would not round trip (a value cannot be "
                         "written as TOML, e.g. a lone surrogate); nothing was written")
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".run.toml.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o666 & ~_umask())
        os.replace(tmp, directory / "run.toml")
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


@contextmanager
def run_lock(results_root, run_id):
    """Hold results/runs/<id>/.run.lock (O_CREAT|O_EXCL, safe on network file systems).

    Waits up to LOCK_TIMEOUT seconds for another writer, then refuses. The lock file
    records pid, host and time; it is removed on exit (only by its owner).
    """
    directory = run_dir(results_root, run_id)
    load_run(results_root, run_id)  # the run must exist before we lock it
    path = directory / LOCK_NAME
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            break
        except FileExistsError:
            if time.monotonic() >= deadline:
                try:
                    holder = path.read_text().strip() or "unknown holder"
                except OSError:
                    holder = "unknown holder"
                raise BenchError(
                    f"run {run_id} is locked ({holder}); waited {LOCK_TIMEOUT:g} s for "
                    f"{path}. Another bench command is probably running for this run (save, "
                    "run add-job/link, or prune --yes, which holds the lock while it deletes "
                    "and can take many minutes). Only if none is running (check that "
                    f"process) is the lock stale: remove it with: rm {path}") from None
            time.sleep(LOCK_POLL)
    stamp = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()
    mine = f"pid {os.getpid()} on {socket.gethostname()} at {stamp}\n"
    try:
        with os.fdopen(fd, "w") as fh:
            fh.write(mine)
        yield
    finally:
        _release_lock(path, mine)


def _release_lock(path: Path, mine: str) -> None:
    """Remove the lock only if it still holds our own line (re-read before unlink).

    If someone removed it as stale and another writer took it, it is not ours: leave
    it and warn.
    """
    try:
        current = path.read_text()
    except FileNotFoundError:
        return
    if current == mine:
        os.unlink(path)
        return
    print(f"WARNING: {path} no longer holds this process's lock ({mine.strip()}); it now "
          f"says {current.strip() or '(empty)'!r}; left in place", file=sys.stderr)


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
    # A hand-edited `created = 2026-12-17` parses as a TOML date: store it as the ISO
    # string bench writes. A date/time anywhere else is refused (bench never writes one).
    if isinstance(data["created"], (datetime.date, datetime.time)):
        data["created"] = data["created"].isoformat()
    where = _datetime_path(data)
    if where:
        raise BenchError(f"{path}: {where} is a TOML date/time value; write it as a quoted "
                         "string (only `created` may be an unquoted date/time)")
    for key in ("configs", "slurm_jobs", "bundles", "prunes"):
        if not isinstance(data[key], list):
            raise BenchError(f"{path}: {key} must be a list")
    for key in ("configs", "bundles"):
        bad = [v for v in data[key] if not isinstance(v, str)]
        if bad:
            raise BenchError(f"{path}: every {key} entry must be a string, not {bad[0]!r}")
    for job in data["slurm_jobs"]:
        if (not isinstance(job, dict) or not isinstance(job.get("id"), str)
                or not _JOB_ID.fullmatch(job["id"]) or not isinstance(job.get("note", ""), str)
                or set(job) - {"id", "note"}):
            raise BenchError(f"{path}: every slurm_jobs entry must be a table "
                             '{id = "<digits or digits_digits>", note = "<optional text>"}, '
                             f"not {job!r}")
    return data


def _datetime_path(value, where: str = "") -> str | None:
    """The key path of the first TOML date/time value in value, or None."""
    if isinstance(value, (datetime.date, datetime.time)):
        return where or "a value"
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = ((f"[{i}]", v) for i, v in enumerate(value))
    else:
        return None
    for key, v in items:
        sub = f"{where}{key}" if str(key).startswith("[") else (
            f"{where}.{key}" if where else str(key))
        found = _datetime_path(v, sub)
        if found:
            return found
    return None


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
    with run_lock(results_root, run_id):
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
    return read_manifest(path)


def _owner(results_root, run_id, bid) -> str | None:
    """The other run that lists bid (every run.toml must be readable)."""
    for other in _run_ids(results_root):
        if other != run_id and bid in load_run(results_root, other)["bundles"]:
            return other
    return None


def check_linkable(results_root, run_id, bid) -> None:
    """Refuse before saving bid into run_id: the run (and every other run) must be
    readable, and no other run may list bid."""
    load_run(results_root, run_id)
    owner = _owner(results_root, run_id, _check_bundle_id(bid))
    if owner:
        raise BenchError(f"{bid} is already listed in run {owner}")


def link_bundles(results_root, run_id, bids, config_path: str | None = None) -> list[str]:
    """List existing bundles in run.toml (bundles are not modified); all or nothing."""
    with run_lock(results_root, run_id):
        data = load_run(results_root, run_id)
        lines, new = [], []
        for bid in bids:
            bid = _check_bundle_id(bid)
            manifest = _manifest(results_root, bid)
            if manifest.get("run_id", run_id) != run_id:
                raise BenchError(f"{bid} has run_id {manifest['run_id']}; "
                                 "it belongs to that run")
            owner = _owner(results_root, run_id, bid)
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
    """Run/bundle linkage and kept-file (native/, time-v) integrity errors (empty list:
    consistent)."""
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
        for bid in sorted(set(data["bundles"]), key=data["bundles"].index):
            if data["bundles"].count(bid) > 1:
                errors.append(f"run {run_id} lists {bid} more than once")
            listed.setdefault(bid, []).append(run_id)
            if not (Path(results_root) / "bundles" / str(bid) / "manifest.json").is_file():
                errors.append(f"run {run_id} lists {bid}, which does not exist")
    bundles_root = Path(results_root) / "bundles"
    for bundle_dir in iter_bundles(results_root):
        bid = bundle_dir.relative_to(bundles_root).as_posix()
        owners = listed.get(bid, [])
        try:
            manifest = read_manifest(bundle_dir / "manifest.json")
        except BenchError as exc:
            errors.append(f"{bid}: {exc}")
            continue
        errors += [f"{bid}: {e}" for e in kept_file_errors(bundle_dir, manifest)]
        errors += [f"{bid}: {e}" for e in _truthless_errors(results_root, bundle_dir, manifest)]
        if not owners:
            errors.append(f"{bid} is not listed in any run record")
        elif len(owners) > 1:
            errors.append(f"{bid} is listed in more than one run record: {', '.join(owners)}")
        elif "run_id" in manifest and manifest["run_id"] != owners[0]:
            errors.append(f"{bid} has run_id {manifest['run_id']} but is listed in run "
                          f"{owners[0]}")
    return errors


def _dataset_truth(results_root, dataset) -> bool | None:
    """The registered dataset's truth flag (dataset.json "truth", default true), or None
    if the dataset is not registered."""
    path = Path(results_root) / "datasets" / str(dataset) / "dataset.json"
    if not path.is_file():
        return None
    return read_manifest(path).get("truth", True) is not False


def _truthless_errors(results_root, bundle_dir: Path, m: dict) -> list[str]:
    """A truthless bundle is never rescored, so check does what rescore --check does for
    scored bundles (manifest, calls checksums), plus: no scores/, a truthless dataset.
    A bundle without the flag must not belong to a truthless dataset."""
    dataset = m.get("dataset")
    try:
        truth = _dataset_truth(results_root, dataset)
    except BenchError as exc:
        return [f"dataset {dataset}: {exc}"]
    if not m.get("truthless"):
        return ([f"dataset {dataset} is truthless but the bundle is not"]
                if truth is False else [])
    errors = validate_manifest(m)
    if errors:
        return errors
    if (bundle_dir / "scores").exists():
        errors.append("a truthless bundle has no scores/")
    if truth is None:
        errors.append(f"dataset {dataset!r} is not registered")
    elif truth:
        errors.append(f"bundle is truthless but dataset {dataset} is not")
    else:
        try:
            registered = load_dataset(results_root, dataset)["samples"]
        except (BenchError, OSError) as exc:
            errors.append(f"dataset {dataset}: {exc}")
        else:
            if m["samples"] != registered:
                errors.append(f"samples differ from registered dataset {dataset}: "
                              f"{m['samples']} != {registered}")
    for s in m["samples"]:
        path = bundle_dir / "calls" / f"{s}.tsv.gz"
        if path.is_symlink() or not path.is_file():
            errors.append(f"calls/{s}.tsv.gz fails calls_sha256 (or is missing, or is "
                          "a symlink)")
        elif (problem := gz_problem(path)) is not None:
            errors.append(f"calls/{s}.tsv.gz is unreadable: {problem}")
        elif sha256_bytes(read_content(path)) != m["calls_sha256"][s]:
            errors.append(f"calls/{s}.tsv.gz fails calls_sha256")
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
            caller_params(prov.get("caller_config", {}), m["caller"]))
        rows.append((m["dataset"], m["caller"], m["version"], m["tier"],
                     str(m["dirty"]).lower(), sha[:12], str(len(m["samples"])),
                     m.get("run_date", "-")))
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]

    def fmt(row):
        return "  ".join(v.ljust(w) for v, w in zip(row, widths)).rstrip()
    lines += ["", fmt(header), fmt(tuple("-" * w for w in widths)), *map(fmt, rows)]
    return lines
