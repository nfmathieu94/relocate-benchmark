# Reference-TE annotation inputs per caller, and the L8 annotation ablation

Entry: 2026-12-22 (PST). Approved by the user via the orchestrator (2026-12-22, annotation
parity option A): document each tool's annotation input, and run ONE ablation. No inputs of
any existing run were changed.

## Purpose

Callers in the comparison receive the same reads, reference and TE library, but not the same
reference-TE annotation, because each tool takes a different kind of annotation (or none).
This note records what each one gets, and measures on one sample how much the annotation
changes RelocaTE3 long-read L8.

## What each caller gets

| Caller | Reference-TE annotation input | Family names | How the tool uses it |
|---|---|---|---|
| RelocaTE2 (short) | full MSU7 RepeatMasker `.out` (`cache/reference_annotations/MSU_r7.full.repeatmasker.out`) | rice RM library (`SINE03_OS`, `Explorer`, ...) | reference-copy boundaries |
| RelocaTE3 short-read | same full `.out` | same | boundaries of any copy, family-blind (`reference_te._load_repeatmasker`) |
| RelocaTE3 long-read (pre-L8, L8) | same full `.out` | same | `ref_te_boundary` flags a site only near a copy of the **same family** (`longread/refte.py`); also `lr-absence` |
| TEMP2 | library-derived copies: RepeatMasker 4.1.8 of the tool-safe riceTElib library on MSU_r7 (job 33342481), as bed6 (`cache/competitor_annotations/MSU_r7.fa.ac28471510ba7bcb/MSU_r7.fa.te.bed6`) | riceTElib safe names (`Os0004_Gaijin`) | `-t`, reference copies |
| TELR | none for the reference; runs its own RepeatMasker (library) on its insertion contigs | riceTElib safe names | family of each insertion |
| TLDR | none | - | - |

Provenance of the full `.out`: `submit_benchmark.sh` rebuilds it from the fixed GFF
`.../ref_genome/MSU_r7.fa.RepeatMasker.out.gff` (dated 2023-01-23) at each submission with
`pipeline/gff_to_repeatmasker_out.py`. Its mtime (2026-12-21) is the latest submission;
regenerated now it is byte-identical (sha256 `1fbd875403b6c4d0…`, 256,637 records).

## Finding: L8's reference-copy filter never fired in the benchmark run

The full `.out` and the riceTElib library name families differently: 0 of the full `.out`'s
566 families are riceTElib families; the library-derived bed6 has all 500. RelocaTE3 L8
matches site and copy by family, so in the benchmark L8 run the filter was inactive. Its own
log says so (ont-hq_cov15x_rep1, `logs/benchmark.33257513_21.log`):

```
ref_te_annotation: 0 of 444 site families have a same-family annotated copy
WARNING no site family matches an annotation family; did you pass --family-map?
ref_te_boundary: 0 of 1360 sites flagged (253630 annotated copies, window 50 bp)
```

RelocaTE3 short-read does not match families, so the full `.out` is effective there.

## Ablation (one sample)

- Job: `scripts/run_l8_annotation_ablation.slurm` (branch `exp/l8-annotation-ablation`,
  731cd1f), Slurm 33466587, epyc, 8 CPU, 16 GB, 4 h.
- Same as the benchmark L8 run of ricetelib_lr ont-hq_cov15x_rep1 (RelocaTE3 1fa4314, abpoa,
  te_name riceTElib, same reads, reference, library) except `--repeatmasker` = the TEMP2
  bed6, linked as `library_te_copies.bed` (the long-read reader picks the format from the
  extension; `.bed6` is refused). No family map is needed: the bed6 names equal the first
  word of the library headers for all 500 families.
- Run dir: `runs/longread/ricetelib_lr/relocate3-longread-l8-libannot/`. Scores (both the
  ablation and the existing L8 calls, same scorer, windows 10 and 100 bp):
  `reports/ablations/l8-libannot/`. No bundle (not approved).

## Commands

```bash
B=$PWD/../relocate-benchmark
U=$(env | grep -oE "^(SLURM|SBATCH)_[A-Z_]+" | sed 's/^/-u /')
env $U sbatch --test-only -o $B/logs/l8_annot_ablation.%j.log scripts/run_l8_annotation_ablation.slurm $B
env $U sbatch -o $B/logs/l8_annot_ablation.%j.log scripts/run_l8_annotation_ablation.slurm $B
```

## Results (job 33466587, COMPLETED, 23 min wall, 6.4 GB peak RSS, node r29)

**Null result: the ablation did not test the annotation.** The filter stayed off:

```
ref_te_annotation: 0 of 444 site families have a same-family annotated copy
WARNING no site family matches an annotation family; did you pass --family-map?
ref_te_boundary: 0 of 1360 sites flagged (308974 annotated copies, window 50 bp)
```

| Run | Calls | 10 bp P / R / F1 | 100 bp P / R / F1 |
|---|---|---|---|
| L8 benchmark (full `.out`) | 358 | 0.964 / 0.690 / 0.804 | 0.964 / 0.690 / 0.804 |
| L8 + library bed6 | 358 | 0.964 / 0.690 / 0.804 | 0.964 / 0.690 / 0.804 |

Call lists are identical (0 calls differ on chrom, position, family, TSD, strand, status).

Why: RelocaTE3 L8 gives a **site** the full library header as its family
(`Os0625_mPing#MITE/Tourist`), but gives an annotation **copy** the first word of its name
(split on whitespace or `#`: `Os0625_mPing`). The two never agree, whatever the annotation,
unless `--family-map` maps copy names to the full headers. (The pre-run check above compared
the bed6 with the first word of the library headers, which is the copy rule, not the site
rule; that is why it predicted a match.)

So in every benchmarked L8 run, and here, `ref_te_boundary` was inactive. lr-absence did use
the annotation (10 matched copies genotyped here), but absences are not scored.

## Decision (user, via the orchestrator, 2026-12-22): option B, no second job

No family-map run. The benchmark records instead:

- The reference-copy filter (`ref_te_boundary`) was **inactive in all benchmarked L8 runs**:
  site family = full library header, copy family = first word, and no family map was given.
- The one-sample ablation with the library-derived annotation is a null result: 0 calls
  differ (358 = 358; P 0.964, R 0.690, F1 0.804 at 10 and 100 bp).
- Upper bound: on that sample 358 calls = 341 spanning + 17 clip-only, and the filter acts on
  clip-only sites only, so at most 17 calls could change.
- r3-longread advises that any family-map run is a labelled ablation, never the headline.

## Notes
- r3-longread answered (2026-12-22, code read, nothing changed): not deliberate. Copy family
  = first word split on whitespace and `#` (`refte.py:30-34,158-172`); site family = the
  library header truncated at whitespace only by minimap2 (`annotate.py:12`). The mPing
  library of the real lines has no `#`, so it was never seen. Clean fix (same rule for sites)
  is a RelocaTE3 code change, not proposed for this benchmark. `--family-map` (copy name ->
  exact site family) is the current way to bridge it: a name translation, not tuning, applied
  before the first-word rule (`refte.py:364-366`). Record any such run as a labelled
  ablation (filter on, family map from library headers), not the headline: no other caller
  gets a map.
- Upper bound on this sample: `ref_te_boundary` flags clip-only sites only. Of the 358 PASS
  calls, 341 are spanning and 17 clip-only, so a family-map run can remove at most 17 calls.
