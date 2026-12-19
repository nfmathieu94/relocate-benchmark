# bench/prune.py
"""bench prune: delete a run's sample intermediates once its bundles are verified (design §6).

For every bundle listed in results/runs/<id>/run.toml and every sample of that bundle,
the sample run dir is provenance.work_dir/<sample>. A sample is pruned only if all checks
pass; otherwise it is skipped with a reason (never partially):

- the bundle validates and its stored calls match calls_sha256;
- the run dir holds a regular .run_complete file (the caller finished);
- the run dir is a real directory (no symlinked path component), strictly inside
  realpath(--source-root), and neither inside nor containing a protected root
  (config/protected_runs.toml, entries relative to --source-root);
- its calls.normalized.tsv is a regular file with sha256 == calls_sha256[sample];
- the bundle's native/ files all match native_sha256 and none is unlisted (native_errors);
  every native file of the sample is in the run dir with that sha256 (a bundle without
  native_sha256 needs --allow-calls-only);
- no required keep glob was unmatched for the sample when saved (native_keep.unmatched),
  unless --allow-incomplete-keep.

A bundle imported from calls_template files (bench import-legacy; provenance
calls_template, no work_dir) is skipped whole: it has no run dir, and the external files
it was read from are never deleted.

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
from bench.runs import check_bundle_id, load_run, run_lock, write_run_toml

PROTECTED_CONFIG = "config/protected_runs.toml"
TOMBSTONE = "PRUNED.json"
KEEP_TOP = frozenset({"calls.normalized.tsv", ".run_complete", "caller_version.json",
                      "provenance.txt", "replay_source.txt", "frozen_source.tsv", TOMBSTONE})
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
    bytes: int = 0         # freed: files with no other hard link
    apparent: int = 0      # sum of sizes of everything removed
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
    try:
        r = _run(cmd, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise BenchError("squeue timed out after 120 s; cannot check the run's SLURM jobs "
                         "(try again later)") from None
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
    if not _regular_file(sample_dir, ".run_complete"):
        return (".run_complete is missing (or not a regular file): the sample's run did "
                "not finish, so its run dir is not pruned")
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


def _walk(sample_dir: Path, *, delete: bool) -> tuple[int, int, int]:
    """(freed bytes, apparent bytes, entries) for the files and symlinks below sample_dir
    except KEEP_TOP; deletes them and the emptied directories when delete is true. Never
    follows a symlink. Freed bytes count only entries with no other hard link
    (st_nlink == 1), so it is a lower bound; apparent bytes count every size."""
    top = str(sample_dir)
    freed = apparent = count = 0

    def remove(path: str) -> None:
        nonlocal freed, apparent, count
        st = os.lstat(path)
        apparent += st.st_size
        freed += st.st_size if st.st_nlink == 1 else 0
        count += 1
        if delete:
            os.unlink(path)

    for dirpath, dirnames, filenames in os.walk(top, topdown=False, followlinks=False,
                                                onerror=_raise):
        for name in filenames:
            if not (dirpath == top and name in KEEP_TOP):
                remove(os.path.join(dirpath, name))
        for name in dirnames:
            path = os.path.join(dirpath, name)
            if os.path.islink(path):       # a symlink to a directory: not walked
                remove(path)
            elif delete:
                os.rmdir(path)
    return freed, apparent, count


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


def _source_root_problem(manifest: dict, src_real: str) -> str | None:
    saved = manifest["provenance"].get("source_root")
    if not isinstance(saved, str) or not os.path.isabs(saved):
        return f"provenance.source_root {saved!r} is not an absolute path"
    if os.path.realpath(saved) != src_real:
        return (f"saved from source root {saved}; pass --source-root {saved} "
                f"(not {src_real}) so protected roots resolve against it")
    return None


def _calls_template_problem(manifest: dict, bid: str) -> str | None:
    """A bundle whose calls were read in place from calls_template files has no run dir:
    there is nothing to prune, and its external files are never touched."""
    template = manifest["provenance"].get("calls_template")
    if template is None:
        return None
    return (f"bundle {bid} was imported from calls_template files ({template}), not from "
            "a benchmark run dir; nothing to prune (external files are never touched)")


def select_bundles(bundles: list[str], run_id: str, datasets: list[str] | None
                   ) -> tuple[list[str], list[str]]:
    """Split a run's bundle ids into (selected, not selected) by dataset.

    datasets None selects every bundle. A dataset with no bundle in the run refuses, so a
    typo never silently prunes nothing (or, worse, is mistaken for a full selection).
    """
    if datasets is None:
        return list(bundles), []
    present = {check_bundle_id(b).split("/")[0] for b in bundles}
    for d in datasets:
        if d not in present:
            raise BenchError(f"run {run_id} has no bundle of dataset {d!r} "
                             f"(its datasets: {', '.join(sorted(present))})")
    selected = [b for b in bundles if b.split("/")[0] in datasets]
    return selected, [b for b in bundles if b not in selected]


def plan(results_root, run_id, *, source_root, protected: list[str],
         allow_calls_only: bool = False, allow_incomplete_keep: bool = False,
         datasets: list[str] | None = None) -> list[SampleResult]:
    """Check every sample of every bundle in the run; nothing is changed.

    A bundle saved from another source root is skipped whole (protected roots are relative
    to the source root, so a broader --source-root must not widen what may be deleted). A
    run dir listed by two bundles is checked once, for the first bundle in run.toml.
    datasets limits the check to bundles of those datasets (others are not looked at).
    """
    data = load_run(results_root, run_id)
    if not data["bundles"]:
        raise BenchError(f"run {run_id} lists no bundles; nothing to prune")
    bundles, _ = select_bundles(data["bundles"], run_id, datasets)
    src_real = os.path.realpath(source_root)
    prot = {e: os.path.realpath(os.path.join(src_real, e)) for e in protected}
    covered: dict[str, str] = {}
    results = []
    for bid in bundles:
        bid = check_bundle_id(bid)
        bundle_dir = Path(results_root) / "bundles" / bid
        manifest, problem = _bundle_problem(bundle_dir, bid, run_id)
        if not problem:
            problem = _calls_template_problem(manifest, bid)
        if not problem:
            problem = _source_root_problem(manifest, src_real)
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
            real = os.path.realpath(sample_dir)
            if real in covered:
                result.reason = f"run dir {real} already covered by {covered[real]}"
                continue
            covered[real] = bid
            if os.path.lexists(os.path.join(sample_dir, TOMBSTONE)):
                result.status = "already-pruned"
                continue
            try:
                problem = _sample_problem(manifest, bundle_dir, sample, Path(sample_dir),
                                          allow_calls_only, allow_incomplete_keep)
                if not problem:
                    result.bytes, result.apparent, result.files = _walk(Path(sample_dir),
                                                                        delete=False)
            except OSError as exc:
                problem = f"cannot read the run dir: {exc}"
            if problem:
                result.reason = problem
                continue
            result.status = "would-prune"
    return results


def _sizes(r: SampleResult) -> str:
    size = format_bytes(r.bytes)
    if r.apparent != r.bytes:
        size += f" (apparent {format_bytes(r.apparent)}; hard-linked files not counted)"
    return size


def _report(results: list[SampleResult], yes: bool, out) -> None:
    for r in results:
        label = f"{r.bundle} {r.sample}"
        if r.status == "skip":
            out(f"skip {label}: {r.reason}")
        elif r.status == "already-pruned":
            out(f"already pruned {label} ({r.path}/{TOMBSTONE})")
        elif r.status == "would-prune" and not yes:
            out(f"would prune {label}: would free {_sizes(r)} ({r.files} files) in {r.path}")


def _delete(results: list[SampleResult], run_id: str, date: str, out) -> None:
    for r in results:
        if r.status != "would-prune":
            continue
        label = f"{r.bundle} {r.sample}"
        try:
            r.bytes, r.apparent, r.files = _walk(Path(r.path), delete=True)
            _write_tombstone(Path(r.path), {"date": date, "run": run_id, "bundle": r.bundle,
                                            "sample": r.sample, "bytes_freed": r.bytes,
                                            "apparent_bytes": r.apparent,
                                            "files_removed": r.files})
        except OSError as exc:
            r.status, r.reason = "failed", str(exc)
            out(f"FAILED {label}: {exc} (partly deleted; no {TOMBSTONE} written; "
                "inspect it by hand)")
            continue
        r.status = "pruned"
        out(f"pruned {label}: freed {_sizes(r)} ({r.files} files)")


def prune_run(results_root, run_id, *, source_root=".", protected_config=PROTECTED_CONFIG,
              yes: bool = False, allow_calls_only: bool = False, no_slurm_check: bool = False,
              allow_incomplete_keep: bool = False, datasets: list[str] | None = None,
              out: Callable[[str], None] = print) -> list[SampleResult]:
    """Dry run (default) or, with yes, delete verified intermediates; return per-sample
    results (status skip / already-pruned / would-prune / pruned / failed).

    With yes, the run lock is held from planning through deletion and the run.toml
    append, so a second prune (or a save into the run) waits, then refuses. The appended
    prunes entry is {date, samples, bytes_freed, files_removed[, failed]}. A dry run
    takes no lock and changes nothing. datasets (bench prune --dataset) restricts both
    to bundles of those datasets.
    """
    protected = load_protected(protected_config)
    data = load_run(results_root, run_id)
    jobs = [j["id"] for j in data["slurm_jobs"]]
    check_slurm(jobs, no_slurm_check)
    _, left_out = select_bundles(data["bundles"], run_id, datasets)
    if left_out:
        out(f"{len(left_out)} bundle(s) of other datasets not selected "
            f"(--dataset {' '.join(datasets)}): {', '.join(left_out)}")
    kwargs = dict(source_root=source_root, protected=protected,
                  allow_calls_only=allow_calls_only,
                  allow_incomplete_keep=allow_incomplete_keep, datasets=datasets)
    if not yes:
        results = plan(results_root, run_id, **kwargs)
        _report(results, False, out)
        done = [r for r in results if r.status == "would-prune"]
        out(f"total: would free {format_bytes(sum(r.bytes for r in done))} in {len(done)} "
            f"sample(s){_tail(results)}. Dry run: nothing was changed; rerun with --yes "
            "to delete")
        return results
    date = _now()
    with run_lock(results_root, run_id):
        results = plan(results_root, run_id, **kwargs)
        _report(results, True, out)
        _delete(results, run_id, date, out)
        done = [r for r in results if r.status == "pruned"]
        failed = [r for r in results if r.status == "failed"]
        if done or failed:
            data = load_run(results_root, run_id)
            entry = {"date": date, "samples": [f"{r.bundle}/{r.sample}" for r in done],
                     "bytes_freed": sum(r.bytes for r in done),
                     "files_removed": sum(r.files for r in done)}
            if failed:
                entry["failed"] = [{"sample": f"{r.bundle}/{r.sample}", "reason": r.reason}
                                   for r in failed]
            data["prunes"].append(entry)
            write_run_toml(results_root, run_id, data)
    out(f"total: freed {format_bytes(sum(r.bytes for r in done))} in {len(done)} "
        f"sample(s){_tail(results)}")
    return results


def _tail(results: list[SampleResult]) -> str:
    counts = {k: sum(r.status == k for r in results)
              for k in ("skip", "already-pruned", "failed")}
    return (f"; {counts['skip']} skipped, {counts['already-pruned']} already pruned"
            + (f", {counts['failed']} FAILED" if counts["failed"] else ""))


def exit_code(results: list[SampleResult]) -> int:
    """0 if every sample was (or would be) pruned or was already pruned; 2 if any was
    skipped or failed."""
    return 2 if any(r.status in ("skip", "failed") for r in results) else 0
