# bench/prune.py
"""bench prune: delete a run's sample intermediates once its bundles are verified (design §6).

For every bundle listed in results/runs/<id>/run.toml and every sample of that bundle,
the sample run dir is provenance.work_dir/<sample>. A sample is pruned only if all checks
pass; otherwise it is skipped with a reason (never partially):

- the bundle validates and its stored calls match calls_sha256;
- the run dir is a real directory (no symlinked path component), strictly inside
  realpath(--source-root), and neither inside nor containing a protected root
  (config/protected_runs.toml, entries relative to --source-root);
- its calls.normalized.tsv is a regular file with sha256 == calls_sha256[sample];
- the bundle's native/ files all match native_sha256 and none is unlisted (native_errors);
  every native file of the sample is in the run dir with that sha256 (a bundle without
  native_sha256 needs --allow-calls-only);
- no required keep glob was unmatched for the sample when saved (native_keep.unmatched),
  unless --allow-incomplete-keep.

Before anything, the run's SLURM jobs must have left the queue (squeue), or squeue must be
missing and --no-slurm-check given. Deleting never follows symlinks: symlinks are unlinked,
directories removed bottom-up. Kept at the top level: KEEP_TOP. A PRUNED.json tombstone
makes reruns report the sample as already pruned.
"""
from __future__ import annotations

import datetime
import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from bench.io import BenchError, json_bytes, read_content, sha256_bytes
from bench.manifest import native_errors, read_manifest, validate_manifest
from bench.runs import _check_bundle_id, load_run, run_lock, write_run_toml

PROTECTED_CONFIG = "config/protected_runs.toml"
TOMBSTONE = "PRUNED.json"
KEEP_TOP = frozenset({"calls.normalized.tsv", ".run_complete", "caller_version.json",
                      "provenance.txt", TOMBSTONE})
_INVALID_JOB = "Invalid job id specified"
# indirection for tests
_which = shutil.which
_run = subprocess.run


@dataclass
class SampleResult:
    bundle: str
    sample: str
    path: str
    status: str            # skip | already-pruned | would-prune | pruned | failed
    reason: str = ""
    bytes: int = 0
    files: int = 0


def format_bytes(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    value = float(n)
    for unit in ("KiB", "MiB", "GiB", "TiB", "PiB"):
        value /= 1024
        if value < 1024 or unit == "PiB":
            return f"{value:.1f} {unit}"
    raise AssertionError("unreachable")


def load_protected(path) -> list[str]:
    """Protected run roots (relative to the source root) from config/protected_runs.toml."""
    path = Path(path)
    if not path.is_file():
        raise BenchError(f"no protected-runs config {path}; bench prune refuses to run "
                         "without it (it lists run dirs that must never be deleted)")
    try:
        data = tomllib.loads(path.read_text())
    except tomllib.TOMLDecodeError as exc:
        raise BenchError(f"{path}: invalid TOML: {exc}") from exc
    entries = data.get("protected")
    if not isinstance(entries, list) or not all(isinstance(e, str) and e.strip()
                                                for e in entries):
        raise BenchError(f"{path}: 'protected' must be a list of non-empty strings")
    for entry in entries:
        if PurePosixPath(entry).is_absolute() or ".." in PurePosixPath(entry).parts:
            raise BenchError(f"{path}: protected entry {entry!r} must be relative to the "
                             "source root, without '..'")
    return entries


def check_slurm(job_ids: list[str], no_slurm_check: bool) -> None:
    """Refuse while any listed SLURM job is queued or running.

    squeue reports "Invalid job id specified" (exit 1) when none of the ids is known any
    more (finished and purged): that counts as none queued. Any other squeue failure
    refuses. Without squeue, --no-slurm-check is required (even with no jobs listed).
    """
    if _which("squeue") is None:
        if no_slurm_check:
            return
        raise BenchError("squeue not found: cannot check that the run's SLURM jobs "
                         f"({', '.join(job_ids) or 'none listed'}) have finished; if they "
                         "have, pass --no-slurm-check")
    if not job_ids:
        return
    cmd = ["squeue", "-h", "-j", ",".join(job_ids), "-o", "%i"]
    r = _run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        if _INVALID_JOB in (r.stderr or "") and not (r.stdout or "").strip():
            return
        raise BenchError(f"squeue failed (exit {r.returncode}): "
                         f"{(r.stderr or '').strip()}; cannot check the run's SLURM jobs")
    active = [line.strip() for line in (r.stdout or "").splitlines() if line.strip()]
    if active:
        raise BenchError("SLURM jobs of this run are still queued or running: "
                         + ", ".join(active) + "; prune after they finish")


def _inside(child: str, parent: str) -> bool:
    return os.path.commonpath([child, parent]) == parent


def _path_problem(sample_dir: str, src_real: str, protected: dict[str, str]) -> str | None:
    if not os.path.lexists(sample_dir):
        return f"run dir {sample_dir} does not exist"
    real = os.path.realpath(sample_dir)
    if real != os.path.normpath(sample_dir):
        return f"run dir {sample_dir} has a symlinked path component (resolves to {real})"
    if not os.path.isdir(real):
        return f"run dir {sample_dir} is not a directory"
    if real == src_real or not _inside(real, src_real):
        return f"run dir {real} is outside the source root {src_real}"
    for entry, prot in protected.items():
        if _inside(real, prot):
            return f"run dir {real} is under protected root {entry} ({PROTECTED_CONFIG})"
        if _inside(prot, real):
            return f"run dir {real} contains protected root {entry} ({PROTECTED_CONFIG})"
    return None


def _regular_file(root: Path, rel: str) -> bool:
    """True if root/rel exists as a regular file reached without any symlink below root."""
    path = root
    try:
        for part in PurePosixPath(rel).parts:
            path = path / part
            mode = os.lstat(path).st_mode
            if stat.S_ISLNK(mode):
                return False
    except FileNotFoundError:
        return False
    return stat.S_ISREG(mode)


def _file_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _bundle_problem(bundle_dir: Path, bid: str, run_id: str) -> tuple[dict | None, str | None]:
    path = bundle_dir / "manifest.json"
    if not path.is_file():
        return None, f"bundle {bid} does not exist ({path})"
    try:
        manifest = read_manifest(path)
    except BenchError as exc:
        return None, str(exc)
    errors = validate_manifest(manifest)
    if errors:
        return None, f"bundle {bid} has an invalid manifest: " + "; ".join(errors)
    if manifest["bundle_id"] != bid:
        return None, f"bundle {bid} manifest says bundle_id {manifest['bundle_id']}"
    if manifest.get("run_id", run_id) != run_id:
        return None, f"bundle {bid} belongs to run {manifest['run_id']}"
    errors = native_errors(bundle_dir, manifest)
    if errors:
        return None, f"bundle {bid} native files fail verification: " + "; ".join(errors)
    return manifest, None


def _sample_problem(manifest: dict, bundle_dir: Path, sample: str, sample_dir: Path,
                    allow_calls_only: bool, allow_incomplete_keep: bool) -> str | None:
    """Content checks (after the path checks): calls, keep-list misses, native files.

    The bundle's own native files were verified already (native_errors)."""
    want = manifest["calls_sha256"][sample]
    stored = bundle_dir / "calls" / f"{sample}.tsv.gz"
    if not stored.is_file() or sha256_bytes(read_content(stored)) != want:
        return f"bundle calls/{sample}.tsv.gz is missing or differs from calls_sha256"
    calls = sample_dir / "calls.normalized.tsv"
    if not _regular_file(sample_dir, "calls.normalized.tsv"):
        return "calls.normalized.tsv is missing or not a regular file"
    if _file_sha(calls) != want:
        return "calls.normalized.tsv differs from the bundle (calls_sha256)"
    native = manifest["provenance"].get("native_sha256")
    if native is None:
        if allow_calls_only:
            return None
        return ("bundle keeps no native outputs (saved without a keep list); "
                "pass --allow-calls-only to prune with calls only")
    keep = manifest["provenance"].get("native_keep")
    if isinstance(keep, dict) and not allow_incomplete_keep:
        missed = [g for g in (keep.get("unmatched") or {}).get(sample, [])
                  if not str(g).startswith("?")]
        if missed:
            return ("required keep globs matched nothing when saved (" + ", ".join(missed)
                    + "); pass --allow-incomplete-keep to prune anyway")
    for rel, digest in sorted(native[sample].items()):
        if not _regular_file(sample_dir, rel):
            return f"native file {rel} is missing from the run dir (or is not a regular file)"
        if _file_sha(sample_dir / rel) != digest:
            return f"native file {rel} in the run dir differs from the bundle's copy"
    return None


def _raise(exc: OSError) -> None:
    raise exc


def _walk(sample_dir: Path, *, delete: bool) -> tuple[int, int]:
    """Bytes and entries (files, symlinks) below sample_dir except KEEP_TOP; delete them
    and the emptied directories when delete is true. Never follows a symlink."""
    top = str(sample_dir)
    total = count = 0
    for dirpath, dirnames, filenames in os.walk(top, topdown=False, followlinks=False,
                                                onerror=_raise):
        for name in filenames:
            if dirpath == top and name in KEEP_TOP:
                continue
            path = os.path.join(dirpath, name)
            total += os.lstat(path).st_size
            count += 1
            if delete:
                os.unlink(path)
        for name in dirnames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):       # a symlink to a directory: not walked
                total += os.lstat(path).st_size
                count += 1
                if delete:
                    os.unlink(path)
            elif delete:
                os.rmdir(path)
    return total, count


def _write_tombstone(sample_dir: Path, record: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=sample_dir, prefix=f".{TOMBSTONE}.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(json_bytes(record))
        os.replace(tmp, sample_dir / TOMBSTONE)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def plan(results_root, run_id, *, source_root, protected: list[str],
         allow_calls_only: bool = False, allow_incomplete_keep: bool = False
         ) -> list[SampleResult]:
    """Check every sample of every bundle in the run; nothing is changed."""
    data = load_run(results_root, run_id)
    if not data["bundles"]:
        raise BenchError(f"run {run_id} lists no bundles; nothing to prune")
    src_real = os.path.realpath(source_root)
    prot = {e: os.path.realpath(os.path.join(src_real, e)) for e in protected}
    results = []
    for bid in data["bundles"]:
        bid = _check_bundle_id(bid)
        bundle_dir = Path(results_root) / "bundles" / bid
        manifest, problem = _bundle_problem(bundle_dir, bid, run_id)
        if problem:
            results.append(SampleResult(bid, "*", str(bundle_dir), "skip", problem))
            continue
        work_dir = manifest["provenance"].get("work_dir")
        for sample in manifest["samples"]:
            if not isinstance(work_dir, str) or not os.path.isabs(work_dir):
                results.append(SampleResult(bid, sample, str(work_dir), "skip",
                                            f"provenance.work_dir {work_dir!r} is not an "
                                            "absolute path"))
                continue
            sample_dir = os.path.normpath(os.path.join(work_dir, sample))
            result = SampleResult(bid, sample, sample_dir, "skip")
            results.append(result)
            problem = _path_problem(sample_dir, src_real, prot)
            if problem:
                result.reason = problem
                continue
            if os.path.lexists(os.path.join(sample_dir, TOMBSTONE)):
                result.status = "already-pruned"
                continue
            problem = _sample_problem(manifest, bundle_dir, sample, Path(sample_dir),
                                      allow_calls_only, allow_incomplete_keep)
            if problem:
                result.reason = problem
                continue
            result.bytes, result.files = _walk(Path(sample_dir), delete=False)
            result.status = "would-prune"
    return results


def prune_run(results_root, run_id, *, source_root=".", protected_config=PROTECTED_CONFIG,
              yes: bool = False, allow_calls_only: bool = False, no_slurm_check: bool = False,
              allow_incomplete_keep: bool = False,
              out: Callable[[str], None] = print) -> list[SampleResult]:
    """Dry run (default) or, with yes, delete verified intermediates; return per-sample
    results. With yes, appends {date, samples, bytes_freed, files_removed} to run.toml
    prunes (under the run lock) when anything was pruned."""
    protected = load_protected(protected_config)
    jobs = [str(j.get("id")) for j in load_run(results_root, run_id)["slurm_jobs"]
            if isinstance(j, dict)]
    check_slurm(jobs, no_slurm_check)
    results = plan(results_root, run_id, source_root=source_root, protected=protected,
                   allow_calls_only=allow_calls_only,
                   allow_incomplete_keep=allow_incomplete_keep)
    date = _now()
    failed = []
    for r in results:
        label = f"{r.bundle} {r.sample}"
        if r.status == "skip":
            out(f"skip {label}: {r.reason}")
        elif r.status == "already-pruned":
            out(f"already pruned {label} ({r.path}/{TOMBSTONE})")
        elif not yes:
            out(f"would prune {label}: would free {format_bytes(r.bytes)} "
                f"({r.files} files) in {r.path}")
        else:
            try:
                r.bytes, r.files = _walk(Path(r.path), delete=True)
                _write_tombstone(Path(r.path), {"date": date, "run": run_id,
                                                "bundle": r.bundle, "sample": r.sample,
                                                "bytes_freed": r.bytes,
                                                "files_removed": r.files})
            except OSError as exc:
                r.status, r.reason = "failed", str(exc)
                failed.append(r)
                out(f"FAILED {label}: {exc} (partly deleted; no {TOMBSTONE} written)")
                continue
            r.status = "pruned"
            out(f"pruned {label}: freed {format_bytes(r.bytes)} ({r.files} files)")
    done = [r for r in results if r.status in ("pruned", "would-prune")]
    total = sum(r.bytes for r in done)
    skipped = sum(r.status == "skip" for r in results)
    already = sum(r.status == "already-pruned" for r in results)
    tail = f"; {skipped} skipped, {already} already pruned"
    if not yes:
        out(f"total: would free {format_bytes(total)} in {len(done)} sample(s){tail}. "
            "Dry run: nothing was changed; rerun with --yes to delete")
        return results
    if done:
        with run_lock(results_root, run_id):
            data = load_run(results_root, run_id)
            data["prunes"].append({"date": date,
                                   "samples": [f"{r.bundle}/{r.sample}" for r in done],
                                   "bytes_freed": total,
                                   "files_removed": sum(r.files for r in done)})
            write_run_toml(results_root, run_id, data)
    out(f"total: freed {format_bytes(total)} in {len(done)} sample(s){tail}")
    if failed:
        raise BenchError(f"{len(failed)} sample(s) failed part way: "
                         + ", ".join(f"{r.bundle} {r.sample}" for r in failed)
                         + "; inspect them by hand (they have no PRUNED.json)")
    return results
