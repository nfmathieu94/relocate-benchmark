"""Read-only TLDR fairness check on ricetelib_lr (saved bundle + run dirs only)."""
import csv, gzip, io, tempfile, collections, sys
from pathlib import Path
sys.path.insert(0, ".")
from bench.datasets import load_dataset, truth_bytes
from scoring import score_calls
ds = load_dataset("results", "ricetelib_lr")
B = Path("results/bundles/ricetelib_lr")
samples = sorted(ds["truth"])
def lenbin(n):
    n = int(n)
    return "<200" if n < 200 else "200-499" if n < 500 else "500-999" if n < 1000 else "1-5kb" if n < 5000 else ">=5kb"
agg = collections.defaultdict(lambda: collections.Counter())   # dim -> Counter(key,status)
cand = collections.Counter(); filt = collections.Counter()
for s in samples:
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); tp = t / "t.tsv"; tp.write_bytes(truth_bytes(ds, s))
        truth = {r["event_id"]: r for r in csv.DictReader(io.StringIO(tp.read_text()), delimiter="\t")}
        res = {}
        for caller in ("tldr/46d9718", "relocate3-longread-l8/1fa4314"):
            cp = t / "c.tsv"; cp.write_bytes(gzip.decompress((B / caller / "calls" / f"{s}.tsv.gz").read_bytes()))
            _, matches, _, _ = score_calls.score(tp, cp, s, "x", 10, "tsd-interval")
            res[caller] = {m["event_id"]: m["matched"] == "1" for m in matches}
    plat = s.split("_")[0]; cov = s.split("_")[1]
    table = list(csv.DictReader(open(f"runs/longread/ricetelib_lr/tldr/{s}/raw/{s}.table.txt"), delimiter="\t"))
    for eid, ev in truth.items():
        hit = res["tldr/46d9718"][eid]; l8 = res["relocate3-longread-l8/1fa4314"][eid]
        st = "detected" if hit else "missed"
        for dim, key in (("biological_class", ev["biological_class"]), ("inserted_length", lenbin(ev["inserted_length"])),
                         ("library_classification", ev["library_classification"]), ("coverage", cov), ("platform", plat),
                         ("expected_vaf", ev["expected_vaf"])):
            agg[dim][(key, st)] += 1
            agg[dim][(key, "L8_detected" if l8 else "L8_missed")] += 1
        if not hit:
            near = [r for r in table if r["Chrom"] == ev["chrom"] and abs(int(r["Start"]) - int(ev["position"])) <= 100]
            if not near:
                cand["never a TLDR candidate (no table row within 100 bp)"] += 1
            else:
                r = min(near, key=lambda r: abs(int(r["Start"]) - int(ev["position"])))
                if r["Filter"] == "PASS":
                    cand["PASS row nearby but not matched (family or >10 bp)"] += 1
                else:
                    kind = "consensus failed (LengthIns 0)" if r["LengthIns"] in ("0", "NA") else "filtered with an insertion"
                    cand[f"filtered candidate: {kind}"] += 1
                    for f in r["Filter"].split(","): filt[f] += 1
            if not l8: cand["(of missed) also missed by L8"] += 1
print("## Missed truth insertions: candidate status (18 samples, 9000 truth events)")
for k, v in cand.most_common(): print(f"{v}\t{k}")
print("\n## Filters on the nearest filtered row of missed insertions")
for k, v in filt.most_common(): print(f"{v}\t{k}")
for dim, c in agg.items():
    print(f"\n## Recall by {dim}: TLDR vs L8")
    keys = sorted({k for k, _ in c})
    for k in keys:
        d, m = c[(k, "detected")], c[(k, "missed")]; ld = c[(k, "L8_detected")]
        n = d + m
        print(f"{k}\tn={n}\tTLDR {d/n:.3f}\tL8 {ld/n:.3f}")
