# bench/rescore.py
"""Score result bundles from their stored calls using the pipeline's scoring code."""
from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from bench.datasets import load_dataset, truth_bytes
from bench.io import BenchError, json_bytes, read_content, sha256_bytes, write_files
from scoring import combine_reports, score_calls

# Any change to these files changes scoring_version (recorded in scores/scoring.json).
SCORING_FILES = ("scoring/score_calls.py", "scoring/combine_reports.py")
SCORE_FILES = ("correctness.tsv", "precision.tsv", "scoring.json")


def scoring_version(repo_root=".") -> str:
    digest = hashlib.sha256()
    for rel in SCORING_FILES:
        digest.update(rel.encode() + b"\0" + (Path(repo_root) / rel).read_bytes() + b"\0")
    return digest.hexdigest()[:16]


def compute_scores(results_root, bundle_dir, repo_root=".") -> dict[str, bytes]:
    bundle_dir = Path(bundle_dir)
    m = json.loads((bundle_dir / "manifest.json").read_text())
    ds = load_dataset(results_root, m["dataset"])
    scoring = ds["meta"]["scoring"]
    caller = m["caller"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        report_root = tmp / "report"
        for sample in m["samples"]:
            if ds["truth"].get(sample) != m["truth_sha256"][sample]:
                raise BenchError(f"{m['bundle_id']}: truth for {sample} differs "
                                 "from the registered dataset")
            calls = read_content(bundle_dir / "calls" / f"{sample}.tsv.gz")
            if sha256_bytes(calls) != m["calls_sha256"][sample]:
                raise BenchError(f"{m['bundle_id']}: calls for {sample} fail their checksum")
            truth_path = tmp / "truth" / f"{sample}.tsv"
            calls_path = tmp / "calls" / f"{sample}.tsv"
            write_files(tmp, {f"truth/{sample}.tsv": truth_bytes(ds, sample),
                              f"calls/{sample}.tsv": calls})
            summary, _matches, _fps, precision_row = score_calls.score(
                truth_path, calls_path, sample, caller,
                int(scoring["match_window"]), scoring["coordinate_policy"])
            out = report_root / "per_sample" / caller / sample
            out.mkdir(parents=True)
            score_calls._write(out / "correctness.tsv", summary)
            score_calls._write(out / "precision.tsv", [precision_row])
        samples_tsv = ds["root"] / "samples.tsv"
        combine_reports._combine_correctness(report_root, samples_tsv, tmp / "correctness.tsv")
        combine_reports._combine_precision(report_root, samples_tsv, tmp / "precision.tsv")
        return {
            "correctness.tsv": (tmp / "correctness.tsv").read_bytes(),
            "precision.tsv": (tmp / "precision.tsv").read_bytes(),
            "scoring.json": json_bytes({**scoring, "scoring_version": scoring_version(repo_root)}),
        }
