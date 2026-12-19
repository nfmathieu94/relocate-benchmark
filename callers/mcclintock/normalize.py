#!/usr/bin/env python3
"""Normalize McClintock nonredundant BEDs -> calls.mcc-<method>.normalized.tsv.

One file per method in OUTDIR/mcc_methods.txt (caller "mcc-<method>"); with exactly
one method it is also written as calls.normalized.tsv, the file the pipeline scores.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.calls import write_normalized
from lib.competitor_calls import parse_mcclintock_bed, read_name_map


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", required=True, type=Path)
    ap.add_argument("--sample", required=True)
    ap.add_argument("--te-name", default="repeat")   # uniform normalizer CLI; unused
    ap.add_argument("--target", default="ALL")       # uniform normalizer CLI; unused
    args = ap.parse_args(argv)
    methods = (args.outdir / "mcc_methods.txt").read_text().strip().split(",")
    name_map = read_name_map(args.outdir / "inputs" / "te_name_map.tsv")
    for method in methods:
        bed = (args.outdir / "raw" / args.sample / "results" / method
               / f"{args.sample}_{method}_nonredundant.bed")
        if not bed.is_file():
            raise FileNotFoundError(f"McClintock {method} output missing: {bed}")
        caller = f"mcc-{method}"
        rows = list(parse_mcclintock_bed(bed, caller=caller, sample=args.sample,
                                         name_map=name_map))
        write_normalized(rows, args.outdir / f"calls.{caller}.normalized.tsv")
        if len(methods) == 1:
            write_normalized(rows, args.outdir / "calls.normalized.tsv")
        print(f"{caller} {args.sample}: {len(rows)} calls", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
