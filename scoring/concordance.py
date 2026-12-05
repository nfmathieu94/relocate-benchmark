#!/usr/bin/env python3
"""Real-line concordance: long-read RelocaTE3 vs short-read RelocaTE3 vs RelocaTE2.

Real lines have no truth, so call sets are compared with each other. Reads the
config's ``[concordance]`` section:

    long_dataset    dataset key of the long-read run (sample id = line)
    short_dataset   dataset key of the short-read run (sample id = library;
                    line = text before the first ``_``)
    relocate2_calls RelocaTE2 characTErized TXT template with ``{library}``
    windows         match windows in bp, e.g. [10, 100]
    control_lines   lines expected to carry ~0 non-reference calls (e.g. NB)

Inputs are the combined ``<report_root>/datasets/<ds>/calls.tsv`` tables
(scoring/combine_reports.py --no-truth) and the RelocaTE2 files, read in place.
Sample lists come from each dataset's panel manifest. A sample counts as
present when it has rows in calls.tsv or a ``per_sample/<caller>/<sample>/
calls.normalized.tsv`` file (a zero-call run); otherwise it is skipped with a
warning, as is a missing RelocaTE2 file.

Position convention: every caller's position is the first coordinate of the
characTErized ``chrom:start..end`` field (lib/calls.parse_characterized_txt),
for RelocaTE2, short-read and long-read RelocaTE3 alike.

Matching (A vs B): same chrom, same family after score_calls._norm,
|pos_a - pos_b| <= window; 1:1 greedy nearest (all candidate pairs sorted by
distance, then pos_a, pos_b, input order). shared_same_status counts shared
pairs whose _norm(status) agrees.

Union of several call sets (per window): calls of the same chrom + family are
sorted by position; a cluster starts at the leftmost unclustered call and
takes every call within ``window`` bp of that start. Representative position =
lower median of member positions; status = most common _norm(status), ties
alphabetical.

Writes (atomic, LF) ``<report_root>/concordance/pairs.tsv`` and
``control.tsv``. ``--configured`` only reports whether the section exists
(exit 0 yes, 3 no) so pipeline/aggregate.sh can skip other profiles.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import tempfile
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.calls import parse_characterized_txt  # noqa: E402
from lib.config import load_config  # noqa: E402
from lib.panel import read_panel_manifest  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score_calls import _norm  # noqa: E402

EXIT_UNCONFIGURED = 3
R2_CALLER = "relocate2"
PAIRS_FIELDS = ["line", "comparison", "set_a", "set_b", "window", "n_a", "n_b", "shared",
                "shared_same_status", "a_only", "b_only", "jaccard"]
CONTROL_FIELDS = ["line", "set", "caller", "sample", "nonref_calls"]


def _warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr)


def family_key(te: str) -> str:
    return _norm(te)


def line_of_library(library: str) -> str:
    return library.split("_", 1)[0]


def _call(row: dict) -> dict:
    return {"chrom": row["chrom"], "position": int(row["position"]),
            "te_family": row["te_family"], "status": row.get("status", "")}


def match_sets(a: list[dict], b: list[dict], window: int):
    """1:1 greedy nearest matching. Returns (shared, shared_same_status, pairs)."""
    by_key = defaultdict(list)
    for j, c in enumerate(b):
        by_key[(c["chrom"], family_key(c["te_family"]))].append(j)
    cands = []
    for i, ca in enumerate(a):
        pa = int(ca["position"])
        for j in by_key.get((ca["chrom"], family_key(ca["te_family"])), ()):
            pb = int(b[j]["position"])
            d = abs(pa - pb)
            if d <= window:
                cands.append((d, pa, pb, i, j))
    cands.sort()
    used_a, used_b, pairs = set(), set(), []
    for _d, _pa, _pb, i, j in cands:
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((i, j))
    same = sum(_norm(a[i]["status"]) == _norm(b[j]["status"]) for i, j in pairs)
    return len(pairs), same, pairs


def union_calls(sets: list[list[dict]], window: int) -> list[dict]:
    """Merge call sets, collapsing same chrom+family calls within ``window``."""
    groups = defaultdict(list)
    for calls in sets:
        for c in calls:
            groups[(c["chrom"], family_key(c["te_family"]))].append(c)
    out = []
    for key in sorted(groups):
        members = sorted(groups[key], key=lambda c: int(c["position"]))
        k = 0
        while k < len(members):
            start = int(members[k]["position"])
            end = k
            while end < len(members) and int(members[end]["position"]) - start <= window:
                end += 1
            cluster = members[k:end]
            positions = [int(c["position"]) for c in cluster]
            counts = Counter(_norm(c["status"]) for c in cluster)
            status = min(counts, key=lambda s: (-counts[s], s))
            out.append({"chrom": key[0], "position": positions[(len(positions) - 1) // 2],
                        "te_family": cluster[0]["te_family"], "status": status})
            k = end
    return out


def pair_row(line, comparison, set_a, set_b, window, a, b) -> dict:
    shared, same, _ = match_sets(a, b, window)
    denom = len(a) + len(b) - shared
    return {"line": line, "comparison": comparison, "set_a": set_a, "set_b": set_b,
            "window": window, "n_a": len(a), "n_b": len(b), "shared": shared,
            "shared_same_status": same, "a_only": len(a) - shared, "b_only": len(b) - shared,
            "jaccard": f"{shared / denom:.6f}" if denom else ""}


def load_r2(path, library: str) -> list[dict]:
    return [_call(r) for r in parse_characterized_txt(path, caller=R2_CALLER, sample=library)]


def _load_dataset(cfg: dict, report_root: Path, dataset: str):
    """Return (caller, ordered sample ids, {present sample: calls})."""
    table = cfg["datasets"][dataset]
    caller = table["callers"][0]
    manifest = read_panel_manifest(Path(table["panel_root"]),
                                   read_type=table.get("read_type", "short"))
    samples = [row["sample"] for row in manifest]
    root = report_root / "datasets" / dataset
    calls: dict[str, list[dict]] = {}
    calls_tsv = root / "calls.tsv"
    if calls_tsv.is_file() and calls_tsv.stat().st_size:
        with open(calls_tsv, newline="") as fh:
            for row in csv.DictReader(fh, delimiter="\t"):
                if row.get("caller", caller) != caller:
                    continue
                calls.setdefault(row["sample"], []).append(_call(row))
    else:
        _warn(f"{dataset}: no combined calls at {calls_tsv}")
    present = {}
    for s in samples:
        if s in calls or (root / "per_sample" / caller / s / "calls.normalized.tsv").is_file():
            present[s] = calls.get(s, [])
        else:
            _warn(f"{dataset}: no calls for sample {s}; skipping its comparisons")
    return caller, samples, present


def _load_r2_sets(template: str, libraries: list[str]) -> dict[str, list[dict]]:
    out = {}
    for lib in libraries:
        path = Path(template.format(library=lib))
        if path.is_file():
            out[lib] = load_r2(path, lib)
        else:
            _warn(f"RelocaTE2 calls missing for {lib}: {path}; skipping")
    return out


def compute(cfg: dict, report_root: Path):
    conc = cfg["concordance"]
    windows = [int(w) for w in conc["windows"]]
    long_caller, long_samples, long_calls = _load_dataset(cfg, report_root, conc["long_dataset"])
    short_caller, libraries, short_calls = _load_dataset(cfg, report_root,
                                                         conc["short_dataset"])
    r2_calls = _load_r2_sets(conc["relocate2_calls"], libraries)

    libs_by_line = defaultdict(list)
    for lib in libraries:
        libs_by_line[line_of_library(lib)].append(lib)
    lines = sorted(set(long_samples) | set(libs_by_line))

    pairs = []
    for line in lines:
        libs = libs_by_line.get(line, [])
        s_libs = [lib for lib in libs if lib in short_calls]
        r_libs = [lib for lib in libs if lib in r2_calls]
        long_set = long_calls.get(line)
        for w in windows:
            if long_set is not None:
                la = f"long:{line}"
                for lib in s_libs:
                    pairs.append(pair_row(line, "long_vs_short", la, f"short:{lib}", w,
                                          long_set, short_calls[lib]))
                if s_libs:
                    pairs.append(pair_row(
                        line, "long_vs_short_union", la, f"short_union:{line}", w, long_set,
                        union_calls([short_calls[lib] for lib in s_libs], w)))
                for lib in r_libs:
                    pairs.append(pair_row(line, "long_vs_r2", la, f"r2:{lib}", w,
                                          long_set, r2_calls[lib]))
                if r_libs:
                    pairs.append(pair_row(
                        line, "long_vs_r2_union", la, f"r2_union:{line}", w, long_set,
                        union_calls([r2_calls[lib] for lib in r_libs], w)))
            for lib in s_libs:
                if lib in r2_calls:
                    pairs.append(pair_row(line, "short_vs_r2", f"short:{lib}", f"r2:{lib}", w,
                                          short_calls[lib], r2_calls[lib]))
            for x, y in combinations(s_libs, 2):
                pairs.append(pair_row(line, "short_vs_short", f"short:{x}", f"short:{y}", w,
                                      short_calls[x], short_calls[y]))

    control = []
    for line in conc.get("control_lines", []):
        libs = libs_by_line.get(line, [])
        if line in long_calls:
            control.append({"line": line, "set": "long", "caller": long_caller,
                            "sample": line, "nonref_calls": len(long_calls[line])})
        for lib in libs:
            if lib in short_calls:
                control.append({"line": line, "set": "short", "caller": short_caller,
                                "sample": lib, "nonref_calls": len(short_calls[lib])})
        for lib in libs:
            if lib in r2_calls:
                control.append({"line": line, "set": "r2", "caller": R2_CALLER,
                                "sample": lib, "nonref_calls": len(r2_calls[lib])})
    return pairs, control


def _write_atomic(path: Path, fields: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--configured", action="store_true",
                    help=f"exit 0 if the config has [concordance], {EXIT_UNCONFIGURED} if not")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    if args.configured:
        return 0 if "concordance" in cfg else EXIT_UNCONFIGURED
    if "concordance" not in cfg:
        print(f"ERROR: {args.config} has no [concordance] section", file=sys.stderr)
        return 1
    report_root = Path(cfg.get("run", {}).get("report_root", "reports"))
    conc = cfg["concordance"]
    print(f"concordance: long={conc['long_dataset']} short={conc['short_dataset']} "
          f"windows={conc['windows']} report_root={report_root}", file=sys.stderr)
    pairs, control = compute(cfg, report_root)
    out = report_root / "concordance"
    _write_atomic(out / "pairs.tsv", PAIRS_FIELDS, pairs)
    _write_atomic(out / "control.tsv", CONTROL_FIELDS, control)
    print(f"concordance: {len(pairs)} pair rows, {len(control)} control rows -> {out}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
