# Long-read RelocaTE3 in the benchmark (design)

**Date:** 2026-12-05 (America/Los_Angeles)
**Status:** approved by the maintainer 2026-12-05; implementation plan next.
**Branch:** `feat/longread-benchmark` (worktree `../relocate-benchmark-longread`).
**Context:** RelocaTE3 long-read milestones L1–L6 are merged (RelocaTE3 PR #78,
main `2dcbaac`). Real-data and cross-tool validation belong here, not in the
RelocaTE3 repo.

## Purpose

Run RelocaTE3's long-read caller (`relocaTE3 run-all --read-type`) on the
large simulated long-read panel and on real ONT data, without re-running or
overwriting any existing short-read job, and add a dashboard tab that compares
long-read R3 with short-read R3 on calls, run time and peak memory.

## Decisions (2026-12-05, maintainer)

| Question | Decision |
|---|---|
| Real ONT lines | Parents HEG4, A119, A123, EG4 + NB (Nipponbare, reference line) as negative control. RILs can be added later as rows |
| Real-data TE library | mPing (`mping_superfam_header.fa`, the benchmark's mPing library), so the maintainer's existing RelocaTE2 mPing calls are a third comparison point |
| Simulated short-read baseline | `reports/checkpoint-213a0df/datasets/ricetelib` (frozen, hash-guarded); never re-run |
| Approach | A: extend the harness (per-dataset read type and caller list, long-read adapter, truthless mode), in a separate long-read profile with its own `runs/` and `reports/` roots. Rejected: standalone scripts (duplicated scoring/resources), Nextflow import (resources not measured like short reads) |
| Illumina pairing | Every Illumina library separately (22: HEG4 4, A119 6, A123 4, EG4 4, NB 4), as the RelocaTE2 find_TE runs did |
| Short-read R3 version | Simulated: checkpoint `213a0df`, labeled "before the memory fix" (the trim-step fix of 2026-10-29 cut 30x multi-TE peak RSS ~20 GB -> ~3.4 GB with identical calls). Real Illumina: current main `2dcbaac`, same as long-read |

## Datasets (profile `config/benchmark.longread.toml`)

| Dataset | Read type | Samples | Truth |
|---|---|---|---|
| `ricetelib_lr` | ont-hq, hifi | 18: `make_simulation_new/results/riceTElib_lr_benchmark` (5x/15x/30x x 3 reps x 2 platforms) | `truth_events.tsv`, same 500 events as short-read `ricetelib` (sha256 `fd7b3dba…`) |
| `real_ont` | ont-hq | 5: `nanopore_data/all_fq_final/concat_fq/{HEG4,A119,A123}.ont.fq.gz`, `UCD_03.16.2026_EG4_NB/concat_fq/{EG4,NB}.ont.fq.gz` | none |
| `real_illumina` | short (paired) | 22: `pop2_and_pop3_analysis/find_TE/fq_input/trim/<lib>_trim_R{1,2}.fastq.gz` | none |

- Real-data reference and annotation: `find_TE/genome/MSU_r7.fa` and
  `find_TE/repeatmasker/test2_5.11.25/MSU_r7.fa.out`, as the RelocaTE2 runs used.
- Reads are symlinked under a benchmark `panels/` folder with a manifest
  (the manifest reader only accepts paths under `panel_root`). No copies.
- Own roots: `runs/longread/`, `reports/longread/`. Submitting always uses
  this profile, so existing tasks are never re-dispatched (a re-dispatched
  finished task overwrites its `time -v` resources with the skip's seconds).

## Callers

- `relocate3-longread` (new adapter): `relocaTE3 run-all --read-type
  <platform> -1 <reads> -g <ref> -T <te> --repeatmasker <ann>
  --consensus-engine abpoa`; epyc partition (abPOA needs AVX2); emits the
  same `calls.normalized.tsv` via the 8-column characTErized parser.
- `relocate3-blat-bwaaln` (existing short-read adapter): `real_illumina` only.
- Both run RelocaTE3 from a dedicated detached checkout at main `2dcbaac`
  with its own pixi env (not the dev tree: `env.sh` runs `RT3_REPO`'s working
  tree). The commit is recorded in provenance.

## Harness changes

1. Dataset keys `read_type` and `callers = [...]`: tasks only for listed
   pairs. Existing profiles (no `callers` key) enumerate exactly as today.
2. Manifest reader: long-read rows with `reads` and no `r2`; submit's gzip
   check and the array script handle one read file.
3. `truth = false` datasets: run + `time -v` resources, no scoring; the
   aggregate and dashboard loaders accept them.
4. Index checks by read type (minimap2 `.mmi` for long reads, bwa index for
   short reads).
5. Re-pin `config/checkpoint-213a0df.source.json` for changed shared files
   (the frozen checkpoint results are not touched).

## Real-line concordance (`scoring/concordance.py`, new file)

- Match: same chromosome and normalized TE family, position within 10 bp;
  also reported at 100 bp (long- and short-read breakpoints can sit a few
  bases apart around the TSD).
- Per line: long-read R3 vs each short-read library and vs the line's library
  union; long-read R3 vs the existing RelocaTE2 per-library calls
  (`find_TE/relocate2_raw_mping_results_trim_new/<lib>/repeat/results/ALL.all_nonref_insert.characTErized.txt`,
  read in place); short library vs library as the baseline spread.
- Counts: shared, long-only, short-only, Jaccard.
- NB: non-reference call count per caller (expected near 0).

## Dashboard tab `06_long_vs_short`

- **Simulated (riceTElib, same truth):** recall and precision by coverage for
  short-read R3 @213a0df vs ONT-HQ vs HiFi; recall by class (hom / het /
  somatic) and TE group; wall time and peak RSS by coverage (short-read
  memory labeled "213a0df, before the memory fix").
- **Real lines:** concordance per line, agreement with RelocaTE2, NB control,
  time and memory per job (ONT per line, Illumina per library).
- Reads `reports/longread/` and the checkpoint riceTElib tables; existing
  pages unchanged.

## Testing and execution

- TDD (unittest, `env/benchmark` pixi env): pairing (and unchanged task
  lists for existing profiles), single-file manifests, truthless mode,
  concordance, dashboard transforms, page smoke test, re-pinned hash test.
- Staged sbatch runs: smoke (one 5x ONT-HQ sample + NB) -> 18 simulated ->
  5 ONT lines + 22 Illumina libraries. The NB smoke run sets realistic
  memory/time for whole-genome ONT (starting guess 64 GB, 8 CPU, 48 h).
- Results note in `docs/` when done.
