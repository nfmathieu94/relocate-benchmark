# Per-class recall on ricetelib_lr (read-only)

Report: `index.html` (teaching report; figures in `figures/`). Tables (`*.tsv`) come from the
saved bundles' existing scores; scoring, truth and bundles are unchanged.

Regenerate from the project root:

```bash
python3.12 -m unittest tests.test_per_class_recall
python3.12 scripts/per_class_recall.py
OVERWRITE=1 pixi run --manifest-path env/benchmark/pixi.toml Rscript scripts/per_class_recall_plots.R
```

| Table | Contents |
|---|---|
| `recall_by_class.tsv` | tool x class / group / all: truth, TP, pooled recall (10 bp, 100 bp), median sample recall |
| `recall_by_platform_coverage.tsv` | tool x platform x coverage: recall by class, calls, precision |
| `recall_gap_vs_l8.tsv` | missing true positives vs RelocaTE3 L8 by class, share of the gap |
| `ranking_changes.tsv` | cells where two tools strictly swap order (empty: none) |
| `recall_by_class_same15.tsv` | all tools on the 15 samples TELR completed |
| `recall_bootstrap_ci.tsv` | 95% sample-bootstrap intervals (2,000 resamples, seed 20261222) |
| `l8_minus_prel8_recall.tsv` | L8 minus pre-L8 recall, paired sample bootstrap |
| `per_sample_recall.tsv` | per sample x class recall (plot points) |
| `provenance.tsv` | bundles used |
