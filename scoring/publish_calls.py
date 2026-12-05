#!/usr/bin/env python3
"""Publish a task's normalized calls into its report dir under the caller key.

Adapters write ``calls.normalized.tsv`` with their own caller name (the
relocate3 adapter always writes ``relocate3``, whatever the configured caller
key). combine_reports.py keeps only rows whose ``caller`` matches their
``per_sample/<caller>/`` directory, so the published copy carries the caller
key, as score_calls.py ``--caller`` does on the truth path. Every other byte
of each row is kept. The output is written atomically.
"""
from __future__ import annotations

import argparse
import csv
import os
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--calls", required=True, type=Path, help="calls.normalized.tsv")
    ap.add_argument("--caller", required=True, help="configured caller key")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)

    with open(args.calls, newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        fields = reader.fieldnames or []
        if "caller" not in fields:
            raise ValueError(f"no caller column in {args.calls}")
        rows = list(reader)
    for row in rows:
        row["caller"] = args.caller

    args.out.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.out.with_name(f".{args.out.name}.tmp.{os.getpid()}")
    with open(temporary, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
