# bench/bundle.py
"""Save one finished caller run on one dataset as an immutable result bundle."""
from __future__ import annotations

import datetime
import json
import re
import stat
import string
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from bench.datasets import load_dataset
from bench.io import (BenchError, gz_bytes, json_bytes, parse_tsv, sha256_bytes,
                      staged_dir, tsv_bytes, write_files)
from bench.manifest import (SCHEMA_VERSION, TIERS, bundle_id, caller_params, check_name,
                            check_run_date, params_sha256, read_manifest, validate_manifest)
from bench.rescore import compute_scores, iter_bundles
from bench.runs import check_linkable, link_bundles, require_ready
from lib.caller_mode import adapter_dir, caller_mode
from lib.calls import NORMALIZED_HEADER, parse_characterized_txt, write_normalized


class BundleExists(BenchError):
    """The target bundle already exists (bundles are never overwritten)."""


RESERVED_PROVENANCE = ("caller_config", "run_scoring", "work_dir", "source_root",
                       "recorded_caller_version", "missing_resources", "benchmark_dirty",
                       "params_sha256", "native_sha256", "native_keep", "time_v_sha256",
                       "calls_template", "calls_files")
_RECORD_TYPES = {"caller": (str,), "version": (str, type(None)), "dirty": (bool,),
                 "caller_git_rev": (str, type(None)), "version_source": (str, type(None)),
                 "mode": (str,), "recorded_at": (str,)}
REPLAY_FULL_TIER = "replay/frozen runs measure replays or copies; save with --tier dev"
# Per-file cap for keep-list and time -v files copied into a bundle (design §6).
NATIVE_MAX_BYTES = 50 * 1024 * 1024


def _check_record(path: Path, record) -> None:
    if not isinstance(record, dict):
        raise BenchError(f"{path} must hold a JSON object, not {type(record).__name__}")
    for key, kinds in _RECORD_TYPES.items():
        if key in record and not isinstance(record[key], kinds):
            raise BenchError(f"{path}: {key} has wrong type {type(record[key]).__name__}")


def _recorded_utc(path: Path, stamp: str) -> datetime.datetime:
    try:
        when = datetime.datetime.fromisoformat(stamp)
    except ValueError:
        when = None
    if when is None or when.utcoffset() is None:
        raise BenchError(f"{path}: recorded_at must be an ISO timestamp with a time zone, "
                         f"not {stamp!r}")
    return when.astimezone(datetime.timezone.utc)


def read_caller_version(res_dir: Path, samples: list[str]) -> tuple[dict | None, str | None]:
    """Return (the run's recorded caller version, run date), or (None, None) if none.

    Each sample's record carries its own recorded_at, so it is left out of the
    comparison and of the returned record; the run date is the earliest
    recorded_at as a UTC date (None if no record has one).
    mode is not part of the version identity either (older records have none): the
    returned record's mode is the one mode seen, or the sorted modes joined by ","
    when samples differ (never "run" then, so full tier refuses it).
    """
    found = {}
    stamps: list[datetime.datetime] = []
    modes: set[str] = set()
    for s in samples:
        path = res_dir / f"{s}.caller_version.json"
        if path.is_file():
            try:
                record = json.loads(path.read_text())
            except json.JSONDecodeError as exc:
                raise BenchError(f"{path} is not valid JSON: {exc}") from exc
            _check_record(path, record)
            if "recorded_at" in record:
                stamps.append(_recorded_utc(path, record.pop("recorded_at")))
            if "mode" in record:
                modes.add(record.pop("mode"))
            found[s] = record
    if not found:
        return None, None
    missing = [s for s in samples if s not in found]
    if missing:
        raise BenchError("caller_version.json missing for: " + ", ".join(missing))
    if len({json.dumps(v, sort_keys=True) for v in found.values()}) != 1:
        raise BenchError("samples were run with different caller versions; "
                         "rerun them with one version before saving")
    record = next(iter(found.values()))
    if modes:
        record["mode"] = ",".join(sorted(modes))
    return record, (min(stamps).date().isoformat() if stamps else None)


def _check_missing_resources(missing_resources, samples: list[str]) -> dict[str, str]:
    """Validate recorded exceptions (sample -> reason) for samples without resource rows."""
    if missing_resources is None:
        return {}
    if not isinstance(missing_resources, dict):
        raise BenchError("missing_resources must map sample -> reason")
    unknown = sorted(k for k in missing_resources if k not in samples)
    if unknown:
        raise BenchError("missing_resources: not a registered sample: " + ", ".join(unknown))
    for sample, reason in missing_resources.items():
        if not isinstance(reason, str) or not reason.strip():
            raise BenchError(f"missing_resources: {sample} needs a non-empty reason string")
    return dict(sorted(missing_resources.items()))


def check_params(results_root, caller: str, params: dict) -> None:
    """Refuse if an existing bundle of this caller name was saved with other parameters."""
    for bundle_dir in iter_bundles(results_root):
        if bundle_dir.parent.name != caller:
            continue
        manifest = read_manifest(bundle_dir / "manifest.json")
        old = caller_params(manifest.get("provenance", {}).get("caller_config", {}), caller)
        diff = sorted(k for k in set(old) | set(params) if old.get(k) != params.get(k))
        if diff:
            raise BenchError(f"caller name {caller} was saved with different parameters "
                             f"({', '.join(diff)}) in {manifest.get('bundle_id')}; "
                             "use a new caller name per parameter set")


_INLINE_COMMENT = re.compile(r"\s#.*$")


def read_keep_list(path: Path) -> list[tuple[str, bool]]:
    """The adapter's keep globs (relative to a sample run dir) as (glob, optional) pairs.

    Syntax (pathlib glob, one per line): blank lines and lines starting with # are skipped;
    " #..." after whitespace is an inline comment; a leading "?" marks the glob optional
    (matching nothing only warns, at any tier). Refused: absolute globs, '..', a glob
    naming the sample dir itself ("." or "./"), and recursive "**".
    """
    globs = []
    for line in path.read_text().splitlines():
        line = _INLINE_COMMENT.sub("", line).strip()
        if not line or line.startswith("#"):
            continue
        optional = line.startswith("?")
        if optional:
            line = line[1:].strip()
        parts = PurePosixPath(line).parts
        if not parts or PurePosixPath(line).is_absolute() or ".." in parts:
            raise BenchError(f"{path}: keep glob {line!r} would escape or name the sample "
                             "run dir itself")
        if "**" in line:
            raise BenchError(f"{path}: keep glob {line!r} uses '**'; recursive globs are not "
                             "allowed (name each directory level)")
        globs.append((line, optional))
    return globs


def _reached_without_symlink(root: Path, rel: Path) -> bool:
    """True if root/rel is a regular file and no path component below root is a symlink."""
    path = root
    for part in rel.parts:
        path = path / part
        if path.is_symlink():
            return False
    return stat.S_ISREG(path.lstat().st_mode)


_KEEP_LIST_HINT = "keep lists hold only small final outputs: fix the keep list"


def _capped_bytes(path: Path, hint: str = _KEEP_LIST_HINT) -> bytes:
    """The file's bytes; refused over NATIVE_MAX_BYTES (hint says what to fix)."""
    size = path.lstat().st_size
    if size > NATIVE_MAX_BYTES:
        raise BenchError(f"{path} is {size} bytes, over the per-file cap of "
                         f"{NATIVE_MAX_BYTES} bytes ({NATIVE_MAX_BYTES / 2**20:g} MB); {hint}")
    return path.read_bytes()


def keep_files(sample_dir: Path, globs: list[str]) -> tuple[dict[str, Path], list[str]]:
    """(relative path -> file, globs matching nothing) for one sample run dir.

    Only regular files reached without following a symlink count as matches.
    """
    found: dict[str, Path] = {}
    unmatched = []
    for pattern in globs:
        hits = [p for p in sorted(sample_dir.glob(pattern))
                if _reached_without_symlink(sample_dir, p.relative_to(sample_dir))]
        if not hits:
            unmatched.append(pattern)
        for path in hits:
            found.setdefault(path.relative_to(sample_dir).as_posix(), path)
    return dict(sorted(found.items())), unmatched


def _native_files(keep_path: Path, work_dir: Path, res_dir: Path, samples: list[str],
                  tier: str, warnings: list[str], keep_rel: str = ""
                  ) -> tuple[dict[str, bytes], dict | None, dict | None, dict[str, str]]:
    """Bundle files for the keep list and time -v files, native_sha256 and native_keep
    (both None without a keep list), and time_v_sha256 ({sample: sha256 of the time -v
    file}; {} when there are none).

    native_keep = {keep_list: keep_rel, sha256 of keep.txt, globs as written ("?" prefix
    for optional), unmatched: {sample: [globs matching nothing, optional ones "?"-marked]}}.

    A required keep glob matching nothing for a sample is refused at full tier, a warning
    otherwise; an optional ("?") glob matching nothing is always only a warning.
    """
    files: dict[str, bytes] = {}
    time_v: dict[str, str] = {}
    for s in samples:
        path = res_dir / f"{s}.time-v.txt"
        if path.is_file() and not path.is_symlink():
            data = _capped_bytes(path)
            time_v[s] = sha256_bytes(data)
            files[f"resources/time-v/{s}.txt.gz"] = gz_bytes(data)
    if not keep_path.is_file():
        message = f"no keep list {keep_path}: no native caller outputs are kept in the bundle"
        if tier == "full":
            raise BenchError(message + " (full tier needs one; add it, or use --tier dev)")
        warnings.append(message)
        return files, None, None, time_v
    keep = read_keep_list(keep_path)
    globs = [g for g, _ in keep]
    optional = {g for g, opt in keep if opt}
    native_sha: dict[str, dict[str, str]] = {}
    unmatched, optional_unmatched = [], []
    marked = {g: f"?{g}" if g in optional else g for g in globs}
    native_keep = {"keep_list": keep_rel, "sha256": sha256_bytes(keep_path.read_bytes()),
                   "globs": [marked[g] for g in globs], "unmatched": {}}
    for s in samples:
        found, missing = keep_files(work_dir / s, globs)
        native_keep["unmatched"][s] = [marked[g] for g in missing]
        unmatched += [f"{s}: {g}" for g in missing if g not in optional]
        optional_unmatched += [f"{s}: {g}" for g in missing if g in optional]
        native_sha[s] = {}
        for rel, path in found.items():
            data = _capped_bytes(path)
            native_sha[s][rel] = sha256_bytes(data)
            files[f"native/{s}/{rel}.gz"] = gz_bytes(data)
    if unmatched:
        message = (f"keep globs from {keep_path} matched no regular file in "
                   f"{work_dir}/<sample> for: " + "; ".join(unmatched))
        if tier == "full":
            raise BenchError(message + " (full tier keeps every keep-list file; "
                             "fix the run or the keep list, or use --tier dev)")
        warnings.append(message)
    if optional_unmatched:
        warnings.append(f"optional keep globs from {keep_path} matched no regular file in "
                        f"{work_dir}/<sample> for: " + "; ".join(optional_unmatched))
    return files, native_sha, native_keep, time_v


class RunDirCalls:
    """Calls of a benchmark pipeline run: <work_dir>/<sample>/calls.normalized.tsv, with
    the run's caller_version.json records, resource rows and time -v files (res_dir) and
    the adapter keep list's native files."""

    full_tier_ok = True

    def __init__(self, work_dir: Path, res_dir: Path, keep_path: Path, keep_rel: str):
        self.work_dir, self.res_dir = work_dir, res_dir
        self.keep_path, self.keep_rel = keep_path, keep_rel

    def check(self, samples: list[str]) -> None:
        missing = [s for s in samples
                   if not (self.work_dir / s / "calls.normalized.tsv").is_file()]
        if missing:
            raise BenchError(f"incomplete run: no calls.normalized.tsv under {self.work_dir} "
                             f"for {len(missing)} sample(s): {', '.join(missing)}")

    def calls(self, sample: str) -> bytes:
        return (self.work_dir / sample / "calls.normalized.tsv").read_bytes()

    def native(self, samples, tier, warnings):
        return _native_files(self.keep_path, self.work_dir, self.res_dir, samples, tier,
                             warnings, self.keep_rel)

    def provenance(self) -> dict:
        return {"work_dir": str(self.work_dir)}


class TemplateCalls:
    """Calls read in place from RelocaTE2 characTErized TXT files outside any benchmark
    run dir: template.format(sample=<sample>) per sample (an absolute path).

    Normalized exactly as callers/relocate2/normalize.py does: parse_characterized_txt +
    write_normalized with caller "relocate2" (literally, as normalize.py writes it, whatever
    the bundle's caller name) and sample = the registered sample. There is no run dir,
    caller_version.json, resource row or time -v file, so only tiers legacy and dev are
    allowed. Each TXT is read once; the bundle keeps it as native/<sample>/<name>.gz, name =
    the template's basename (not a symlink target's). Provenance: calls_template and
    calls_files ({sample: {path (symlinks resolved), sha256}}); no work_dir and no
    native_keep (bench prune skips the bundle).
    """

    full_tier_ok = False
    res_dir = None
    CALLER_COLUMN = "relocate2"     # what callers/relocate2/normalize.py writes

    def __init__(self, template: str):
        self.template = check_calls_template(template)
        self._raw: dict[str, tuple[Path, Path, bytes]] = {}

    def path(self, sample: str) -> Path:
        return Path(self.template.format(sample=check_name("sample", sample)))

    def check(self, samples: list[str]) -> None:
        for s in samples:
            check_name("sample", s)
        missing = [s for s in samples if not self.path(s).is_file()]
        if missing:
            raise BenchError(f"no calls_template file for {len(missing)} sample(s): "
                             f"{', '.join(missing)} (template {self.template})")
        for s in samples:
            path = self.path(s)
            resolved = path.resolve()
            data = _capped_bytes(resolved, "calls_template files must be small result "
                                 "tables: check the template")
            self._raw[s] = (path, resolved, data)

    def calls(self, sample: str) -> bytes:
        data = self._raw[sample][2]
        with tempfile.TemporaryDirectory() as tmp:
            txt, out = Path(tmp) / "characTErized.txt", Path(tmp) / "calls.normalized.tsv"
            txt.write_bytes(data)
            write_normalized(list(parse_characterized_txt(txt, caller=self.CALLER_COLUMN,
                                                           sample=sample)), out)
            return out.read_bytes()

    def native(self, samples, tier, warnings):
        files, native_sha = {}, {}
        for s in samples:
            path, _, data = self._raw[s]
            native_sha[s] = {path.name: sha256_bytes(data)}
            files[f"native/{s}/{path.name}.gz"] = gz_bytes(data)
        return files, native_sha, None, {}

    def provenance(self) -> dict:
        return {"calls_template": self.template,
                "calls_files": {s: {"path": str(resolved), "sha256": sha256_bytes(data)}
                                for s, (_, resolved, data) in sorted(self._raw.items())}}


def check_calls_template(template) -> str:
    """Refuse a calls_template that is not an absolute path whose only replacement fields
    are plain {sample} (no conversion, format spec, attribute or index), with no escaped
    braces ({{ or }}) and at least one {sample}."""
    if not isinstance(template, str):
        raise BenchError(f"calls_template must be a string, not {template!r}")
    if not Path(template).is_absolute():
        raise BenchError(f"calls_template must be an absolute path: {template!r}")
    bad = f"bad calls_template {template!r}: only plain {{sample}} fields are allowed"
    try:
        parts = list(string.Formatter().parse(template))
    except ValueError as exc:
        raise BenchError(f"{bad} ({exc})") from exc
    fields = 0
    for literal, field, spec, conversion in parts:
        if "{" in literal or "}" in literal:
            raise BenchError(f"{bad} (no escaped braces)")
        if field is None:
            continue
        if field != "sample" or spec or conversion is not None:
            raise BenchError(bad)
        fields += 1
    if not fields:
        raise BenchError(f"{bad} (it must contain {{sample}})")
    return template


# Pre-declared failure rule (user decision 2026-12-21, docs/leaderboard.md "Failed
# samples"): only failures within the tool's documented limits are saved, as zero calls.
# Failures of our setup (environment, inputs, scratch, adapter) are fixed and rerun.
FAILURE_CLASSES = ("tool_crash", "time_limit")
LOG_TAIL_LINES = 200
FAILED_FIELDS = ("sample", "cause_class", "cause", "log")


def read_failed_samples(path) -> dict[str, dict]:
    """A failed-samples TSV (columns sample, cause_class, cause, log) -> {sample: entry}."""
    fields, rows = parse_tsv(Path(path).read_bytes())
    if list(fields) != list(FAILED_FIELDS):
        raise BenchError(f"{path}: columns must be {', '.join(FAILED_FIELDS)}, "
                         f"not {', '.join(fields)}")
    out = {}
    for r in rows:
        if r["sample"] in out:
            raise BenchError(f"{path}: sample {r['sample']!r} listed twice")
        out[r["sample"]] = {k: r[k] for k in FAILED_FIELDS[1:]}
    return out


def _check_failed_samples(failed, samples: list[str]) -> dict[str, dict]:
    if not failed:
        return {}
    if not isinstance(failed, dict):
        raise BenchError("failed_samples must map sample -> {cause_class, cause, log}")
    out = {}
    for s, entry in sorted(failed.items()):
        if s not in samples:
            raise BenchError(f"failed_samples: {s!r} is not a registered sample")
        cls = entry.get("cause_class")
        if cls not in FAILURE_CLASSES:
            raise BenchError(f"failed_samples[{s}]: cause_class must be one of "
                             f"{FAILURE_CLASSES} (a failure of our setup is fixed and rerun, "
                             f"not saved), not {cls!r}")
        cause = entry.get("cause")
        if not isinstance(cause, str) or not cause.strip():
            raise BenchError(f"failed_samples[{s}]: cause needs a non-empty description")
        log = Path(str(entry.get("log", "")))
        if not log.is_file():
            raise BenchError(f"failed_samples[{s}]: log file not found: {log}")
        out[s] = {"cause_class": cls, "cause": cause.strip(), "log": str(log)}
    return out


def _log_tail(path: str) -> bytes:
    data = _capped_bytes(Path(path).resolve(), "failure logs are read for their tail only")
    lines = data.decode(errors="replace").splitlines(keepends=True)
    return "".join(lines[-LOG_TAIL_LINES:]).encode()


def warn_stderr(message: str) -> None:
    print(f"WARNING: {message}", file=sys.stderr)


def _scoring_warning(cfg: dict, registered: dict) -> str | None:
    """Describe how the config's [scoring] differs from the dataset's registered scoring.

    The pipeline defaults a missing coordinate_policy to "legacy"
    (pipeline/config_env.py), so that is what the run's own report used.
    """
    scoring = cfg.get("scoring", {})
    run = {"match_window": scoring.get("match_window"),
           "coordinate_policy": scoring.get("coordinate_policy", "legacy")}
    diffs = [f"{key} {run[key]!r} (dataset: {registered.get(key)!r})"
             for key in sorted(run) if run[key] != registered.get(key)]
    if not diffs:
        return None
    return ("the config's [scoring] differs from the dataset's registered scoring: "
            + ", ".join(diffs) + "; the run's own pipeline report used the config's "
            "scoring, the bundle is scored with the dataset's")


def save_bundle(*, cfg: dict, dataset: str, caller: str, results_root, source_root=".",
                version: str | None = None, tier: str = "full",
                dirty: bool | None = None, caller_git_rev: str | None = None,
                notes: str = "", provenance: dict | None = None,
                missing_resources: dict[str, str] | None = None,
                benchmark_git_rev: str, created: str, dry_run: bool = False,
                run_date: str | None = None, benchmark_dirty: bool | None = None,
                run_id: str | None = None, config_path: str | None = None,
                repo_root=".", warn: Callable[[str], None] = warn_stderr,
                calls_source: RunDirCalls | TemplateCalls | None = None,
                failed_samples: dict[str, dict] | None = None) -> str:
    """Validate a finished run and write it as a bundle; return its bundle id.

    missing_resources records samples known to have no resource rows (sample -> reason);
    a full-tier bundle accepts missing resource rows only for those samples.
    warn receives non-fatal findings (default: print "WARNING: ..." to stderr).
    run_date (YYYY-MM-DD) comes from the records' recorded_at when present, else from
    this argument; benchmark_dirty is the benchmark repo's git state (None: unknown).
    run_id names the run record (results/runs/<id>/) the bundle belongs to: it must exist
    with its purpose filled in; the bundle id and config_path are then listed in its
    run.toml. (`bench save` always passes one; None is for tests and library use.)
    Native caller outputs: the globs in <repo_root>/<adapter dir>/keep.txt (adapter dir from
    the caller config, default callers/<caller>; repo_root is the benchmark repository, not
    source_root) are matched in each sample run dir and stored gzipped as
    native/<sample>/<path>.gz, their sha256 in provenance native_sha256; each sample's
    <sample>.time-v.txt goes to resources/time-v/<sample>.txt.gz.
    calls_source: where the calls come from; None = the run dirs above (RunDirCalls). A
    TemplateCalls source (files outside any run dir) allows tiers legacy and dev only and
    reads no caller_version.json, resource rows or time -v files.
    failed_samples ({sample: {cause_class, cause, log}}, the pre-declared failure rule):
    those samples failed within the tool's documented limits (cause_class tool_crash or
    time_limit). They are saved as ZERO calls and scored, their log tail is kept as
    failed/<sample>.log.gz, and the manifest is marked incomplete. They must have no calls
    and no .run_complete. Without it, a missing sample refuses the save as before.
    """
    if tier not in TIERS:
        raise BenchError(f"tier must be one of {TIERS}")
    if caller not in cfg.get("callers", {}):
        raise BenchError(f"caller {caller!r} is not in the config")
    run_date_error = check_run_date(run_date) if run_date is not None else None
    if run_date_error:
        raise BenchError(run_date_error)
    if benchmark_dirty is not None and not isinstance(benchmark_dirty, bool):
        raise BenchError(f"benchmark_dirty must be true, false or None, not {benchmark_dirty!r}")
    config_mode = caller_mode(cfg["callers"][caller], caller)
    if tier == "full" and calls_source is not None and not calls_source.full_tier_ok:
        raise BenchError("calls read from calls_template files (no run dir, resources or "
                         "caller version record): tier must be legacy or dev")
    if tier == "full" and config_mode != "run":
        raise BenchError(f"caller {caller!r} is a {config_mode} run in the config: "
                         f"{REPLAY_FULL_TIER}")
    if run_id is not None:
        require_ready(results_root, run_id)
    ds = load_dataset(results_root, dataset)
    params = caller_params(cfg["callers"][caller], caller)
    check_params(results_root, caller, params)
    truthless = ds["truthless"]
    samples = ds["samples"]
    missing_resources = _check_missing_resources(missing_resources, samples)
    failed = _check_failed_samples(failed_samples, samples)
    completed = [s for s in samples if s not in failed]
    # a truthless dataset is never scored: no scoring to compare, no scores/ written
    scoring_warning = None if truthless else _scoring_warning(cfg, ds["meta"]["scoring"])
    run = cfg["run"]
    src = Path(source_root).resolve()
    work_dir = src / run["work_root"] / dataset / caller
    res_dir = src / run["report_root"] / "datasets" / dataset / "resources" / caller

    keep_rel = f"{adapter_dir(cfg['callers'][caller], caller)}/keep.txt"
    source = calls_source or RunDirCalls(work_dir, res_dir, Path(repo_root) / keep_rel,
                                         keep_rel)
    if failed and not isinstance(source, RunDirCalls):
        raise BenchError("failed_samples applies to benchmark run dirs only")
    for s in failed:
        if (work_dir / s / "calls.normalized.tsv").exists():
            raise BenchError(f"failed sample {s} has calls ({work_dir / s}/calls.normalized."
                             "tsv): a sample with calls is not a failed sample")
        if (work_dir / s / ".run_complete").exists():
            raise BenchError(f"failed sample {s} has .run_complete: it did not fail")
    source.check(completed)
    for s in [] if truthless else samples:
        path = src / run["truth_root"] / dataset / "per_sample" / f"{s}.tsv"
        if not path.is_file():
            raise BenchError(f"run truth missing: {path}")
        if sha256_bytes(path.read_bytes()) != ds["truth"][s]:
            raise BenchError(f"truth for {s} at {path} differs from registered dataset {dataset!r}")

    recorded, recorded_date = (read_caller_version(source.res_dir, completed)
                               if source.res_dir is not None else (None, None))
    if recorded_date:
        if run_date and run_date != recorded_date:
            raise BenchError(f"run_date {run_date} conflicts with the recorded run date "
                             f"{recorded_date} (UTC), from caller_version.json recorded_at")
        run_date = recorded_date
    if recorded is not None:
        if tier == "full" and "mode" in recorded and recorded["mode"] != "run":
            raise BenchError(f"recorded caller_version.json has mode {recorded['mode']!r}: "
                             f"{REPLAY_FULL_TIER}")
        rec_caller = recorded.get("caller")
        if rec_caller is not None and rec_caller != caller:
            raise BenchError(f"recorded caller_version.json is for caller {rec_caller!r}, "
                             f"not {caller!r}")
        rec_version = recorded.get("version")
        if version and rec_version and version != rec_version:
            raise BenchError(f"--version {version} conflicts with recorded version {rec_version}")
        version = version or rec_version
        if "dirty" in recorded:
            if dirty is not None and dirty != recorded["dirty"]:
                raise BenchError(f"--{'dirty' if dirty else 'clean'} contradicts the recorded "
                                 f"git state (dirty = {recorded['dirty']}) in "
                                 "caller_version.json")
            dirty = recorded["dirty"]
        rec_rev = recorded.get("caller_git_rev")
        if caller_git_rev and rec_rev and caller_git_rev != rec_rev:
            raise BenchError(f"caller_git_rev {caller_git_rev} conflicts with recorded {rec_rev}")
        caller_git_rev = caller_git_rev or rec_rev
    if not version:
        raise BenchError("no caller version was recorded for this run; pass --version")
    if version.endswith("-dirty"):
        if dirty is False:
            raise BenchError(f"version {version!r} ends with '-dirty' but the run is "
                             "marked clean; drop the suffix or mark it dirty")
        dirty = True
    if tier == "full" and dirty is None:
        if recorded is None:
            raise BenchError("no caller_version.json recorded for this run; "
                             "pass --clean or --dirty explicitly, or use --tier dev")
        # a record without "dirty" means git was not checked (config-declared/unknown version)
        raise BenchError("recorded caller_version.json did not check git (no 'dirty' key); "
                         "pass --clean or --dirty explicitly, or use --tier dev")
    dirty = bool(dirty)
    if dirty and not version.endswith("-dirty"):
        version += "-dirty"
    bid = bundle_id(dataset, caller, version)
    target = Path(results_root) / "bundles" / bid
    if target.exists():
        raise BundleExists(f"bundle already exists: {bid}")
    if run_id is not None:
        check_linkable(results_root, run_id, bid)

    res_fields: list[str] = []
    res_rows: list[dict] = []
    res_missing = []
    for s in samples if source.res_dir is not None else []:
        path = source.res_dir / f"{s}.tsv"
        if not path.is_file():
            res_missing.append(s)
            continue
        fields, rows = parse_tsv(path.read_bytes())
        if not rows:
            res_missing.append(s)
            continue
        if len(rows) != 1:
            raise BenchError(f"{path}: expected exactly one resource row, found {len(rows)}")
        if rows[0].get("sample") != s or rows[0].get("caller") != caller:
            raise BenchError(f"{path}: resource row is for caller {rows[0].get('caller')!r} "
                             f"sample {rows[0].get('sample')!r}, expected {caller!r} {s!r}")
        if s in missing_resources:
            raise BenchError(f"stale exception: {s} has resources ({path}); "
                             "remove it from missing_resources")
        res_fields += [f for f in fields if f not in res_fields]
        res_rows += rows
    res_missing = [s for s in res_missing if s not in missing_resources and s not in failed]
    if source.res_dir is None and missing_resources:
        raise BenchError("missing_resources does not apply: calls_template sources have "
                         "no resource rows")
    if tier == "full" and res_missing:
        raise BenchError("full tier needs resource rows; missing for: " + ", ".join(res_missing))

    warnings: list[str] = []
    files, native_sha, native_keep, time_v = source.native(completed, tier, warnings)
    if failed and native_sha is not None:
        # failed samples kept no native outputs (their failure log is kept in failed/)
        native_sha = dict(sorted({**native_sha, **{s: {} for s in failed}}.items()))
    calls_sha = {}
    failed_meta = {}
    for s, entry in failed.items():
        tail = _log_tail(entry["log"])
        files[f"failed/{s}.log.gz"] = gz_bytes(tail)
        failed_meta[s] = {**entry, "log_tail_sha256": sha256_bytes(tail)}
    for s in samples:
        data = ("\t".join(NORMALIZED_HEADER) + "\n").encode() if s in failed else source.calls(s)
        calls_sha[s] = sha256_bytes(data)
        files[f"calls/{s}.tsv.gz"] = gz_bytes(data)
    if res_rows:
        files["resources.tsv"] = tsv_bytes(res_fields, res_rows)
    clash = sorted(set(provenance or {}) & set(RESERVED_PROVENANCE))
    if clash:
        raise BenchError("provenance keys are reserved: " + ", ".join(clash))
    manifest = {
        "schema_version": SCHEMA_VERSION, "bundle_id": bid, "dataset": dataset,
        "caller": caller, "version": version, "tier": tier, "dirty": dirty,
        "caller_git_rev": caller_git_rev, "benchmark_git_rev": benchmark_git_rev,
        "samples": samples, "truth_sha256": dict(ds["truth"]),
        "calls_sha256": calls_sha, "created": created, "notes": notes,
        **({"truthless": True} if truthless else {}),
        **({"incomplete": True, "failed_samples": failed_meta} if failed else {}),
        **({"run_date": run_date} if run_date else {}),
        **({"run_id": run_id} if run_id else {}),
        "provenance": {"caller_config": cfg["callers"][caller],
                       "run_scoring": cfg.get("scoring", {}),
                       **source.provenance(),
                       "source_root": str(src),
                       "benchmark_dirty": benchmark_dirty,
                       "params_sha256": params_sha256(params),
                       "recorded_caller_version": recorded,
                       **({"missing_resources": missing_resources} if missing_resources else {}),
                       **({"native_sha256": native_sha} if native_sha is not None else {}),
                       **({"native_keep": native_keep} if native_keep is not None else {}),
                       "time_v_sha256": time_v,
                       **(provenance or {})},
    }
    errors = validate_manifest(manifest)
    if errors:
        raise BenchError("invalid manifest: " + "; ".join(errors))
    files["manifest.json"] = json_bytes(manifest)
    if dry_run:
        if not truthless:
            with tempfile.TemporaryDirectory() as tmp:
                write_files(tmp, files)
                compute_scores(results_root, tmp)
        for message in warnings + ([scoring_warning] if scoring_warning else []):
            warn(message)
        return bid
    try:
        with staged_dir(target) as tmp:
            write_files(tmp, files)
            if not truthless:
                write_files(tmp / "scores", compute_scores(results_root, tmp))
    except BenchError as exc:
        if not isinstance(exc, BundleExists) and target.exists():
            raise BundleExists(f"bundle already exists: {bid}") from exc
        raise
    if run_id is not None:
        try:
            link_bundles(results_root, run_id, [bid], config_path=config_path)
        except BenchError as exc:
            repair = f"bench run link {run_id} {bid}" + (
                f" --config {config_path}" if config_path else "")
            raise BenchError(f"bundle {bid} saved but not listed; run: {repair} "
                             f"({exc})") from exc
    for message in warnings + ([scoring_warning] if scoring_warning else []):
        warn(message)
    return bid
