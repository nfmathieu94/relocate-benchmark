# bench/manifest.py
"""Result-bundle manifest: identity, provenance and checksums (immutable)."""
from __future__ import annotations

import datetime
import json
import re

from bench.io import BenchError, sha256_bytes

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


def caller_params(block: dict) -> dict:
    """The caller config's parameters: everything but NON_PARAMETER_KEYS."""
    return {k: v for k, v in block.items() if k not in NON_PARAMETER_KEYS}


def params_sha256(params: dict) -> str:
    """sha256 of the parameters as canonical JSON (sorted keys, no spaces)."""
    return sha256_bytes(json.dumps(params, sort_keys=True, separators=(",", ":")).encode())


def check_run_date(value) -> str | None:
    """Return an error message unless value is an ISO calendar date YYYY-MM-DD."""
    if isinstance(value, str) and _DATE.fullmatch(value):
        try:
            datetime.date.fromisoformat(value)
            return None
        except ValueError:
            pass
    return f"run_date must be a YYYY-MM-DD date, not {value!r}"


def bundle_id(dataset: str, caller: str, version: str) -> str:
    for label, value, pattern in (("dataset", dataset, _NAME),
                                  ("caller", caller, _NAME),
                                  ("version", version, _VERSION)):
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise BenchError(f"invalid {label} name: {value!r}")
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
    for key in ("truth_sha256", "calls_sha256"):
        if sorted(m[key]) != sorted(samples):
            errors.append(f"{key} keys must equal samples")
        for sample, digest in sorted(m[key].items()):
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                errors.append(f"{key}[{sample!r}] is not a sha256 hex digest")
    return errors
