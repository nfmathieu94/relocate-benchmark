# Short reads: RelocaTE3 vs RelocaTE2 (status, 2026-12-28)

Read-only summary of saved bundles (main 2dfc3d0); scores unchanged, no jobs. Approved by the
user via the orchestrator, 2026-12-28. Tables: `reports/shortread_status/*.tsv`, made by
`python3 scripts/shortread_status.py reports/shortread_status`.

## Summary

1. RelocaTE3 at checkpoint 213a0df with its default aligners (BLAT + bwa aln, "blat-bwaaln")
   **matches RelocaTE2 2.0.1** on all three simulated datasets: F1 0.771 vs 0.770 (mping),
   0.714 vs 0.711 (ricetelib), 0.358 vs 0.357 (ricetelib_divergence), and within 0.01 in
   every coverage tier, class and divergence level. It is RelocaTE2-equivalent, not better.
2. The four other aligner variants lose 38-55% of recall on ricetelib (F1 0.40-0.51) at
   similar or lower precision. The three without BLAT are 12-15x cheaper; blat-bwa costs
   the same as blat-bwaaln.
3. TEMP2 1.0.3 (ricetelib only) sits between: F1 0.575, close on germline insertions
   (0.76 / 0.70) but low on rare somatic ones (0.11 at 20% of cells, 0.03 at 10%).
4. Recall collapses with TE sequence divergence for every caller: F1 about 0.71 at 0%,
   0.63 at 2%, 0.38 at 5%, under 0.10 at 10% and above.
5. 213a0df is still the short-read code: r3-longread reports no short-read change intended
   since, byte-identical through v0.3.0rc1; current main touches only long-read wiring and
   an empty-query guard (no byte-identical short-read rerun after v0.3.0rc1).

## Headline (pooled; 10 bp tsd-interval headline, 100 bp locus window)

| Dataset (samples) | Caller | Calls | P10 | R10 | F1 10 | F1 100 | CPU-h / sample | Nodes |
|---|---|---|---|---|---|---|---|---|
| mping (9) | RelocaTE2 2.0.1 | 2,820 | 1.000 | 0.627 | 0.770 | 0.770 | 3.69 (7 of 9 timed) | epyc |
| | R3 blat-bwaaln | 2,826 | 1.000 | 0.628 | **0.771** | 0.771 | 2.44 | epyc |
| | R3 blat-bwa | 1,675 | 1.000 | 0.372 | 0.543 | 0.543 | 2.50 | epyc |
| | R3 bowtie2-bwa | 1,340 | 1.000 | 0.298 | 0.459 | 0.459 | 2.75 | epyc |
| | R3 bwa-bwa | 1,342 | 1.000 | 0.298 | 0.459 | 0.459 | 3.00 | epyc |
| | R3 minimap2-minimap2 | 1,160 | 1.000 | 0.258 | 0.410 | 0.410 | 2.69 | epyc |
| ricetelib (9) | RelocaTE2 2.0.1 | 2,512 | 0.993 | 0.554 | 0.711 | 0.712 | 43.39 (7 of 9 timed) | epyc |
| | R3 blat-bwaaln | 2,537 | 0.991 | 0.558 | **0.714** | 0.715 | 47.21 | epyc |
| | R3 blat-bwa | 1,626 | 0.951 | 0.344 | 0.505 | 0.505 | 46.59 | epyc |
| | R3 bowtie2-bwa | 1,392 | 0.976 | 0.302 | 0.461 | 0.461 | 3.11 | epyc |
| | R3 bwa-bwa | 1,232 | 0.976 | 0.267 | 0.420 | 0.420 | 3.97 | epyc |
| | R3 minimap2-minimap2 | 1,148 | 0.988 | 0.252 | 0.402 | 0.402 | 3.43 | epyc |
| | TEMP2 1.0.3 | 1,854 | 0.985 | 0.406 | 0.575 | 0.583 | 2.83 | highclock |
| ricetelib_divergence (54) | RelocaTE2 2.0.1 | 5,965 | 0.987 | 0.218 | 0.357 | 0.358 | 47.28 (52 of 54 timed) | epyc |
| | R3 blat-bwaaln | 6,023 | 0.983 | 0.219 | **0.358** | 0.359 | 46.11 | epyc |
| | R3 blat-bwa | 5,037 | 0.915 | 0.171 | 0.288 | 0.288 | 46.81 | epyc |
| | R3 bowtie2-bwa | 3,856 | 0.967 | 0.138 | 0.242 | 0.242 | 3.50 | epyc |
| | R3 bwa-bwa | 3,419 | 0.978 | 0.124 | 0.220 | 0.220 | 3.67 | epyc |
| | R3 minimap2-minimap2 | 3,136 | 0.983 | 0.114 | 0.205 | 0.205 | 3.38 | epyc |

No failed samples in any short-read bundle. All are full tier. CPU-hours: 8 CPUs per task;
highclock cores are faster than epyc, so TEMP2's CPU-hours are not directly comparable.
RelocaTE2's resource tables lack 2 samples per dataset (per-sample means shown). The BLAT
variants cost about 45 CPU-h per ricetelib sample because BLAT searches the 500-family
library; on mping (one family) they cost about 2.5.

## F1 (10 bp) by coverage

| Dataset | Caller | 5x | 15x | 30x |
|---|---|---|---|---|
| mping | RelocaTE2 | 0.578 | 0.795 | 0.897 |
| | R3 blat-bwaaln | 0.582 | 0.794 | 0.898 |
| ricetelib | RelocaTE2 | 0.534 | 0.737 | 0.829 |
| | R3 blat-bwaaln | 0.536 | 0.740 | 0.832 |
| | TEMP2 | 0.422 | 0.624 | 0.658 |
| ricetelib_divergence | RelocaTE2 | 0.219 | 0.371 | 0.463 |
| | R3 blat-bwaaln | 0.219 | 0.372 | 0.465 |

Other variants: `reports/shortread_status/coverage.tsv` (each 0.13-0.43 below blat-bwaaln).

## Recall (10 bp) by class (100 insertions per class per sample)

| Dataset | Caller | Homozygous | Heterozygous | Somatic 40% | Somatic 20% | Somatic 10% |
|---|---|---|---|---|---|---|
| mping | RelocaTE2 | 0.954 | 0.856 | 0.647 | 0.449 | 0.228 |
| | R3 blat-bwaaln | 0.954 | 0.859 | 0.649 | 0.450 | 0.228 |
| ricetelib | RelocaTE2 | 0.846 | 0.778 | 0.584 | 0.353 | 0.210 |
| | R3 blat-bwaaln | 0.857 | 0.781 | 0.590 | 0.356 | 0.209 |
| | TEMP2 | 0.760 | 0.697 | 0.432 | 0.106 | 0.034 |
| ricetelib_divergence | RelocaTE2 | 0.372 | 0.323 | 0.213 | 0.119 | 0.064 |
| | R3 blat-bwaaln | 0.374 | 0.325 | 0.214 | 0.120 | 0.063 |

## F1 (10 bp) by TE divergence (ricetelib_divergence, 9 samples per level)

| Caller | 0% | 2% | 5% | 10% | 15% | 20% |
|---|---|---|---|---|---|---|
| RelocaTE2 | 0.711 | 0.629 | 0.376 | 0.097 | 0.014 | 0.004 |
| R3 blat-bwaaln | 0.714 | 0.629 | 0.378 | 0.098 | 0.013 | 0.004 |
| R3 blat-bwa | 0.505 | 0.555 | 0.369 | 0.099 | 0.013 | 0.005 |
| R3 minimap2-minimap2 | 0.400 | 0.416 | 0.246 | 0.050 | 0.008 | 0.001 |

## Recommended default and why

`blat-bwaaln` (BLAT TE search + bwa aln placement), the pair r3-longread names as the
intended default and the same pair RelocaTE2 uses. It is the only variant that keeps
RelocaTE2's recall; every other variant loses 38-55% of recall on ricetelib at similar
precision. Its cost is BLAT on large libraries (about 47 CPU-h per ricetelib sample vs 3-4
for bwa/bowtie2/minimap2 variants).

## Is 213a0df current?

Yes for short reads (r3-longread, 2026-12-28): 213a0df -> v0.2.0rc1 no short-read source
change; -> rc2 `--tsd` UNK-only and chunked BLAT trimming, 140/140 real-rice files
byte-identical; -> v0.3.0rc1 Nextflow/cohort delegation, byte-identical; -> main 40cf940
only cli.py/samples.py long-read wiring and an empty-query guard in aligners.py. No
byte-identical short-read rerun after v0.3.0rc1. To benchmark "current" RelocaTE3 for the
paper, v0.3.0rc1 (29b3b08) is the last validated identity.

## Gaps a reviewer would raise

- **One external competitor**, TEMP2, and on ricetelib only (not mping or divergence). No
  other maintained short-read caller (for example McClintock's components, TEFLoN,
  ngs_te_mapper2, xTea/MELT on human) has been run.
- **No held-out or real truth.** All three truth sets come from one simulator and one rice
  reference; real_illumina has only legacy, truthless bundles at a different RelocaTE3
  commit (2dcbaac), so no RelocaTE3-213a0df concordance on real data.
- **RelocaTE3 does not beat RelocaTE2** on short reads; the claim available is parity at
  lower or equal cost, plus the long-read results.
- **Coarse genotype check**: recall by class is reported, but genotype (status) accuracy
  is not in this summary.
- **Uneven compute**: TEMP2 on faster highclock nodes; RelocaTE2 missing 2 timing rows per
  dataset.
- **Divergence**: all callers fail above 5% divergence; a reviewer may ask whether that is
  the library or the aligners, and what real rice TE divergence looks like.
- **Single species**, one TE library per dataset.
