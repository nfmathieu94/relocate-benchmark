#!/usr/bin/env python3
"""Normalize RelocaTE3 long-read characterized output -> calls.normalized.tsv.

``run-all --read-type <long>`` writes the short-read characTErized format
(8 leading columns, then TE-family metadata columns that are ignored here).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.calls import parse_characterized_txt, write_normalized

CALLER = "relocate3-longread"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", required=True, type=Path)   # the caller OUTDIR
    ap.add_argument("--sample", required=True)
    ap.add_argument("--te-name", default="repeat")
    ap.add_argument("--target", default="ALL")
    ap.add_argument("--caller", default=CALLER,
                    help=f"caller column value (default: {CALLER})")
    args = ap.parse_args(argv)

    txt = (
        args.outdir
        / "raw"
        / "results"
        / f"{args.target}.{args.te_name}.all_nonref_insert.characTErized.txt"
    )
    if not txt.is_file():
        raise FileNotFoundError(f"RelocaTE3 long-read characterized TXT missing: {txt}")

    rows = list(parse_characterized_txt(txt, caller=args.caller, sample=args.sample))
    write_normalized(rows, args.outdir / "calls.normalized.tsv")
    print(f"{args.caller} {args.sample}: {len(rows)} calls", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
