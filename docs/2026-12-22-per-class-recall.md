# Per-class recall, ricetelib_lr (2026-12-22)

## Purpose
Read-only split of recall by truth class (homozygous, heterozygous, somatic at 40/20/10% of
cells), platform and coverage, for RelocaTE3 L8 (1fa4314), pre-L8 (2dcbaac, legacy), TLDR
(46d9718) and TELR (1.1, incomplete: 3 crashes scored as zero; completed-only view too).
Approved by the user via the orchestrator, 2026-12-22. Scoring unchanged; no bundle changes.

## Results (10 bp; pooled over 18 samples)
| Tool | Germline | Somatic | All |
|---|---|---|---|
| RelocaTE3 L8 | 0.951 | 0.483 | 0.670 |
| RelocaTE3 pre-L8 | 0.951 | 0.484 | 0.671 |
| TLDR | 0.576 | 0.191 | 0.345 |
| TELR (18 / 15 completed) | 0.157 / 0.188 | 0.002 / 0.002 | 0.064 / 0.077 |

- Somatic share of the recall gap to L8: TLDR 53.8%, TELR 47.6% (51.2% completed-only).
- No class, platform or coverage cell reverses the ranking (strict swaps; ties ignored).
- L8 vs pre-L8 recall: -9 TPs, -0.001 (paired 95% CI -0.002 to 0.000); precision 97-99% vs 73-85%.
- 100 bp window changes recall by at most 0.009.

## Commands
See `reports/per_class_recall/README.md`.

## Decisions / logic
- Precision is per sample only (false calls have no truth class).
- Intervals resample samples, not insertions; samples are a designed grid, so intervals mostly
  reflect the coverage mix. Paired bootstrap for L8 vs pre-L8.
- Rank change = a strict pairwise reversal vs the pooled ranking; ties are not changes.

## Next steps
Branch `docs/per-class-recall` is local; push or merge awaits the user via the orchestrator.
