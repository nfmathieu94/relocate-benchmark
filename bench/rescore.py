# bench/rescore.py
"""Score result bundles from their stored calls using the pipeline's scoring code."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from bench.datasets import load_dataset, truth_bytes
from bench.io import BenchError, json_bytes, parse_tsv, read_content, sha256_bytes, write_files
from bench.manifest import read_manifest, validate_manifest
from scoring import combine_reports, score_calls

# Any change to these modules changes scoring_version (recorded in scores/scoring.json).
# The hash covers the files actually imported, labelled by their repo path.
SCORING_MODULES = (("scoring/score_calls.py", score_calls),
                   ("scoring/combine_reports.py", combine_reports))
# Second, looser matching window, reported beside the dataset's primary window
# (scores/locus/): a locus-level view for callers with coarse breakpoints. Same coordinate
# policy, one-to-one matching and TE-family rule; only the distance differs. Fixed
# 2026-12-19 before any new caller ran (user approval relayed by the orchestrator): adjacent
# truth insertions are >= 676 bp apart in every registered truth dataset, so one call is never
# within 100 bp of two true insertions; 100 bp is also under one short-read length and is
# the wide window bench concordance uses. Changing it changes every bundle's locus scores.
LOCUS_WINDOW_BP = 100
PRIMARY_FILES = ("correctness.tsv", "precision.tsv", "scoring.json")
SCORE_FILES = PRIMARY_FILES + tuple(f"locus/{name}" for name in PRIMARY_FILES)


def scoring_version() -> str:
    digest = hashlib.sha256()
    for label, module in SCORING_MODULES:
        digest.update(label.encode() + b"\0" + Path(module.__file__).read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def compute_scores(results_root, bundle_dir) -> dict[str, bytes]:
    bundle_dir = Path(bundle_dir)
    m = json.loads((bundle_dir / "manifest.json").read_text())
    errors = validate_manifest(m)
    if errors:
        raise BenchError(f"{bundle_dir}: invalid manifest: " + "; ".join(errors))
    if m.get("truthless"):
        raise BenchError(f"{m['bundle_id']} is a truthless bundle: it has no scores")
    ds = load_dataset(results_root, m["dataset"])
    scoring = ds["meta"]["scoring"]
    calls = {}
    for sample in m["samples"]:
        if ds["truth"].get(sample) != m["truth_sha256"][sample]:
            raise BenchError(f"{m['bundle_id']}: truth for {sample} differs "
                             "from the registered dataset")
        calls[sample] = read_content(bundle_dir / "calls" / f"{sample}.tsv.gz")
        if sha256_bytes(calls[sample]) != m["calls_sha256"][sample]:
            raise BenchError(f"{m['bundle_id']}: calls for {sample} fail their checksum")
    primary = int(scoring["match_window"])
    files = _score_at(ds, m, calls, primary, scoring["coordinate_policy"])
    files["scoring.json"] = json_bytes({**scoring, "scoring_version": scoring_version()})
    locus = _score_at(ds, m, calls, LOCUS_WINDOW_BP, scoring["coordinate_policy"])
    locus["scoring.json"] = json_bytes({
        "coordinate_policy": scoring["coordinate_policy"], "match_window": LOCUS_WINDOW_BP,
        "primary_match_window": primary, "role": "locus",
        "scoring_version": scoring_version()})
    files.update({f"locus/{name}": data for name, data in locus.items()})
    failed = sorted(m.get("failed_samples") or {})
    if failed:
        # Incomplete bundle (pre-declared failure rule): the main scores above include the
        # failed samples as zero calls; completed/ is the completed-samples-only view.
        done = [s for s in m["samples"] if s not in failed]
        if done:
            sub = {**m, "samples": done}
            view = _score_at(ds, sub, {s: calls[s] for s in done}, primary,
                             scoring["coordinate_policy"])
            view["scoring.json"] = json_bytes({
                **scoring, "scoring_version": scoring_version(), "role": "completed",
                "samples": done, "excluded_failed_samples": failed})
            files.update({f"completed/{name}": data for name, data in view.items()})
    return files


def _score_at(ds, m, calls, window: int, policy: str) -> dict[str, bytes]:
    """correctness.tsv and precision.tsv for a checked bundle at one matching window."""
    caller = m["caller"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        report_root = tmp / "report"
        for sample in m["samples"]:
            truth_path = tmp / "truth" / f"{sample}.tsv"
            calls_path = tmp / "calls" / f"{sample}.tsv"
            write_files(tmp, {f"truth/{sample}.tsv": truth_bytes(ds, sample),
                              f"calls/{sample}.tsv": calls[sample]})
            summary, _matches, _fps, precision_row = score_calls.score(
                truth_path, calls_path, sample, caller, window, policy)
            out = report_root / "per_sample" / caller / sample
            out.mkdir(parents=True)
            score_calls._write(out / "correctness.tsv", summary)
            score_calls._write(out / "precision.tsv", [precision_row])
        samples_tsv = ds["root"] / "samples.tsv"
        combine_reports._combine_correctness(report_root, samples_tsv, tmp / "correctness.tsv")
        combine_reports._combine_precision(report_root, samples_tsv, tmp / "precision.tsv")
        _, precision_rows = parse_tsv((tmp / "precision.tsv").read_bytes())
        if len(precision_rows) != len(m["samples"]):
            raise BenchError(f"{m['bundle_id']}: precision.tsv has {len(precision_rows)} "
                             f"rows for {len(m['samples'])} samples")
        return {"correctness.tsv": (tmp / "correctness.tsv").read_bytes(),
                "precision.tsv": (tmp / "precision.tsv").read_bytes()}


def iter_bundles(results_root) -> list[Path]:
    """Bundle directories, skipping hidden (staging) dataset/caller/version dirs."""
    bundles_root = Path(results_root) / "bundles"
    return sorted(p.parent for p in bundles_root.glob("*/*/*/manifest.json")
                  if not any(part.startswith(".")
                             for part in p.parent.relative_to(bundles_root).parts))


def rescore(results_root, check: bool = False,
            skipped: Callable[[str], None] | None = None) -> list[str]:
    """Recompute every bundle's scores/; return ids whose stored scores differ.

    With check=True nothing is written (used by CI). Truthless bundles (manifest
    "truthless": true) have no scores: they are skipped and passed to skipped(bid);
    bench check validates them.
    Every bundle is scored before anything is written, so a scoring failure in any
    bundle leaves all stored scores as they were.
    """
    stale = []
    pending = []
    bundles_root = Path(results_root) / "bundles"
    for bundle_dir in iter_bundles(results_root):
        bid = bundle_dir.relative_to(bundles_root).as_posix()
        try:
            if read_manifest(bundle_dir / "manifest.json").get("truthless") is True:
                if skipped:
                    skipped(bid)
                continue
            new = compute_scores(results_root, bundle_dir)
        except BenchError as exc:
            raise BenchError(f"{bid}: {exc}") from exc
        scores = bundle_dir / "scores"
        names = set(SCORE_FILES) | set(new) | {f"completed/{n}" for n in PRIMARY_FILES}
        old = {n: (scores / n).read_bytes() for n in sorted(names) if (scores / n).is_file()}
        if old != new:
            stale.append(bid)
            pending.append((scores, new))
    if not check:
        for scores, new in pending:
            _replace_files(scores, new)
    return stale


def _replace_files(directory: Path, files: dict[str, bytes]) -> None:
    """Write each file to <name>.tmp, then os.replace it (atomic per file)."""
    for name, data in files.items():
        tmp_name = f"{name}.tmp"
        write_files(directory, {tmp_name: data})
        os.replace(directory / tmp_name, directory / name)
