#!/usr/bin/env python3
"""Per-variant-class recall on ricetelib_lr from saved bundles (read-only).

Approved by the user via the orchestrator, 2026-12-22. Reads only the bundles' existing
score tables (scoring unchanged): scores/correctness.tsv (10 bp tsd-interval, headline),
scores/locus/correctness.tsv (100 bp locus window) and scores/precision.tsv. Writes TSV
tables and a summary under --outdir. Nothing in results/ is modified.

Classes come from the truth encoding: homozygous, heterozygous (germline, cellular fraction
1.0) and somatic_insertion at cellular fraction 0.4 / 0.2 / 0.1 (expected VAF 0.2 / 0.1 /
0.05). Precision is defined per sample only (a false-positive call has no truth class), so
it is reported by platform and coverage, not by biological class.

Usage: python3 scripts/per_class_recall.py [--results-root results] [--outdir reports/per_class_recall]
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DATASET = "ricetelib_lr"
# (label, caller dir, version); order = display order
TOOLS = [
    ("RelocaTE3 L8", "relocate3-longread-l8", "1fa4314"),
    ("RelocaTE3 pre-L8", "relocate3-longread", "2dcbaac"),
    ("TLDR", "tldr", "46d9718"),
    ("TELR", "telr", "1.1"),
]
CLASSES = ["homozygous", "heterozygous", "somatic_cf0.4", "somatic_cf0.2", "somatic_cf0.1"]


def class_of(r: dict) -> str:
    c = r["biological_class"]
    if c in ("homozygous", "heterozygous"):
        return c
    if c == "somatic_insertion":
        return f"somatic_cf{float(r['cellular_fraction']):g}"
    raise ValueError(f"unknown biological_class {c!r}")


def group_of(r: dict) -> str:
    return "somatic" if class_of(r).startswith("somatic") else "germline"


def pooled_by(rows, key) -> dict:
    """{key: truth, tp, pooled recall, median of per-sample recalls}."""
    tot = defaultdict(lambda: [0, 0])
    per = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for r in rows:
        k = key(r)
        t, d = int(r["truth_events"]), int(r["detected_events"])
        tot[k][0] += t
        tot[k][1] += d
        per[k][r["sample"]][0] += t
        per[k][r["sample"]][1] += d
    out = {}
    for k, (t, d) in tot.items():
        rec = [dd / tt for tt, dd in per[k].values() if tt]
        out[k] = {"truth": t, "tp": d, "recall": d / t if t else float("nan"),
                  "median_sample_recall": statistics.median(rec) if rec else float("nan")}
    return out


def gap_decomposition(ref: dict, other: dict) -> dict:
    """Split the pooled recall gap (ref - other) into each group's share of missed TPs."""
    truth = sum(v["truth"] for v in ref.values())
    diff = {k: ref[k]["tp"] - other[k]["tp"] for k in ref}
    total = sum(diff.values())
    return {"total_gap": total / truth,
            "share": {k: (d / total if total else float("nan")) for k, d in diff.items()}}


def rank_changes(pooled: dict, cells: dict) -> dict:
    """Cells where some pair of tools strictly swaps order relative to the pooled ranking.

    Ties in a cell are not swaps. Returns {cell: tools ordered by the cell's recall}.
    """
    out = {}
    for cell, rec in cells.items():
        tools = [t for t in rec if t in pooled]
        swapped = any(pooled[a] > pooled[b] and rec[a] < rec[b]
                      for a in tools for b in tools)
        if swapped:
            out[cell] = sorted(tools, key=lambda t: (-rec[t], -pooled[t]))
    return out


def _per_sample(rows) -> dict:
    out = defaultdict(lambda: [0, 0])
    for r in rows:
        out[r["sample"]][0] += int(r["truth_events"])
        out[r["sample"]][1] += int(r["detected_events"])
    return out


def _quantiles(vals: list[float], lo=0.025, hi=0.975) -> tuple[float, float]:
    v = sorted(vals)
    pick = lambda q: v[min(len(v) - 1, max(0, round(q * (len(v) - 1))))]
    return round(pick(lo), 12), round(pick(hi), 12)


def bootstrap_recall(rows, n: int = 2000, seed: int = 20261222) -> tuple[float, float]:
    """95% interval of pooled recall, resampling whole samples (events within a sample
    share reads and coverage, so they are not independent)."""
    import random
    ps = _per_sample(rows)
    ids = sorted(ps)
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        pick = [ids[rng.randrange(len(ids))] for _ in ids]
        t = sum(ps[i][0] for i in pick)
        vals.append(sum(ps[i][1] for i in pick) / t)
    return _quantiles(vals)


def bootstrap_diff(rows_a, rows_b, n: int = 2000, seed: int = 20261222) -> tuple[float, float]:
    """95% interval of pooled recall(a) - recall(b), resampling the SAME samples for both."""
    import random
    pa, pb = _per_sample(rows_a), _per_sample(rows_b)
    ids = sorted(set(pa) & set(pb))
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        pick = [ids[rng.randrange(len(ids))] for _ in ids]
        ra = sum(pa[i][1] for i in pick) / sum(pa[i][0] for i in pick)
        rb = sum(pb[i][1] for i in pick) / sum(pb[i][0] for i in pick)
        vals.append(ra - rb)
    return _quantiles(vals)


def read_tsv(p: Path) -> list[dict]:
    with open(p, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def load(results: Path):
    """{view label: {"w10": rows, "w100": rows, "prec": rows}}, plus TELR completed-only."""
    data = {}
    for label, caller, ver in TOOLS:
        b = results / "bundles" / DATASET / caller / ver
        m = json.loads((b / "manifest.json").read_text())
        d = {"w10": read_tsv(b / "scores/correctness.tsv"),
             "w100": read_tsv(b / "scores/locus/correctness.tsv"),
             "prec": read_tsv(b / "scores/precision.tsv"),
             "samples": list(m["samples"]), "tier": m.get("tier", "")}
        data[label] = d
        failed = set(m.get("failed_samples", {}))
        if failed:
            keep = [s for s in m["samples"] if s not in failed]
            comp = {k: [r for r in d[k] if r["sample"] in keep] for k in ("w10", "w100", "prec")}
            # consistency check against the bundle's own completed-only view
            ref = read_tsv(b / "scores/completed/correctness.tsv")
            assert sum(int(r["detected_events"]) for r in ref) == \
                sum(int(r["detected_events"]) for r in comp["w10"]), "completed view mismatch"
            comp.update(samples=keep, tier=d["tier"], failed=sorted(failed))
            data[f"{label} (completed {len(keep)})"] = comp
            d["incomplete"] = sorted(failed)
    return data


def restrict(d: dict, samples: list[str]) -> dict:
    s = set(samples)
    return {k: [r for r in d[k] if r["sample"] in s] for k in ("w10", "w100", "prec")}


def precision(rows) -> tuple[int, int, float]:
    tc = sum(int(r["total_calls"]) for r in rows)
    mc = sum(int(r["matched_calls"]) for r in rows)
    return tc, mc, (mc / tc if tc else float("nan"))


def f(x: float) -> str:
    return "NA" if x != x else f"{x:.3f}"


def write(path: Path, header: list[str], rows: list[list]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    tmp.replace(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results-root", type=Path, default=Path("results"))
    ap.add_argument("--outdir", type=Path, default=Path("reports/per_class_recall"))
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] per-class recall: "
          f"results={a.results_root} outdir={a.outdir}")
    data = load(a.results_root)
    views = list(data)

    # 1) tool x class (+ germline/somatic groups + all), both windows
    rows, recall_cls = [], defaultdict(dict)
    for v in views:
        d = data[v]
        for keyname, key in (("class", class_of), ("group", group_of), ("all", lambda r: "all")):
            p10, p100 = pooled_by(d["w10"], key), pooled_by(d["w100"], key)
            for k in p10:
                rows.append([v, len(d["samples"]), keyname, k, p10[k]["truth"], p10[k]["tp"],
                             f(p10[k]["recall"]), f(p10[k]["median_sample_recall"]),
                             p100[k]["tp"], f(p100[k]["recall"])])
                recall_cls[v][k] = p10[k]["recall"]
    write(a.outdir / "recall_by_class.tsv",
          ["tool", "n_samples", "level", "class", "truth", "tp_10bp", "recall_10bp",
           "median_sample_recall_10bp", "tp_100bp", "recall_100bp"], rows)

    # 2) tool x platform x coverage (recall by group + precision; precision is per sample)
    rows, cell_rec = [], defaultdict(dict)
    for v in views:
        d = data[v]
        strata = sorted({(r["platform"], int(r["coverage"])) for r in d["w10"]})
        for plat, cov in strata:
            sub = [r for r in d["w10"] if r["platform"] == plat and int(r["coverage"]) == cov]
            sub100 = [r for r in d["w100"] if r["platform"] == plat and int(r["coverage"]) == cov]
            g10, g100 = pooled_by(sub, group_of), pooled_by(sub100, lambda r: "all")
            a10 = pooled_by(sub, lambda r: "all")["all"]
            c10 = pooled_by(sub, class_of)
            tc, mc, prec = precision([r for r in d["prec"] if r["platform"] == plat
                                      and int(r["coverage"]) == cov])
            rows.append([v, plat, cov, a10["truth"], a10["tp"], f(a10["recall"]),
                         f(g100["all"]["recall"]), f(g10["germline"]["recall"]),
                         f(g10["somatic"]["recall"]),
                         *[f(c10[c]["recall"]) for c in CLASSES], tc, f(prec)])
            for c in CLASSES:
                cell_rec[f"{plat} {cov}x {c}"][v] = c10[c]["recall"]
    write(a.outdir / "recall_by_platform_coverage.tsv",
          ["tool", "platform", "coverage", "truth", "tp_10bp", "recall_10bp", "recall_100bp",
           "recall_germline_10bp", "recall_somatic_10bp",
           *[f"recall_{c}_10bp" for c in CLASSES], "calls", "precision_10bp"], rows)

    # 3) recall gap decomposition: L8 vs each other tool (same samples)
    ref_label = TOOLS[0][0]
    rows = []
    for v in views:
        if v == ref_label:
            continue
        ref = restrict(data[ref_label], data[v]["samples"])
        for keyname, key in (("group", group_of), ("class", class_of)):
            r_, o_ = pooled_by(ref["w10"], key), pooled_by(data[v]["w10"], key)
            g = gap_decomposition(r_, o_)
            for k in sorted(g["share"]):
                rows.append([v, len(data[v]["samples"]), keyname, k, f(g["total_gap"]),
                             r_[k]["tp"] - o_[k]["tp"], f(g["share"][k])])
    write(a.outdir / "recall_gap_vs_l8.tsv",
          ["other_tool", "n_samples", "level", "class", "pooled_recall_gap_10bp",
           "missed_tp_vs_l8", "share_of_gap"], rows)

    # 4) ranking changes: full-sample tools (all 18), and the TELR-completed sample set
    full = [v for v in views if "completed" not in v]
    sets = {"18 samples (TELR crashes = 0 calls)": full}
    comp = [v for v in views if "completed" in v]
    rows = []
    for name, vs in sets.items():
        pooled = {v: recall_cls[v]["all"] for v in vs}
        cells = {c: {v: recall_cls[v][c] for v in vs} for c in CLASSES + ["germline", "somatic"]}
        cells.update({k: {v: x for v, x in r.items() if v in vs} for k, r in cell_rec.items()})
        base = " > ".join(sorted(pooled, key=lambda t: -pooled[t]))
        for cell, order in rank_changes(pooled, cells).items():
            rows.append([name, base, cell, " > ".join(order),
                         "; ".join(f"{t}={f(cells[cell][t])}" for t in order)])
    if comp:  # same 15 samples for every tool
        keep = data[comp[0]]["samples"]
        same = {v: restrict(data[v], keep) for v in full if v != "TELR"}
        same[comp[0]] = data[comp[0]]
        pooled = {v: pooled_by(d["w10"], lambda r: "all")["all"]["recall"] for v, d in same.items()}
        cls = {v: pooled_by(d["w10"], class_of) for v, d in same.items()}
        grp = {v: pooled_by(d["w10"], group_of) for v, d in same.items()}
        cells = {c: {v: cls[v][c]["recall"] for v in same} for c in CLASSES}
        cells.update({g: {v: grp[v][g]["recall"] for v in same} for g in ("germline", "somatic")})
        base = " > ".join(sorted(pooled, key=lambda t: -pooled[t]))
        name = f"same {len(keep)} TELR-completed samples"
        for cell, order in rank_changes(pooled, cells).items():
            rows.append([name, base, cell, " > ".join(order),
                         "; ".join(f"{t}={f(cells[cell][t])}" for t in order)])
        write(a.outdir / "recall_by_class_same15.tsv",
              ["tool", "class", "truth", "tp_10bp", "recall_10bp"],
              [[v, c, cls[v][c]["truth"], cls[v][c]["tp"], f(cls[v][c]["recall"])]
               for v in same for c in CLASSES])
    write(a.outdir / "ranking_changes.tsv",
          ["sample_set", "pooled_ranking", "cell", "cell_ranking", "recalls_10bp"], rows)

    # 5) per-sample recall by class (plot points) and sample-bootstrap intervals
    rows = []
    for v in views:
        ps = defaultdict(lambda: [0, 0, "", ""])
        for r in data[v]["w10"]:
            k = (r["sample"], class_of(r))
            ps[k][0] += int(r["truth_events"])
            ps[k][1] += int(r["detected_events"])
            ps[k][2], ps[k][3] = r["platform"], r["coverage"]
        for (s, c), (t, d, plat, cov) in sorted(ps.items()):
            rows.append([v, s, plat, cov, c, t, d, f(d / t)])
    write(a.outdir / "per_sample_recall.tsv",
          ["tool", "sample", "platform", "coverage", "class", "truth", "tp_10bp", "recall_10bp"],
          rows)
    rows = []
    for v in views:
        for name, key in (("class", class_of), ("group", group_of), ("all", lambda r: "all")):
            groups = defaultdict(list)
            for r in data[v]["w10"]:
                groups[key(r)].append(r)
            for k, rs in groups.items():
                lo, hi = bootstrap_recall(rs)
                rows.append([v, name, k, f(pooled_by(rs, lambda r: 0)[0]["recall"]), f(lo), f(hi)])
    write(a.outdir / "recall_bootstrap_ci.tsv",
          ["tool", "level", "class", "recall_10bp", "ci95_lo", "ci95_hi"], rows)
    l8, pre = data[TOOLS[0][0]], data[TOOLS[1][0]]
    rows = []
    for name, key in (("all", lambda r: "all"), ("group", group_of), ("class", class_of)):
        ga, gb = defaultdict(list), defaultdict(list)
        for r in l8["w10"]:
            ga[key(r)].append(r)
        for r in pre["w10"]:
            gb[key(r)].append(r)
        for k in ga:
            ra = pooled_by(ga[k], lambda r: 0)[0]
            rb = pooled_by(gb[k], lambda r: 0)[0]
            lo, hi = bootstrap_diff(ga[k], gb[k])
            rows.append([name, k, ra["tp"] - rb["tp"], f(ra["recall"] - rb["recall"]), f(lo), f(hi)])
    write(a.outdir / "l8_minus_prel8_recall.tsv",
          ["level", "class", "tp_diff", "recall_diff_10bp", "ci95_lo", "ci95_hi"], rows)

    prov = [["dataset", DATASET], ["scoring", "bundle scores unchanged (10 bp tsd-interval; 100 bp locus)"]]
    prov += [[f"bundle {v}", f"{len(data[v]['samples'])} samples, tier {data[v]['tier']}"] for v in views]
    write(a.outdir / "provenance.tsv", ["key", "value"], prov)
    print(f"wrote {len(list(a.outdir.glob('*.tsv')))} tables to {a.outdir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
