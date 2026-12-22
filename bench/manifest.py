# bench/manifest.py
"""Result-bundle manifest: identity, provenance and checksums (immutable)."""
from __future__ import annotations

import datetime
import json
import re
from pathlib import Path, PurePosixPath

from bench.io import BenchError, read_content, sha256_bytes
from lib.caller_mode import adapter_key

SCHEMA_VERSION = 1
TIERS = ("full", "dev", "legacy")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Run record ids (results/runs/<id>/): YYYY-MM-DD-slug.
RUN_ID = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_FIELDS = {
    "schema_version": int, "bundle_id": str, "dataset": str, "caller": str,
    "version": str, "tier": str, "dirty": bool,
    "caller_git_rev": (str, type(None)), "benchmark_git_rev": str,
    "samples": list, "truth_sha256": dict, "calls_sha256": dict,
    "created": str, "provenance": dict, "notes": str,
}


# Caller config keys that do not change results: one caller name = one parameter set
# over everything else (design §6).
NON_PARAMETER_KEYS = frozenset({"enabled", "repo", "label", "adapter", "adapter_type",
                                "version"})


# Adapter defaults for config keys a caller block may omit, keyed by the pipeline's
# adapter rule (lib/caller_mode.adapter_key). Each is the run.sh fallback for a variable
# that pipeline/run_benchmark_array.sh clears before exporting the config (CALLER_VARIABLES),
# so an omitted key always runs with this value:
#   callers/relocate3/run.sh, callers/relocate3-checkpoint-213a0df/run.sh:
#     TSD_PATTERN "${TSD_PATTERN:-...}", RT3_REQUIRE_BOTH_JUNCTIONS "${...:-1}"
#   callers/relocate2/run.sh: RT2_ALIGNER blat, RT2_SIZE 250, RT2_MISMATCH 2
#   callers/relocate3-longread/run.sh: RT3_CONSENSUS_ENGINE abpoa, RT3_MIN_DEPTH "",
#     RT3_FAMILY_MAP ""
# Not listed: te_aligner/genome_aligner fall back to ${RT3_ALIGNER:-minimap2}, and
# RT3_ALIGNER is not cleared (it can come from the submitting shell), so the value of an
# omitted aligner key is not knowable from the config.
_RELOCATE3_DEFAULTS = {"tsd": "...", "require_both_junctions": 1}
ADAPTER_PARAM_DEFAULTS = {
    "relocate3": _RELOCATE3_DEFAULTS,
    "relocate3-checkpoint-213a0df": _RELOCATE3_DEFAULTS,
    "relocate2": {"aligner": "blat", "size": 250, "mismatch": 2},
    "relocate3-longread": {"consensus_engine": "abpoa", "min_depth": "", "family_map": ""},
}


def caller_params(block: dict, caller: str) -> dict:
    """The caller config's parameters: everything but NON_PARAMETER_KEYS, with the
    adapter's defaults filled in for omitted keys (stated values are never replaced)."""
    defaults = ADAPTER_PARAM_DEFAULTS.get(adapter_key(block, caller), {})
    params = {k: v for k, v in block.items() if k not in NON_PARAMETER_KEYS}
    return {**defaults, **params}


def params_sha256(params: dict) -> str:
    """sha256 of the parameters as canonical JSON (sorted keys, no spaces)."""
    return sha256_bytes(json.dumps(params, sort_keys=True, separators=(",", ":")).encode())


def read_manifest(path) -> dict:
    """A bundle's manifest.json as a dict; unreadable JSON is a BenchError."""
    try:
        data = json.loads(Path(path).read_text())
    except json.JSONDecodeError as exc:
        raise BenchError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise BenchError(f"{path} must hold a JSON object")
    return data


def check_run_date(value) -> str | None:
    """Return an error message unless value is an ISO calendar date YYYY-MM-DD."""
    if isinstance(value, str) and _DATE.fullmatch(value):
        try:
            datetime.date.fromisoformat(value)
            return None
        except ValueError:
            pass
    return f"run_date must be a YYYY-MM-DD date, not {value!r}"


def check_name(label: str, value, pattern=_NAME) -> str:
    """Return value if it is a safe dataset/caller/sample name (no '/', no leading '.'),
    else raise BenchError("invalid <label> name: ...")."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise BenchError(f"invalid {label} name: {value!r}")
    return value


def bundle_id(dataset: str, caller: str, version: str) -> str:
    check_name("dataset", dataset)
    check_name("caller", caller)
    check_name("version", version, _VERSION)
    return f"{dataset}/{caller}/{version}"


def validate_manifest(m: dict) -> list[str]:
    errors = []
    for key, kind in _FIELDS.items():
        if key not in m:
            errors.append(f"missing field: {key}")
        elif not isinstance(m[key], kind) or (kind is int and isinstance(m[key], bool)):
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
    # optional fields (no schema bump): absent in older bundles
    if "run_date" in m and check_run_date(m["run_date"]):
        errors.append(check_run_date(m["run_date"]))
    if "run_id" in m and not (isinstance(m["run_id"], str) and RUN_ID.fullmatch(m["run_id"])):
        errors.append(f"run_id must match {RUN_ID.pattern}, not {m['run_id']!r}")
    if m["dirty"] != m["version"].endswith("-dirty"):
        errors.append("version must end with '-dirty' exactly when dirty is true")
    samples = m["samples"]
    bad = [s for s in samples if not isinstance(s, str) or not _NAME.fullmatch(s)]
    errors.extend(f"invalid sample name: {s!r}" for s in bad)
    if bad:
        return errors
    if not samples or samples != sorted(set(samples)):
        errors.append("samples must be a non-empty, sorted, unique list")
    # optional "truthless": true (truth = false dataset): no truth checksums, no scores/
    truthless = "truthless" in m
    if truthless and m["truthless"] is not True:
        errors.append(f"truthless must be true when present, not {m['truthless']!r}")
    elif truthless and m["truth_sha256"]:
        errors.append("truth_sha256 must be empty for a truthless bundle")
    for key in ("calls_sha256",) if truthless else ("truth_sha256", "calls_sha256"):
        if sorted(m[key]) != sorted(samples):
            errors.append(f"{key} keys must equal samples")
        for sample, digest in sorted(m[key].items()):
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                errors.append(f"{key}[{sample!r}] is not a sha256 hex digest")
    errors += _incomplete_errors(m)
    return errors


FAILURE_CLASSES = ("tool_crash", "time_limit")


def _incomplete_errors(m: dict) -> list[str]:
    """Optional "incomplete": true with "failed_samples" (the pre-declared failure rule):
    both present or both absent; failed samples are a non-empty subset of samples."""
    has_flag, has_failed = "incomplete" in m, "failed_samples" in m
    if not has_flag and not has_failed:
        return []
    errors = []
    if m.get("incomplete") is not True:
        errors.append(f"incomplete must be true with failed_samples, not {m.get('incomplete')!r}")
    failed = m.get("failed_samples")
    if not isinstance(failed, dict) or not failed:
        return errors + ["an incomplete bundle needs a non-empty failed_samples map"]
    for s, entry in sorted(failed.items()):
        if s not in m["samples"]:
            errors.append(f"failed_samples lists unknown sample {s!r}")
            continue
        if not isinstance(entry, dict):
            errors.append(f"failed_samples[{s}] must be a table")
            continue
        if entry.get("cause_class") not in FAILURE_CLASSES:
            errors.append(f"failed_samples[{s}].cause_class must be one of {FAILURE_CLASSES}")
        if not isinstance(entry.get("cause"), str) or not entry["cause"].strip():
            errors.append(f"failed_samples[{s}].cause must be a non-empty string")
        if not isinstance(entry.get("log"), str):
            errors.append(f"failed_samples[{s}].log must be a string")
        digest = entry.get("log_tail_sha256")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            errors.append(f"failed_samples[{s}].log_tail_sha256 is not a sha256")
    return errors


def failed_log_errors(bundle_dir, m: dict) -> list[str]:
    """Each failed sample's kept log tail (failed/<sample>.log.gz) matches its checksum."""
    failed = m.get("failed_samples")
    if not isinstance(failed, dict):
        return []
    root = Path(bundle_dir) / "failed"
    errors = []
    for s, entry in sorted(failed.items()):
        path = root / f"{s}.log.gz"
        if path.is_symlink() or not path.is_file():
            errors.append(f"failed/{s}.log.gz is missing")
        elif (problem := gz_problem(path)) is not None:
            errors.append(f"failed/{s}.log.gz is unreadable: {problem}")
        elif not isinstance(entry, dict) or \
                sha256_bytes(read_content(path)) != entry.get("log_tail_sha256"):
            errors.append(f"failed/{s}.log.gz fails log_tail_sha256")
    return errors


def gz_problem(path) -> str | None:
    """Why a stored file cannot be read (corrupt or truncated gzip, I/O error), or None."""
    try:
        read_content(path)
    except (OSError, EOFError) as exc:
        return str(exc) or type(exc).__name__
    return None


def native_errors(bundle_dir, m: dict) -> list[str]:
    """Integrity of a bundle's native/ files against provenance.native_sha256.

    Every listed file must exist as native/<sample>/<path>.gz and decompress to its
    sha256; every file under native/ must be listed. A bundle with neither native/ nor
    native_sha256 (e.g. imported before keep lists) has no errors.
    """
    root = Path(bundle_dir) / "native"
    on_disk = set()
    if root.is_dir():
        on_disk = {p.relative_to(root).as_posix() for p in root.rglob("*")
                   if p.is_symlink() or not p.is_dir()}
    native = m.get("provenance", {}).get("native_sha256")
    errors, expected = [], set()
    if native is not None:
        samples = m.get("samples", [])
        if not isinstance(native, dict):
            return ["provenance.native_sha256 must map sample -> {path: sha256}"]
        for s in samples:
            if s not in native:
                errors.append(f"provenance.native_sha256 has no entry for sample {s}")
        for s, files in sorted(native.items()):
            if s not in samples:
                errors.append(f"provenance.native_sha256 lists unknown sample {s!r}")
                continue
            if not isinstance(files, dict):
                errors.append(f"provenance.native_sha256[{s}] must map path -> sha256")
                continue
            for rel, digest in sorted(files.items()):
                parts = PurePosixPath(rel).parts
                if not parts or PurePosixPath(rel).is_absolute() or ".." in parts:
                    errors.append(f"provenance.native_sha256[{s}] path {rel!r} is unsafe")
                    continue
                if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                    errors.append(f"provenance.native_sha256[{s}][{rel}] is not a sha256")
                    continue
                name = f"{s}/{rel}.gz"
                expected.add(name)
                path = root / name
                if path.is_symlink() or not path.is_file():
                    errors.append(f"native/{name} is missing")
                elif (problem := gz_problem(path)) is not None:
                    errors.append(f"native/{name} is unreadable: {problem}")
                elif sha256_bytes(read_content(path)) != digest:
                    errors.append(f"native/{name} differs from native_sha256 for {s}/{rel}")
    errors += [f"native/{name} has no native_sha256 entry" for name in sorted(on_disk - expected)]
    return errors


def time_v_errors(bundle_dir, m: dict) -> list[str]:
    """Integrity of resources/time-v/<sample>.txt.gz against provenance.time_v_sha256
    (sha256 of the uncompressed file). Bundles without the key (older) are not checked."""
    tv = m.get("provenance", {}).get("time_v_sha256")
    if tv is None:
        return []
    if not isinstance(tv, dict):
        return ["provenance.time_v_sha256 must map sample -> sha256"]
    root = Path(bundle_dir) / "resources" / "time-v"
    on_disk = {p.name for p in root.iterdir()} if root.is_dir() else set()
    errors, expected = [], set()
    for s, digest in sorted(tv.items()):
        if s not in m.get("samples", []):
            errors.append(f"provenance.time_v_sha256 lists unknown sample {s!r}")
            continue
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            errors.append(f"provenance.time_v_sha256[{s}] is not a sha256")
            continue
        name = f"{s}.txt.gz"
        expected.add(name)
        path = root / name
        if path.is_symlink() or not path.is_file():
            errors.append(f"resources/time-v/{name} is missing")
        elif (problem := gz_problem(path)) is not None:
            errors.append(f"resources/time-v/{name} is unreadable: {problem}")
        elif sha256_bytes(read_content(path)) != digest:
            errors.append(f"resources/time-v/{name} differs from time_v_sha256[{s}]")
    errors += [f"resources/time-v/{name} has no time_v_sha256 entry"
               for name in sorted(on_disk - expected)]
    return errors


def kept_file_errors(bundle_dir, m: dict) -> list[str]:
    """native_errors + time_v_errors + failed_log_errors: the bundle's kept raw files
    match the manifest."""
    return (native_errors(bundle_dir, m) + time_v_errors(bundle_dir, m)
            + failed_log_errors(bundle_dir, m))
