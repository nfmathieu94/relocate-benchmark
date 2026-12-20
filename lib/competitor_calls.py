"""Parse competitor TE caller outputs into the normalized call schema (lib/calls.py).

Conventions, fixed 2026-12-19 before any competitor caller ran (docs/plans/
2026-12-19-competitor-batch1.md):

- position: the 1-based first base of the insertion interval the tool reports
  (BED/JSON start + 1). RelocaTE2/3 report chrom:start..end and are normalized to
  start the same way. Scoring then applies the dataset's tsd-interval policy.
- te_family: the tool's family name, mapped back to the benchmark library's header
  name. Every adapter gives the tool the same renamed library (safe_te_name): the
  benchmark names are "Name#Class/Family", and tools treat '#' (RepeatMasker class),
  ':' (TEMP2 column 4) and '|' (TELR nested families) as separators.
  TELR nested insertions ("a|b") use the first listed family.
- tsd: the tool's TSD when it is a DNA sequence ([ACGTN]+), else "UNK"; never derived
  from coordinates.
- status: "homozygous"/"heterozygous" only when the tool reports a diploid genotype
  (TELR's Sniffles 1/1, 0/1); otherwise "unknown". Status accuracy is therefore not
  comparable for tools without genotypes; detection metrics (F1) are.
- TEMP2 filter: support class "1p1" and frequency >= 0.1, the published default of
  the McClintock 2 benchmark (bergmanlab/mcclintock config/temp2/temp2_post.py at
  1e1d993); TEMP2's README asks users to filter low-support calls but gives no rule.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator

# Characters replaced in TE names: shell/meta symbols, separators the tools use
# (# RepeatMasker class, : TEMP2 fields, | TELR nested families) and whitespace.
_UNSAFE = re.compile(r"""[;&()|*?\[\]~{}<!^",\\$/+\-#:\s]""")

_DNA = re.compile(r"[ACGTN]+")

TEMP2_CLASSES = ("1p1",)
TEMP2_MIN_FREQUENCY = 0.1
_GENOTYPE = {"1/1": "homozygous", "0/1": "heterozygous", "1/0": "heterozygous"}


class BenchInputError(ValueError):
    """A caller output or input file does not have the documented format."""


def safe_te_name(name: str) -> str:
    """Library header name -> a tool-safe family name.

    Drops the RepeatMasker "#class/family" suffix, then replaces each invalid symbol
    with "_".
    """
    return _UNSAFE.sub("_", name.split("#", 1)[0])


def sanitize_te_fasta(text: str) -> tuple[str, dict[str, str]]:
    """Rename FASTA headers to safe names; return (fasta, {safe: original})."""
    out, mapping = [], {}
    for line in text.splitlines():
        if line.startswith(">"):
            original = line[1:].split()[0] if line[1:].split() else ""
            safe = safe_te_name(original)
            if not safe or safe == "_" * len(safe):
                raise BenchInputError(f"TE name {original!r} has no usable characters")
            if safe in mapping:
                raise BenchInputError(f"TE names {mapping[safe]!r} and {original!r} collide "
                                      f"as {safe!r}")
            mapping[safe] = original
            out.append(f">{safe}")
        elif line.strip():
            out.append(line.strip())
    return "".join(f"{line}\n" for line in out), mapping


def write_name_map(mapping: dict[str, str], path) -> None:
    rows = "".join(f"{safe}\t{original}\n" for safe, original in sorted(mapping.items()))
    Path(path).write_text("safe_name\toriginal_name\n" + rows)


def read_name_map(path) -> dict[str, str]:
    lines = Path(path).read_text().splitlines()
    if not lines or lines[0] != "safe_name\toriginal_name":
        raise BenchInputError(f"{path}: not a TE name map")
    return dict(line.split("\t", 1) for line in lines[1:] if line)


def _row(chrom, position, family, tsd, strand, status, caller, sample) -> dict:
    return {"chrom": chrom, "position": int(position), "te_family": family,
            "tsd": tsd or "UNK", "strand": strand, "status": status,
            "caller": caller, "sample": sample}


def parse_temp2_insertion_bed(path, caller: str, sample: str,
                              name_map: dict[str, str] | None = None,
                              classes=TEMP2_CLASSES,
                              min_frequency: float = TEMP2_MIN_FREQUENCY) -> Iterator[dict]:
    """TEMP2 <prefix>.insertion.bed (15 columns), the published post filter applied."""
    name_map = name_map or {}
    with open(path) as fh:
        for n, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            f = line.split("\t")
            if len(f) != 15:
                raise BenchInputError(f"{path}:{n}: expected 15 columns, found {len(f)}")
            if not f[1].isdigit():   # a header line without '#'
                continue
            if f[6] not in classes or float(f[4]) < min_frequency:
                continue
            family = f[3].split(":")[0]
            # TEMP2 v1.0.3 writes coordinates here ("Chr1:83543-83551"), not the sequence
            # its README describes: keep only a DNA sequence, else UNK (never derived).
            tsd = f[11].upper() if _DNA.fullmatch(f[11].upper()) else ""
            yield _row(f[0], int(f[1]) + 1, name_map.get(family, family), tsd, f[5],
                       "unknown", caller, sample)


def parse_telr_json(path, caller: str, sample: str,
                    name_map: dict[str, str] | None = None) -> Iterator[dict]:
    """Non-reference records of TELR's <sample>.telr.json (0-based starts)."""
    name_map = name_map or {}
    records = json.loads(Path(path).read_text())
    if not isinstance(records, list):
        raise BenchInputError(f"{path}: expected a list of insertion records")
    for rec in records:
        if rec.get("type") != "non-reference":
            continue
        family = str(rec["family"]).split("|")[0]
        yield _row(rec["chrom"], int(rec["start"]) + 1, name_map.get(family, family),
                   (rec.get("tsd_sequence") or "").upper(), rec.get("strand") or ".",
                   _GENOTYPE.get(rec.get("genotype") or "", "unknown"), caller, sample)


def tldr_library(safe_fasta: str, name_map: dict[str, str]) -> str:
    """Safe library -> TLDR's required headers `>Superfamily:Subfamily` (README -e).

    Subfamily is the safe name (scored, mapped back through name_map); Superfamily is the
    part after the last '/' of the original "#Class/Family" annotation, else the class,
    else "TE", made safe so the header splits on ':' into exactly two parts.
    """
    out = []
    for line in safe_fasta.splitlines():
        if line.startswith(">"):
            safe = line[1:].strip()
            original = name_map.get(safe, safe)
            annotation = original.split("#", 1)[1] if "#" in original else ""
            superfamily = safe_te_name(annotation.split("/")[-1]) if annotation else "TE"
            out.append(f">{superfamily or 'TE'}:{safe}")
        else:
            out.append(line)
    return "".join(f"{line}\n" for line in out)


TLDR_REQUIRED = ("Chrom", "Start", "Strand", "Subfamily", "TSD", "Filter")


def parse_tldr_table(path, caller: str, sample: str,
                     name_map: dict[str, str] | None = None) -> Iterator[dict]:
    """PASS rows of TLDR's <outbase>.table.txt (Start = 0-based first TSD base).

    Only Filter == "PASS" is kept (TLDR's own filter, README "Filter"). The family is the
    Subfamily column (the safe library name), mapped back to the library's header name.
    """
    name_map = name_map or {}
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        missing = [c for c in TLDR_REQUIRED if c not in header]
        if missing:
            raise BenchInputError(f"{path}: TLDR table lacks columns {', '.join(missing)}")
        idx = {c: header.index(c) for c in TLDR_REQUIRED}
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) != len(header) or f[idx["Filter"]] != "PASS":
                continue
            fam = f[idx["Subfamily"]]
            tsd = f[idx["TSD"]]
            yield _row(f[idx["Chrom"]], int(f[idx["Start"]]) + 1, name_map.get(fam, fam),
                       "" if tsd in ("NA", "") else tsd.upper(), f[idx["Strand"]],
                       "unknown", caller, sample)


def rmout_to_bed6(path) -> list[str]:
    """RepeatMasker .out -> bed6 lines (chrom, 0-based start, end, repeat, SW score, strand).

    The TE copies TEMP2 takes with -t ("Transposon copies annotated in genome in bed6
    format"); the name is the repeat (the safe library name), "C" strand becomes "-".
    """
    lines = []
    with open(path) as fh:
        for n, line in enumerate(fh, 1):
            f = line.split()
            if not f or not f[0].isdigit():
                continue   # header lines and blanks
            if len(f) < 14 or not f[5].isdigit() or not f[6].isdigit() or f[8] not in "+C":
                raise BenchInputError(f"{path}:{n}: not a RepeatMasker .out row")
            strand = "-" if f[8] == "C" else "+"
            lines.append("\t".join([f[4], str(int(f[5]) - 1), f[6], f[9], f[0], strand]))
    return lines


def main(argv=None) -> int:
    """`python -m lib.competitor_calls sanitize --fasta TE.fa --outdir DIR`.

    Writes DIR/te_library.safe.fa and DIR/te_name_map.tsv (adapters run it before the
    tool, so every adapter renames TEs the same way).
    """
    import argparse
    import sys
    ap = argparse.ArgumentParser(description=main.__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("sanitize")
    sp.add_argument("--fasta", required=True, type=Path)
    sp.add_argument("--outdir", required=True, type=Path)
    tp = sub.add_parser("tldr-library", help="write DIR/tldr_library.fa from the safe "
                        "library and name map already in DIR")
    tp.add_argument("--outdir", required=True, type=Path)
    bp = sub.add_parser("rmout-bed6", help="RepeatMasker .out -> bed6 (TEMP2 -t)")
    bp.add_argument("--rmout", required=True, type=Path)
    bp.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    if args.cmd == "rmout-bed6":
        lines = rmout_to_bed6(args.rmout)
        args.out.write_text("".join(f"{line}\n" for line in lines))
        print(f"{len(lines)} TE copies -> {args.out}")
        return 0
    if args.cmd == "tldr-library":
        text = tldr_library((args.outdir / "te_library.safe.fa").read_text(),
                            read_name_map(args.outdir / "te_name_map.tsv"))
        (args.outdir / "tldr_library.fa").write_text(text)
        print(f"TLDR library -> {args.outdir}/tldr_library.fa")
        return 0
    try:
        fasta, mapping = sanitize_te_fasta(args.fasta.read_text())
    except BenchInputError as exc:
        print(f"ERROR: {args.fasta}: {exc}", file=sys.stderr)
        return 1
    args.outdir.mkdir(parents=True, exist_ok=True)
    (args.outdir / "te_library.safe.fa").write_text(fasta)
    write_name_map(mapping, args.outdir / "te_name_map.tsv")
    print(f"{len(mapping)} TE names sanitized -> {args.outdir}/te_library.safe.fa")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
