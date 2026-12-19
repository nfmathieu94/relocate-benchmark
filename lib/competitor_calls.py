"""Parse competitor TE caller outputs into the normalized call schema (lib/calls.py).

Conventions, fixed 2026-12-19 before any competitor caller ran (docs/plans/
2026-12-19-competitor-batch1.md):

- position: the 1-based first base of the insertion interval the tool reports
  (BED/JSON start + 1). RelocaTE2/3 report chrom:start..end and are normalized to
  start the same way. Scoring then applies the dataset's tsd-interval policy.
- te_family: the tool's family name, mapped back to the benchmark library's header
  name when the adapter had to rename TEs (McClintock forbids '#', '/', '-', ...).
  TELR nested insertions ("a|b") use the first listed family.
- tsd: the tool's TSD sequence when it reports one, else "UNK".
- status: "homozygous"/"heterozygous" only when the tool reports a diploid genotype
  (TELR's Sniffles 1/1, 0/1); otherwise "unknown". Status accuracy is therefore not
  comparable for tools without genotypes; detection metrics (F1) are.
- TEMP2 filter: McClintock 2's published post-processing defaults
  (config/temp2/temp2_post.py at 1e1d993: support class "1p1" and frequency >= 0.1).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator

# McClintock README "McClintock Input Files": invalid symbols in feature names.
_MCC_INVALID = re.compile(r"""[;&()|*?\[\]~{}<!^",\\$/+\-#\s]""")

TEMP2_CLASSES = ("1p1",)
TEMP2_MIN_FREQUENCY = 0.1
_GENOTYPE = {"1/1": "homozygous", "0/1": "heterozygous", "1/0": "heterozygous"}


class BenchInputError(ValueError):
    """A caller output or input file does not have the documented format."""


def mcclintock_safe_name(name: str) -> str:
    """Library header name -> a McClintock-safe family name.

    Drops the RepeatMasker "#class/family" suffix, then replaces each invalid symbol
    with "_".
    """
    return _MCC_INVALID.sub("_", name.split("#", 1)[0])


def sanitize_te_fasta(text: str) -> tuple[str, dict[str, str]]:
    """Rename FASTA headers to safe names; return (fasta, {safe: original})."""
    out, mapping = [], {}
    for line in text.splitlines():
        if line.startswith(">"):
            original = line[1:].split()[0] if line[1:].split() else ""
            safe = mcclintock_safe_name(original)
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


def parse_mcclintock_bed(path, caller: str, sample: str,
                         name_map: dict[str, str]) -> Iterator[dict]:
    """Non-reference rows of a McClintock <sample>_<method>_nonredundant.bed."""
    with open(path) as fh:
        for n, line in enumerate(fh, 1):
            line = line.rstrip("\n")
            if not line or line.startswith(("track", "#")):
                continue
            f = line.split("\t")
            if len(f) < 6:
                raise BenchInputError(f"{path}:{n}: expected 6 BED columns")
            parts = f[3].split("|")
            if len(parts) < 5:
                raise BenchInputError(f"{path}:{n}: BED name {f[3]!r} is not "
                                      "family|type|...|sample|method")
            if parts[1] != "non-reference":
                continue
            yield _row(f[0], int(f[1]) + 1, name_map.get(parts[0], parts[0]), "UNK",
                       f[5], "unknown", caller, sample)


def parse_temp2_insertion_bed(path, caller: str, sample: str,
                              name_map: dict[str, str] | None = None,
                              classes=TEMP2_CLASSES,
                              min_frequency: float = TEMP2_MIN_FREQUENCY) -> Iterator[dict]:
    """TEMP2 <prefix>.insertion.bed (15 columns), McClintock 2's post filter applied."""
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
            tsd = "" if f[11].lower() == "unknown" else f[11].upper()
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
    args = ap.parse_args(argv)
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
