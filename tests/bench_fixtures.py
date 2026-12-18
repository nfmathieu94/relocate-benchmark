# tests/bench_fixtures.py
"""A tiny on-disk benchmark source tree (config, truth, run, resources)."""
from pathlib import Path

TRUTH_FIELDS = ["event_id", "chrom", "position", "te_family", "te_class", "te_order",
                "te_superfamily", "te_group", "biological_class", "cellular_fraction",
                "expected_vaf", "strand", "tsd", "tsd_length"]
TRUTH_ROWS = [
    ["E1", "Chr1", "1000", "mPing", "Class_II", "TIR", "PIF_Harbinger", "PIF_Harbinger",
     "homozygous", "1.0", "1.0", "+", "TTA", "3"],
    ["E2", "Chr1", "5000", "mPing", "Class_II", "TIR", "PIF_Harbinger", "PIF_Harbinger",
     "heterozygous", "1.0", "0.5", "+", "TAA", "3"],
]
CALL_FIELDS = ["chrom", "position", "te_family", "tsd", "strand", "status", "caller", "sample"]
SAMPLES = (("cov5x_rep1", "5", "1"), ("cov5x_rep2", "5", "2"))
CONFIG_TOML = """
[datasets.toy]
label = "Toy"
te_name = "mPing"
panel_root = "/nonexistent/panel"

[run]
work_root = "runs"
report_root = "reports"
truth_root = "truth"

[scoring]
match_window = 10
coordinate_policy = "tsd-interval"

[callers.toycaller]
adapter = "callers/toycaller"
"""


def write_tsv(path, header, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\t".join(header) + "\n" + "".join("\t".join(r) + "\n" for r in rows))


NO_NATIVE_KEEP = "# toy caller: no native outputs kept\n"


def make_source(root, *, caller="toycaller", calls=True, resources=True,
                keep=NO_NATIVE_KEEP):
    """Create the source tree under root; return the config path.

    keep: text of root/callers/<caller>/keep.txt (the keep list, read from the benchmark
    repo root; tests pass root as repo_root), or None for no keep list.
    """
    root = Path(root)
    if keep is not None:
        (root / "callers" / caller).mkdir(parents=True, exist_ok=True)
        (root / "callers" / caller / "keep.txt").write_text(keep)
    cfg = root / "benchmark.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(CONFIG_TOML)
    write_tsv(root / "truth/toy/samples.tsv", ["sample", "coverage", "replicate", "r1", "r2"],
              [[s, c, r, f"reads/{s}/R1.fq.gz", f"reads/{s}/R2.fq.gz"] for s, c, r in SAMPLES])
    for s, c, r in SAMPLES:
        write_tsv(root / f"truth/toy/per_sample/{s}.tsv", TRUTH_FIELDS, TRUTH_ROWS)
        if calls:
            write_tsv(root / f"runs/toy/{caller}/{s}/calls.normalized.tsv", CALL_FIELDS, [
                ["Chr1", "1000", "mPing", "TTA", "+", "homozygous", caller, s],
                ["Chr1", "9000", "mPing", "TTA", "+", "homozygous", caller, s]])
        if resources:
            write_tsv(root / f"reports/datasets/toy/resources/{caller}/{s}.tsv",
                      ["caller", "sample", "coverage", "replicate", "wall_seconds", "max_rss_kb"],
                      [[caller, s, c, r, "12.5", "1000"]])
    return cfg
