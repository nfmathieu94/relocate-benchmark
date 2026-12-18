#!/usr/bin/env python3
"""Real-line concordance: long-read RelocaTE3 vs short-read RelocaTE3 vs RelocaTE2.

Real lines have no truth, so call sets are compared with each other. Reads the
config's ``[concordance]`` section:

    long_dataset    dataset key of the long-read run (sample id = line)
    short_dataset   dataset key of the short-read run (sample id = library;
                    line = text before the first ``_``)
    long_caller     caller key whose calls represent the long dataset
    short_caller    caller key whose calls represent the short dataset
                    (each must be listed in its dataset's ``callers``)
    relocate2_calls RelocaTE2 characTErized TXT template with ``{library}``
    windows         match windows in bp, e.g. [10, 100]
    control_lines   lines expected to carry ~0 non-reference calls (e.g. NB)

Inputs are each sample's published
``<report_root>/datasets/<ds>/per_sample/<caller>/<sample>/calls.normalized.tsv``
(written by the array task; the combined calls.tsv is not read, since it can
be missing or stale until aggregation) and the RelocaTE2 files, read in place.
Sample lists come from each dataset's panel manifest. A sample is present iff
its published file exists (a header-only file is a zero-call run); otherwise
it is skipped with a warning, as is a missing RelocaTE2 file. If no sample of either dataset is
present, nothing is written (existing outputs are kept) and the exit is 0.

Position convention: every caller's position is the first coordinate of the
characTErized ``chrom:start..end`` field (lib/calls.parse_characterized_txt),
i.e. the start of the TSD span, for RelocaTE2, short-read and long-read
RelocaTE3 alike. Edge cases: with an empty/unknown TSD start == end (the
junction itself); a one-sided site supported only by right-junction reads can
place the start up to one TSD length away from the two-sided coordinate, so
such sites may shift by <= TSD length (well inside the 10 bp window for mPing's
3 bp TSD).

Matching (A vs B): same chrom, same family after score_calls._norm,
|pos_a - pos_b| <= window; 1:1 greedy nearest (all candidate pairs sorted by
distance, then pos_a, pos_b, input order). shared_same_status counts shared
pairs whose status_key agrees; status_key drops any ``/...`` suffix (e.g.
RelocaTE2/short-read ``homozygous/excision_no_footprint``, which long-read
RelocaTE3 never emits) before _norm.

Union of several call sets (per window), built iteratively: the first set's
calls seed the union; each next set is matched against the running union with
the same 1:1 rule (match_sets), matched calls join that union entry and
unmatched calls are appended. Calls of one set therefore never merge with each
other. Representative position = the entry's first-seen call (what later sets
are matched against); status = most common status_key over its members, ties
alphabetical. Union rows list their input sets in the ``members`` column.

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
                "shared_same_status", "a_only", "b_only", "jaccard", "members"]
CONTROL_FIELDS = ["line", "set", "caller", "sample", "nonref_calls"]


def _warn(msg: str) -> None:
    print(f"WARNING: {msg}", file=sys.stderr)


def family_key(te: str) -> str:
    return _norm(te)


def status_key(status: str) -> str:
    return _norm(status.split("/", 1)[0])


def line_of_library(library: str) -> str:
    return library.split("_", 1)[0]


def parse_call(row: dict) -> dict:
    """One call (chrom, int position, te_family, status) from a normalized calls row.
    Also used by bench/concordance.py for calls stored in result bundles."""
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
    same = sum(status_key(a[i]["status"]) == status_key(b[j]["status"]) for i, j in pairs)
    return len(pairs), same, pairs


def union_calls(sets: list[list[dict]], window: int) -> list[dict]:
    """Merge call sets by iterative 1:1 matching against the running union."""
    entries: list[dict] = []   # {"rep": first-seen call, "statuses": [...]}
    for calls in sets:
        reps = [e["rep"] for e in entries]
        _, _, pairs = match_sets(calls, reps, window)
        matched = set()
        for i, j in pairs:
            entries[j]["statuses"].append(calls[i]["status"])
            matched.add(i)
        for i, c in enumerate(calls):
            if i not in matched:
                entries.append({"rep": c, "statuses": [c["status"]]})
    out = []
    for e in entries:
        counts = Counter(status_key(s) for s in e["statuses"])
        status = min(counts, key=lambda s: (-counts[s], s))
        rep = e["rep"]
        out.append({"chrom": rep["chrom"], "position": int(rep["position"]),
                    "te_family": rep["te_family"], "status": status})
    out.sort(key=lambda c: (c["chrom"], family_key(c["te_family"]), c["position"]))
    return out


def pair_row(line, comparison, set_a, set_b, window, a, b, members=()) -> dict:
    shared, same, _ = match_sets(a, b, window)
    denom = len(a) + len(b) - shared
    return {"line": line, "comparison": comparison, "set_a": set_a, "set_b": set_b,
            "window": window, "n_a": len(a), "n_b": len(b), "shared": shared,
            "shared_same_status": same, "a_only": len(a) - shared, "b_only": len(b) - shared,
            "jaccard": f"{shared / denom:.6f}" if denom else "",
            "members": ";".join(members)}


def load_r2(path, library: str) -> list[dict]:
    return [parse_call(r) for r in parse_characterized_txt(path, caller=R2_CALLER, sample=library)]


def _load_dataset(cfg: dict, report_root: Path, dataset: str, caller: str):
    """Return (ordered sample ids, {present sample: calls}) for ``caller``.

    Calls are read from each sample's published
    ``per_sample/<caller>/<sample>/calls.normalized.tsv`` (written by the array
    task); a sample is present iff that file exists. The combined calls.tsv is
    not read: it may be missing or stale between array tasks and aggregation.
    """
    table = cfg["datasets"][dataset]
    manifest = read_panel_manifest(Path(table["panel_root"]),
                                   read_type=table.get("read_type", "short"))
    samples = [row["sample"] for row in manifest]
    root = report_root / "datasets" / dataset / "per_sample" / caller
    present = {}
    for s in samples:
        path = root / s / "calls.normalized.tsv"
        if not path.is_file():
            _warn(f"{dataset}: no published calls for sample {s} at {path}; "
                  "skipping its comparisons")
            continue
        with open(path, newline="") as fh:
            present[s] = [parse_call(row) for row in csv.DictReader(fh, delimiter="\t")
                          if row.get("caller", caller) == caller]
    return samples, present


def _load_r2_sets(template: str, libraries: list[str]) -> dict[str, list[dict]]:
    out = {}
    for lib in libraries:
        path = Path(template.format(library=lib))
        if path.is_file():
            out[lib] = load_r2(path, lib)
        else:
            _warn(f"RelocaTE2 calls missing for {lib}: {path}; skipping")
    return out


def check_callers(cfg: dict) -> None:
    conc = cfg["concordance"]
    for side in ("long", "short"):
        dataset, caller = conc[f"{side}_dataset"], conc[f"{side}_caller"]
        callers = cfg["datasets"][dataset].get("callers", [])
        if caller not in callers:
            raise ValueError(f"[concordance] {side}_caller {caller!r} is not a caller of "
                             f"dataset {dataset!r} (callers: {callers})")


def compute(cfg: dict, report_root: Path):
    """Return (pairs, control), or None when no sample of either dataset is present."""
    conc = cfg["concordance"]
    check_callers(cfg)
    windows = [int(w) for w in conc["windows"]]
    long_caller, short_caller = conc["long_caller"], conc["short_caller"]
    long_samples, long_calls = _load_dataset(cfg, report_root, conc["long_dataset"],
                                             long_caller)
    libraries, short_calls = _load_dataset(cfg, report_root, conc["short_dataset"],
                                           short_caller)
    if not long_calls and not short_calls:
        _warn("no sample of either dataset has calls yet; concordance outputs left as they are")
        return None
    r2_calls = _load_r2_sets(conc["relocate2_calls"], libraries)
    return build_rows(long_samples, long_calls, libraries, short_calls, r2_calls, windows,
                      long_caller, short_caller, conc.get("control_lines", []))


def build_rows(long_samples: list[str], long_calls: dict[str, list[dict]],
               libraries: list[str], short_calls: dict[str, list[dict]],
               r2_calls: dict[str, list[dict]], windows: list[int], long_caller: str,
               short_caller: str, control_lines: list[str], r2_caller: str = R2_CALLER):
    """Return (pairs, control) from loaded call sets.

    long_samples are the long dataset's lines and libraries the short dataset's
    libraries, in order (union_calls and short_vs_short follow library order within a
    line); *_calls map the present samples to their calls (missing ones are skipped).
    Shared by compute() and bench concordance (stored calls from result bundles).
    """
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
                        union_calls([short_calls[lib] for lib in s_libs], w),
                        members=[f"short:{lib}" for lib in s_libs]))
                for lib in r_libs:
                    pairs.append(pair_row(line, "long_vs_r2", la, f"r2:{lib}", w,
                                          long_set, r2_calls[lib]))
                if r_libs:
                    pairs.append(pair_row(
                        line, "long_vs_r2_union", la, f"r2_union:{line}", w, long_set,
                        union_calls([r2_calls[lib] for lib in r_libs], w),
                        members=[f"r2:{lib}" for lib in r_libs]))
            for lib in s_libs:
                if lib in r2_calls:
                    pairs.append(pair_row(line, "short_vs_r2", f"short:{lib}", f"r2:{lib}", w,
                                          short_calls[lib], r2_calls[lib]))
            for x, y in combinations(s_libs, 2):
                pairs.append(pair_row(line, "short_vs_short", f"short:{x}", f"short:{y}", w,
                                      short_calls[x], short_calls[y]))

    control = []
    for line in control_lines:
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
                control.append({"line": line, "set": "r2", "caller": r2_caller,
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
    try:
        result = compute(cfg, report_root)
    except (KeyError, ValueError) as exc:
        print(f"ERROR: concordance: {exc}", file=sys.stderr)
        return 1
    if result is None:
        return 0
    pairs, control = result
    out = report_root / "concordance"
    _write_atomic(out / "pairs.tsv", PAIRS_FIELDS, pairs)
    _write_atomic(out / "control.tsv", CONTROL_FIELDS, control)
    print(f"concordance: {len(pairs)} pair rows, {len(control)} control rows -> {out}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
