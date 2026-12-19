#!/usr/bin/env python3
"""Normalize TELR <sample>.telr.json -> calls.normalized.tsv (lib/competitor_calls.py)."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.calls import write_normalized
from lib.competitor_calls import parse_telr_json, read_name_map

CALLER = "telr"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--outdir", required=True, type=Path)
    ap.add_argument("--sample", required=True)
    ap.add_argument("--te-name", default="repeat")   # uniform normalizer CLI; unused
    ap.add_argument("--target", default="ALL")       # uniform normalizer CLI; unused
    ap.add_argument("--caller", default=CALLER)
    args = ap.parse_args(argv)
    path = args.outdir / "raw" / f"{args.sample}.telr.json"
    if not path.is_file():
        raise FileNotFoundError(f"TELR output missing: {path}")
    name_map = read_name_map(args.outdir / "inputs" / "te_name_map.tsv")
    rows = list(parse_telr_json(path, caller=args.caller, sample=args.sample,
                                name_map=name_map))
    write_normalized(rows, args.outdir / "calls.normalized.tsv")
    print(f"{args.caller} {args.sample}: {len(rows)} calls", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
