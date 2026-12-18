"""Real-line concordance from stored bundle calls (bench concordance).

Reads calls/<sample>.tsv.gz of a long-read bundle (samples = lines), a short-read
bundle (samples = libraries; line = concordance.line_of_library) and optionally a
RelocaTE2 bundle on the short bundle's dataset, verifying each against its
calls_sha256, and computes pairs.tsv/control.tsv with scoring/concordance.py's
build_rows (match_sets / union_calls / pair_row): one concordance implementation.

Samples are taken in sorted order (bundles store them sorted). union_calls and
short_vs_short follow library order within a line, so the result equals
concordance.compute() on the same calls when each line's libraries are listed in
sorted order in the panel manifest (true for panels/real_illumina).

Outputs (pairs.tsv, control.tsv, inputs.json: bundle ids, manifest and calls sha256,
windows, control lines, concordance_version) go to --out, default
results/runs/<run of the long bundle>/concordance/<long caller>/. They are a derived
view: an existing output dir with identical content is left as is ("unchanged"), one
that differs is refused.
"""
from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

from bench.datasets import load_dataset
from bench.io import (BenchError, json_bytes, read_content, sha256_bytes, staged_dir,
                      tsv_bytes, write_files)
from bench.manifest import gz_problem, read_manifest, validate_manifest
from bench.runs import check_bundle_id, load_run, run_ids
from lib.caller_mode import adapter_key
from scoring import concordance, score_calls

# The output depends on these modules: matching and union in concordance.py, family and
# status keys via score_calls._norm. Any change to them changes concordance_version, so a
# rerun into an existing output dir is refused (choose a new --out or remove the old view).
CONCORDANCE_MODULES = (("scoring/concordance.py", concordance),
                       ("scoring/score_calls.py", score_calls))

OUTPUT_FILES = ("pairs.tsv", "control.tsv", "inputs.json")


def concordance_version() -> str:
    """sha256 prefix over CONCORDANCE_MODULES, labelled by repo path (as
    rescore.scoring_version)."""
    digest = hashlib.sha256()
    for label, module in CONCORDANCE_MODULES:
        digest.update(label.encode() + b"\0" + Path(module.__file__).read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def load_bundle_calls(results_root, bid: str) -> tuple[dict, bytes, dict[str, list[dict]]]:
    """(manifest, manifest bytes, {sample: calls}) with every calls file verified."""
    bid = check_bundle_id(bid)
    bundle_dir = Path(results_root) / "bundles" / bid
    path = bundle_dir / "manifest.json"
    if not path.is_file():
        raise BenchError(f"no bundle {bid} ({path})")
    raw = path.read_bytes()
    m = read_manifest(path)
    errors = validate_manifest(m)
    if errors:
        raise BenchError(f"{bid}: invalid manifest: " + "; ".join(errors))
    key = m["caller"]
    # Adapters write calls.normalized.tsv under their own name (the pipeline's adapter
    # rule: lib/caller_mode.adapter_key); accept that label or the caller key.
    adapter = adapter_key(m["provenance"].get("caller_config") or {}, key)
    accepted = {key, adapter}
    calls = {}
    for sample in m["samples"]:
        calls_path = bundle_dir / "calls" / f"{sample}.tsv.gz"
        if calls_path.is_symlink():
            raise BenchError(f"{bid}: calls/{sample}.tsv.gz is a symlink; stored calls "
                             "must be regular files")
        problem = gz_problem(calls_path) if calls_path.is_file() else None
        if problem is not None:
            raise BenchError(f"{bid}: calls/{sample}.tsv.gz is unreadable: {problem}")
        data = read_content(calls_path) if calls_path.is_file() else None
        if data is None or sha256_bytes(data) != m["calls_sha256"][sample]:
            raise BenchError(f"{bid}: calls/{sample}.tsv.gz is missing or fails "
                             "calls_sha256")
        rows = list(csv.DictReader(io.StringIO(data.decode()), delimiter="\t"))
        other = sorted({r["caller"] for r in rows if r.get("caller", key) not in accepted})
        if other:
            raise BenchError(f"{bid}: calls/{sample}.tsv.gz has rows of caller "
                             f"{', '.join(map(repr, other))}, not {key!r} or its "
                             f"adapter's name {adapter!r}")
        # Stored calls keep the adapter's own label; relabel to the caller key in
        # memory, as scoring/publish_calls.py does for the pipeline's copy.
        calls[sample] = [concordance.parse_call({**r, "caller": key}) for r in rows]
    return m, raw, calls


def run_of_bundle(results_root, m: dict) -> str:
    """The run record a bundle belongs to: its run_id, else the run that lists it."""
    if m.get("run_id"):
        return m["run_id"]
    owners = [r for r in run_ids(results_root)
              if m["bundle_id"] in load_run(results_root, r)["bundles"]]
    if len(owners) != 1:
        raise BenchError(f"{m['bundle_id']} belongs to no single run record "
                         f"({len(owners)} list it); pass --out")
    return owners[0]


def _check_windows(windows) -> list[int]:
    if not isinstance(windows, list) or not windows or any(
            not isinstance(w, int) or isinstance(w, bool) or w < 0 for w in windows):
        raise BenchError(f"windows must be a non-empty list of integers >= 0 (bp), "
                         f"not {windows!r}")
    return windows


def _side(m: dict, raw: bytes) -> dict:
    return {"bundle_id": m["bundle_id"], "manifest_sha256": sha256_bytes(raw),
            "calls_sha256": m["calls_sha256"]}


def build_outputs(results_root, *, long: str, short: str, relocate2: str | None,
                  windows: list[int], control_lines: list[str]) -> tuple[dict, dict[str, bytes]]:
    """(long manifest, {output name: bytes}) from the bundles' stored calls."""
    windows = _check_windows(windows)
    long_m, long_raw, long_calls = load_bundle_calls(results_root, long)
    short_m, short_raw, short_calls = load_bundle_calls(results_root, short)
    if long_m["dataset"] == short_m["dataset"]:
        raise BenchError(f"--long {long} and --short {short} are on the same dataset "
                         f"{long_m['dataset']!r}; the long bundle's samples are lines, the "
                         "short bundle's are libraries")
    long_read_type = load_dataset(results_root, long_m["dataset"])["meta"].get("read_type")
    if long_read_type == "short":
        raise BenchError(f"--long {long} is on dataset {long_m['dataset']!r} with read_type "
                         "'short'; pass a long-read bundle")
    r2_m, r2_calls = None, {}
    if relocate2 is not None:
        r2_m, r2_raw, r2_calls = load_bundle_calls(results_root, relocate2)
        if r2_m["dataset"] != short_m["dataset"]:
            raise BenchError(f"--relocate2 {relocate2} is on dataset {r2_m['dataset']!r}; "
                             f"it must be on the short bundle's dataset {short_m['dataset']!r}")
    pairs, control = concordance.build_rows(
        long_m["samples"], long_calls, short_m["samples"], short_calls, r2_calls, windows,
        long_m["caller"], short_m["caller"], list(control_lines),
        r2_caller=r2_m["caller"] if r2_m else concordance.R2_CALLER)
    inputs = {"long": _side(long_m, long_raw), "short": _side(short_m, short_raw),
              "relocate2": _side(r2_m, r2_raw) if r2_m else None,
              "windows": windows, "control_lines": list(control_lines),
              "concordance_version": concordance_version()}
    return long_m, {"pairs.tsv": tsv_bytes(concordance.PAIRS_FIELDS, pairs),
                    "control.tsv": tsv_bytes(concordance.CONTROL_FIELDS, control),
                    "inputs.json": json_bytes(inputs)}


def run_concordance(results_root, *, long: str, short: str, relocate2: str | None = None,
                    windows: list[int], control_lines=(), out=None) -> tuple[Path, str]:
    """Write pairs.tsv, control.tsv and inputs.json; return (out dir, "written" or
    "unchanged"). An existing out dir must hold identical files, else it is refused."""
    long_m, files = build_outputs(results_root, long=long, short=short, relocate2=relocate2,
                                  windows=windows, control_lines=list(control_lines))
    if out is None:
        out = (Path(results_root) / "runs" / run_of_bundle(results_root, long_m)
               / "concordance" / long_m["caller"])
    out = Path(out)
    if out.exists():
        differ = [n for n in OUTPUT_FILES
                  if not (out / n).is_file() or (out / n).read_bytes() != files[n]]
        if differ:
            raise BenchError(f"{out} exists and differs ({', '.join(differ)}); it is a "
                             "derived view: move it aside to regenerate, or pass another --out")
        return out, "unchanged"
    with staged_dir(out) as tmp:
        write_files(tmp, files)
    return out, "written"
