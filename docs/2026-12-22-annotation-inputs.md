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

## Results

Pending job 33466587.

## Next steps

- Report the ablation to the orchestrator. If the library-derived annotation changes L8
  materially, the annotation-parity decision (which annotation every caller gets, and
  whether L8 needs `--family-map` for the full `.out`) goes to the user before any rerun.
