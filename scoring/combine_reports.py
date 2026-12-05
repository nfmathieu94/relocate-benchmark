#!/usr/bin/env python3
"""Aggregate per-sample benchmark outputs into two combined tables.

Reads per-sample ``correctness.tsv`` files under
``<report-root>/per_sample/<caller>/<sample>/`` and per-sample resource rows
under ``<report-root>/resources/<caller>/<sample>.tsv`` and writes:
    <report-root>/correctness.tsv - all correctness rows, joined with
        coverage/replicate from the panel manifest (samples.tsv)
    <report-root>/precision.tsv   - all per-sample precision rows, joined with
        coverage/replicate from the panel manifest (samples.tsv)
    <report-root>/resources.tsv   - all resource rows (union of columns)

With ``--no-truth`` (a ``truth = false`` dataset: real reads, never scored)
it writes instead, leaving any correctness/precision tables untouched:
    <report-root>/samples.tsv     - the normalized panel manifest (from
        ``--panel-root``/``--read-type``; there is no exported truth dir)
    <report-root>/resources.tsv   - as above, joined with samples.tsv
    <report-root>/calls.tsv       - every normalized call, one row per call,
        from ``per_sample/<caller>/<sample>/calls.normalized.tsv``, joined
        with samples.tsv and sorted by caller, sample, chrom, position
"""
from __future__ import annotations

import argparse
import csv
import glob
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.panel import PANEL_READ_TYPES, read_panel_manifest


def _read_tsv(path):
    with open(path) as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        return reader.fieldnames or [], list(reader)


SAMPLE_META_FIELDS = (
    "coverage",
    "replicate",
    "dataset_id",
    "divergence_percent",
    "divergence_replicate",
    # Long-read panels only; _join_sample_meta adds a column only when some
    # sample has a value, so short-read tables are unchanged.
    "platform",
    "read_type",
)


def _load_sample_meta(samples_path):
    """Return selected experimental metadata keyed by normalized sample."""
    meta = {}
    if samples_path is None or not Path(samples_path).is_file():
        return meta
    _, rows = _read_tsv(samples_path)
    for row in rows:
        meta[row["sample"]] = {
            field: row.get(field, "") for field in SAMPLE_META_FIELDS
        }
    return meta


def _join_sample_meta(rows, out_fields, meta):
    """Attach manifest conditions and return the expanded output field order."""
    present = [
        field
        for field in SAMPLE_META_FIELDS
        if any(values.get(field, "") != "" for values in meta.values())
    ]
    fields = [field for field in out_fields if field not in present]
    idx = fields.index("sample") + 1 if "sample" in fields else len(fields)
    fields[idx:idx] = present
    for row in rows:
        row.update(meta.get(row.get("sample", ""), {}))
    return fields


def _int_or_inf(value):
    try:
        return (0, int(value))
    except (TypeError, ValueError):
        return (1, str(value))


def _belongs_to_caller_dir(path, rows, caller_parent):
    """Return whether every row's caller matches its containing caller directory.

    This prevents renamed/archive directories left under ``reports/per_sample``
    or ``reports/resources`` from being combined with the active reports. For
    example, rows that still say ``relocate3-bwa-bwa`` must not be loaded from a
    directory renamed to ``relocate3-bwa-bwa.pre-te-family-fix``.
    """
    expected = Path(path).parents[caller_parent].name
    observed = {row.get("caller", "") for row in rows}
    if observed and observed != {expected}:
        print(
            f"WARNING: skipping archived or misplaced report {path}: "
            f"directory caller={expected!r}, row caller(s)={sorted(observed)!r}",
            file=sys.stderr,
        )
        return False
    return True


def _combine_correctness(report_root, samples_path, out_path):
    meta = _load_sample_meta(samples_path)
    paths = sorted(glob.glob(str(report_root / "per_sample" / "*" / "*" / "correctness.tsv")))
    rows = []
    # Union of columns across all files (preserving first-seen order) so newer
    # columns such as cellular_fraction/expected_vaf are carried through even if
    # the first file scanned predates them.
    base_fields = []
    seen = set()
    for path in paths:
        fields, file_rows = _read_tsv(path)
        if not _belongs_to_caller_dir(path, file_rows, caller_parent=1):
            continue
        for f in fields:
            if f not in seen:
                seen.add(f)
                base_fields.append(f)
        rows.extend(file_rows)

    if not rows:
        print(f"WARNING: no correctness rows found under {report_root}/per_sample", file=sys.stderr)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("")
        return

    out_fields = _join_sample_meta(rows, list(base_fields), meta)

    rows.sort(key=lambda r: (
        r.get("caller", ""),
        _int_or_inf(r.get("divergence_percent")),
        _int_or_inf(r.get("coverage")),
        _int_or_inf(r.get("replicate")),
        r.get("biological_class", ""),
        r.get("cellular_fraction", ""),
        r.get("te_group", ""),
        r.get("te_class", ""),
        r.get("te_order", ""),
        r.get("te_superfamily", ""),
    ))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=out_fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _combine_precision(report_root, samples_path, out_path):
    meta = _load_sample_meta(samples_path)
    paths = sorted(glob.glob(str(report_root / "per_sample" / "*" / "*" / "precision.tsv")))
    rows = []
    base_fields = []
    seen = set()
    for path in paths:
        fields, file_rows = _read_tsv(path)
        if not _belongs_to_caller_dir(path, file_rows, caller_parent=1):
            continue
        for f in fields:
            if f not in seen:
                seen.add(f)
                base_fields.append(f)
        rows.extend(file_rows)

    if not rows:
        print(f"WARNING: no precision rows found under {report_root}/per_sample", file=sys.stderr)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text("")
        return

    out_fields = _join_sample_meta(rows, list(base_fields), meta)

    rows.sort(key=lambda r: (
        r.get("caller", ""),
        _int_or_inf(r.get("divergence_percent")),
        _int_or_inf(r.get("coverage")),
        _int_or_inf(r.get("replicate")),
    ))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=out_fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _combine_resources(report_root, samples_path, out_path):
    meta = _load_sample_meta(samples_path)
    paths = sorted(glob.glob(str(report_root / "resources" / "*" / "*.tsv")))
    rows = []
    fields = []
    seen = set()
    for path in paths:
        file_fields, file_rows = _read_tsv(path)
        if not _belongs_to_caller_dir(path, file_rows, caller_parent=0):
            continue
        for f in file_fields:
            if f not in seen:
                seen.add(f)
                fields.append(f)
        rows.extend(file_rows)

    fields = _join_sample_meta(rows, fields, meta)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        print(f"WARNING: no resource rows found under {report_root}/resources", file=sys.stderr)
        # Write just the header if we discovered columns, else an empty file.
        if fields:
            with open(out_path, "w", newline="") as fh:
                fh.write("\t".join(fields) + "\n")
        else:
            out_path.write_text("")
        return

    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# Normalized-manifest fields that only describe the truth contract; a
# truthless samples.tsv leaves them out.
_TRUTH_ONLY_FIELDS = ("truth_tsv",)


# Short-read panels carry no read_type/platform columns (lib/panel.py sets
# them for long reads only). Truthless tables fill them so every real-data
# table says what it was; truth-dataset tables are left as they were.
_TRUTHLESS_SHORT_FILL = {"read_type": "short", "platform": "illumina"}


def _write_truthless_samples(panel_root, read_type, out_path):
    manifest = read_panel_manifest(panel_root, read_type=read_type)
    if read_type == "short":
        for row in manifest:
            for field, value in _TRUTHLESS_SHORT_FILL.items():
                if not (row.get(field) or "").strip():
                    row[field] = value
    fields = []
    for row in manifest:
        for field in row:
            if field not in fields and field not in _TRUTH_ONLY_FIELDS:
                fields.append(field)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(manifest)


def _combine_calls(report_root, samples_path, out_path):
    meta = _load_sample_meta(samples_path)
    paths = sorted(glob.glob(str(report_root / "per_sample" / "*" / "*" / "calls.normalized.tsv")))
    rows = []
    fields = []
    for path in paths:
        file_fields, file_rows = _read_tsv(path)
        if not _belongs_to_caller_dir(path, file_rows, caller_parent=1):
            continue
        for f in file_fields:
            if f not in fields:
                fields.append(f)
        rows.extend(file_rows)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        print(f"WARNING: no normalized calls found under {report_root}/per_sample", file=sys.stderr)
        if not fields:
            out_path.write_text("")
            return
    fields = _join_sample_meta(rows, fields, meta)
    rows.sort(key=lambda r: (
        r.get("caller", ""),
        r.get("sample", ""),
        r.get("chrom", ""),
        _int_or_inf(r.get("position")),
    ))
    with open(out_path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report-root", required=True, type=Path)
    ap.add_argument("--samples", type=Path,
                    help="exported truth samples.tsv (required unless --no-truth)")
    ap.add_argument("--out-correctness", type=Path)
    ap.add_argument("--out-precision", type=Path)
    ap.add_argument("--out-resources", type=Path)
    ap.add_argument("--no-truth", action="store_true",
                    help="truth = false dataset: write samples, resources and calls only")
    ap.add_argument("--panel-root", type=Path, help="panel root (with --no-truth)")
    ap.add_argument("--read-type", default="short", choices=PANEL_READ_TYPES,
                    help="dataset read type (with --no-truth)")
    args = ap.parse_args(argv)

    out_res = args.out_resources or (args.report_root / "resources.tsv")

    if args.no_truth:
        if args.panel_root is None:
            ap.error("--no-truth requires --panel-root")
        samples = args.report_root / "samples.tsv"
        _write_truthless_samples(args.panel_root, args.read_type, samples)
        _combine_resources(args.report_root, samples, out_res)
        _combine_calls(args.report_root, samples, args.report_root / "calls.tsv")
        return 0

    if args.samples is None:
        ap.error("--samples is required unless --no-truth")
    out_corr = args.out_correctness or (args.report_root / "correctness.tsv")
    out_prec = args.out_precision or (args.report_root / "precision.tsv")

    _combine_correctness(args.report_root, args.samples, out_corr)
    _combine_precision(args.report_root, args.samples, out_prec)
    _combine_resources(args.report_root, args.samples, out_res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
