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
