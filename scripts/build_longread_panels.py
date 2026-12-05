#!/usr/bin/env python3
"""Build the real-data panels of the long-read profile (symlinks + manifests).

Writes, under ``--out-root`` (default ``panels``, run from the repo root):

  real_ont/panel_manifest.tsv           sample coverage replicate reads
  real_ont/reads/<line>.ont.fq.gz       -> <ont-dir>/<line>.ont.fq.gz
  real_illumina/panel_manifest.tsv      sample coverage replicate r1 r2
  real_illumina/reads/<lib>/R1.fastq.gz -> <illumina-dir>/<lib>_trim_R1.fastq.gz
  real_illumina/reads/<lib>/R2.fastq.gz -> <illumina-dir>/<lib>_trim_R2.fastq.gz

Reads are never copied. ``coverage`` is 0 on every row: real-data depth is
unknown, and the dashboard expects an integer. ``replicate`` is 1 for ONT
(one file per line) and 1..n per line for Illumina, in CSV order. A line's
Illumina libraries are the CSV rows whose library name, up to the first
``_``, equals the line.

Rerun-safe: identical existing symlinks are kept; a symlink or file that points
elsewhere is an error (nothing is replaced); every source file is checked
before anything is written; manifests are written to a temp file and renamed.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_LINES = ["HEG4", "A119", "A123", "EG4", "NB"]
DEFAULT_ONT_DIRS = [
    Path("/rhome/nmath020/bigdata/nanopore_data/all_fq_final/concat_fq"),
    Path("/rhome/nmath020/bigdata/nanopore_data/UCD_03.16.2026_EG4_NB/concat_fq"),
]
DEFAULT_ILLUMINA_CSV = Path(
    "/bigdata/stajichlab/nmath020/pop2_and_pop3_analysis/find_TE/samp_files/"
    "all_trimmed_samples.csv"
)
DEFAULT_ILLUMINA_DIR = Path(
    "/bigdata/stajichlab/nmath020/pop2_and_pop3_analysis/find_TE/fq_input/trim"
)
# all_trimmed_samples.csv has used both header spellings.
LIBRARY_COLUMNS = ("Line", "STRAIN")
FILE_COLUMNS = ("File", "FILEBASE")
MATE_PLACEHOLDER = "R[12]"
UNKNOWN_COVERAGE = "0"


class PanelError(Exception):
    pass


def parse_args(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-root", type=Path, default=Path("panels"))
    ap.add_argument(
        "--lines",
        type=lambda s: [x.strip() for x in s.split(",") if x.strip()],
        default=list(DEFAULT_LINES),
        help="comma-separated lines (default: %(default)s)",
    )
    ap.add_argument(
        "--ont-dir",
        type=Path,
        action="append",
        help="directory holding <line>.ont.fq.gz; repeatable "
        "(default: the two nanopore_data concat_fq folders)",
    )
    ap.add_argument("--illumina-csv", type=Path, default=DEFAULT_ILLUMINA_CSV)
    ap.add_argument("--illumina-dir", type=Path, default=DEFAULT_ILLUMINA_DIR)
    args = ap.parse_args(argv)
    if args.ont_dir is None:
        args.ont_dir = list(DEFAULT_ONT_DIRS)
    if not args.lines:
        ap.error("--lines must name at least one line")
    return args


def _source(path: Path) -> str:
    """Absolute (not resolved) source path; must exist as a file."""
    if not path.is_file():
        raise PanelError(f"missing source file: {path}")
    return os.path.abspath(path)


def ont_plan(lines, ont_dirs):
    rows, links = [], []
    for line in lines:
        name = f"{line}.ont.fq.gz"
        hits = [d / name for d in ont_dirs if (d / name).exists()]
        if not hits:
            raise PanelError(
                f"no ONT reads for line {line}: {name} not in "
                + ", ".join(str(d) for d in ont_dirs)
            )
        if len(hits) > 1:
            raise PanelError(
                f"ambiguous ONT reads for line {line}: "
                + ", ".join(str(h) for h in hits)
            )
        rel = f"reads/{name}"
        links.append((rel, _source(hits[0])))
        rows.append([line, UNKNOWN_COVERAGE, "1", rel])
    return ["sample", "coverage", "replicate", "reads"], rows, links


def _column(fieldnames, choices, csv_path):
    for name in choices:
        if name in fieldnames:
            return name
    raise PanelError(f"{csv_path}: none of the columns {', '.join(choices)} found")


def illumina_plan(lines, csv_path: Path, trim_dir: Path):
    if not csv_path.is_file():
        raise PanelError(f"missing Illumina sample sheet: {csv_path}")
    with csv_path.open(newline="") as fh:
        reader = csv.DictReader(fh)
        lib_col = _column(reader.fieldnames or [], LIBRARY_COLUMNS, csv_path)
        file_col = _column(reader.fieldnames or [], FILE_COLUMNS, csv_path)
        by_line: dict[str, list[tuple[str, str]]] = {line: [] for line in lines}
        seen = set()
        for rec in reader:
            lib = (rec.get(lib_col) or "").strip()
            line = lib.split("_", 1)[0]
            if line not in by_line:
                continue
            if lib in seen:
                raise PanelError(f"{csv_path}: duplicate library {lib}")
            seen.add(lib)
            filebase = (rec.get(file_col) or "").strip()
            if filebase.count(MATE_PLACEHOLDER) != 1:
                raise PanelError(
                    f"{csv_path}: library {lib} file {filebase!r} lacks one {MATE_PLACEHOLDER}"
                )
            by_line[line].append((lib, filebase))
    empty = [line for line, libs in by_line.items() if not libs]
    if empty:
        raise PanelError(f"{csv_path}: no Illumina libraries for line(s) {', '.join(empty)}")
    rows, links = [], []
    for line in lines:
        for replicate, (lib, filebase) in enumerate(by_line[line], start=1):
            rels = []
            for mate in ("R1", "R2"):
                src = trim_dir / filebase.replace(MATE_PLACEHOLDER, mate)
                rel = f"reads/{lib}/{mate}.fastq.gz"
                links.append((rel, _source(src)))
                rels.append(rel)
            rows.append([lib, UNKNOWN_COVERAGE, str(replicate), *rels])
    return ["sample", "coverage", "replicate", "r1", "r2"], rows, links


def check_links(panel: Path, links) -> None:
    for rel, src in links:
        dest = panel / rel
        if dest.is_symlink():
            if os.readlink(dest) != src:
                raise PanelError(
                    f"refusing to replace {dest}: points to {os.readlink(dest)}, want {src}"
                )
        elif dest.exists():
            raise PanelError(f"refusing to replace non-symlink {dest}")


def apply_links(panel: Path, links) -> int:
    made = 0
    for rel, src in links:
        dest = panel / rel
        if dest.is_symlink():
            continue  # identical (checked)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(src)
        made += 1
    return made


def write_manifest(panel: Path, header, rows) -> str:
    text = "".join("\t".join(r) + "\n" for r in [header, *rows])
    path = panel / "panel_manifest.tsv"
    if path.is_file() and path.read_text() == text:
        return "unchanged"
    state = "rewritten" if path.exists() else "written"
    tmp = panel / f".panel_manifest.tsv.tmp.{os.getpid()}"
    with tmp.open("w", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)
    return state


def main(argv=None) -> int:
    args = parse_args(argv)
    print(f"[{datetime.now().isoformat(timespec='seconds')}] build_longread_panels")
    print(f"  out_root={args.out_root} lines={','.join(args.lines)}")
    print(f"  ont_dirs={','.join(str(d) for d in args.ont_dir)}")
    print(f"  illumina_csv={args.illumina_csv} illumina_dir={args.illumina_dir}")
    try:
        plans = {
            "real_ont": ont_plan(args.lines, args.ont_dir),
            "real_illumina": illumina_plan(args.lines, args.illumina_csv, args.illumina_dir),
        }
        for name, (_, _, links) in plans.items():
            check_links(args.out_root / name, links)
    except PanelError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    for name, (header, rows, links) in plans.items():
        panel = args.out_root / name
        panel.mkdir(parents=True, exist_ok=True)
        made = apply_links(panel, links)
        state = write_manifest(panel, header, rows)
        print(
            f"  {name}: {len(rows)} rows, {made} new / {len(links) - made} existing "
            f"symlinks, manifest {state}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
