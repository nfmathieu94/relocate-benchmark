"""Read-only short-read status: RelocaTE2 vs RelocaTE3 213a0df variants vs TEMP2.

Run from the relocate-benchmark root. Reads saved bundles only (scores unchanged):
results/bundles/<dataset>/<caller>/<version>/{manifest.json,resources.tsv,scores/,scores/locus/}.
Prints TSV tables to stdout sections and writes them under OUTDIR.
"""
import csv
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

B = Path("results/bundles")
DATASETS = ["mping", "ricetelib", "ricetelib_divergence"]
CALLERS = [("RelocaTE2", "relocate2", "2.0.1", "epyc"),
           ("R3 blat-bwa", "relocate3-blat-bwa", "213a0df", "epyc"),
           ("R3 blat-bwaaln", "relocate3-blat-bwaaln", "213a0df", "epyc"),
           ("R3 bowtie2-bwa", "relocate3-bowtie2-bwa", "213a0df", "epyc"),
           ("R3 bwa-bwa", "relocate3-bwa-bwa", "213a0df", "epyc"),
           ("R3 minimap2-minimap2", "relocate3-minimap2-minimap2", "213a0df", "epyc"),
           ("TEMP2", "temp2", "1.0.3", "highclock")]


def tsv(p):
    with open(p, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def cls(r):
    c = r["biological_class"]
    return c if c != "somatic_insertion" else f"somatic_cf{float(r['cellular_fraction']):g}"


def prf(pr, co):
    calls = sum(int(r["total_calls"]) for r in pr)
    m = sum(int(r["matched_calls"]) for r in pr)
    t = sum(int(r["truth_events"]) for r in co)
    d = sum(int(r["detected_events"]) for r in co)
    p = m / calls if calls else float("nan")
    rc = d / t if t else float("nan")
    f = 2 * p * rc / (p + rc) if p + rc else 0.0
    return calls, p, rc, f


def f3(x):
    return "NA" if x != x else f"{x:.3f}"


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    tables = defaultdict(list)
    for ds in DATASETS:
        for label, caller, ver, node in CALLERS:
            b = B / ds / caller / ver
            if not b.exists():
                continue
            m = json.loads((b / "manifest.json").read_text())
            pr, co = tsv(b / "scores/precision.tsv"), tsv(b / "scores/correctness.tsv")
            pr1, co1 = tsv(b / "scores/locus/precision.tsv"), tsv(b / "scores/locus/correctness.tsv")
            res = tsv(b / "resources.tsv")
            cpu = sum(float(r["user_seconds"]) + float(r["system_seconds"]) for r in res) / 3600
            calls, p, r, f = prf(pr, co)
            _, p1, r1, f1 = prf(pr1, co1)
            per = []
            for s in m["samples"]:
                _, ps, rs, fs = prf([x for x in pr if x["sample"] == s], [x for x in co if x["sample"] == s])
                per.append(fs)
            tables["headline"].append([ds, label, ver, m.get("tier", ""), len(m["samples"]),
                                       len(m.get("failed_samples", {})), calls, f3(p), f3(r), f3(f),
                                       f3(p1), f3(r1), f3(f1), f3(statistics.median(per)),
                                       f"{cpu:.1f}", len(res),
                                       f"{cpu / len(res):.2f}" if res else "NA", node])
            # by coverage
            for cov in sorted({int(x["coverage"]) for x in co}):
                _, pc, rcc, fc = prf([x for x in pr if int(x["coverage"]) == cov],
                                     [x for x in co if int(x["coverage"]) == cov])
                tables["coverage"].append([ds, label, cov, f3(pc), f3(rcc), f3(fc)])
            # by class (recall)
            byc = defaultdict(lambda: [0, 0])
            for x in co:
                byc[cls(x)][0] += int(x["truth_events"])
                byc[cls(x)][1] += int(x["detected_events"])
            for c in ["homozygous", "heterozygous", "somatic_cf0.4", "somatic_cf0.2", "somatic_cf0.1"]:
                t, d = byc[c]
                tables["class"].append([ds, label, c, t, d, f3(d / t if t else float("nan"))])
            # by divergence
            if "divergence_percent" in co[0]:
                for dv in sorted({float(x["divergence_percent"]) for x in co}):
                    cs = {x["sample"] for x in co if float(x["divergence_percent"]) == dv}
                    _, pd, rd, fd = prf([x for x in pr if x["sample"] in cs],
                                        [x for x in co if x["sample"] in cs])
                    tables["divergence"].append([ds, label, f"{dv:g}", len(cs), f3(pd), f3(rd), f3(fd)])
    heads = {"headline": ["dataset", "caller", "version", "tier", "samples", "failed", "calls",
                          "P10", "R10", "F1_10", "P100", "R100", "F1_100", "median_sample_F1_10",
                          "cpu_hours", "cpu_samples", "cpu_h_per_sample", "nodes"],
             "coverage": ["dataset", "caller", "coverage", "P10", "R10", "F1_10"],
             "class": ["dataset", "caller", "class", "truth", "found", "recall10"],
             "divergence": ["dataset", "caller", "divergence_pct", "samples", "P10", "R10", "F1_10"]}
    for k, rows in tables.items():
        with open(out / f"{k}.tsv", "w", newline="") as fh:
            w = csv.writer(fh, delimiter="\t", lineterminator="\n")
            w.writerow(heads[k])
            w.writerows(rows)
        print(f"wrote {k}.tsv ({len(rows)} rows)")


if __name__ == "__main__":
    main(sys.argv[1])
