# RelocaTE3 checkpoint 213a0df vs RelocaTE2 2.0.1: full simulated benchmark

Run id: `2026-10-07-checkpoint-213a0df`

Record written 2026-12-17, after the run, from `docs/2026-10-07-checkpoint-benchmark.md`,
`docs/2026-10-12-checkpoint-recovery.md`, `docs/2026-10-16-checkpoint-results-audit.md` and
`docs/2026-10-16-r2-recovery-setup.md`.

## Why this run

Benchmark a pinned RelocaTE3 checkpoint (`main` at
`213a0df99af71a57fffad726138593b152fc9a77`, after PRs #50-#54) against RelocaTE2 2.0.1 on
all three simulated datasets before deciding on a RelocaTE3 release tag. RelocaTE3 ran with
five TE/genome aligner combinations, so the run also compares aligners.

## How it differs from earlier runs

- The RelocaTE3 source is pinned: a private adapter (`callers/relocate3-checkpoint-213a0df`)
  and a source guard (`config/checkpoint-213a0df.source.json`, checked by `verify_source.py`
  before work and before the completion sentinel) verify the git revision, package files,
  config, pipeline and adapter hashes. The guard pins source and settings, not FASTQ bytes or
  tool binaries.
- Both tools are scored with the explicit TSD-interval coordinate policy and the same 10-bp
  window (`config/benchmark.checkpoint-213a0df.toml`).
- Fresh output roots `runs/checkpoint-213a0df/` and `reports/checkpoint-213a0df/`; earlier
  results were kept.
- Resources: GNU `time -v` around the whole adapter (elapsed time, peak RSS); 64 GB, 8 CPUs,
  96 h per task on `epyc`.

## What it should determine

Compare RelocaTE3 (each aligner combination) with RelocaTE2 on all three panels: overall
accuracy, low-frequency somatic detections, TE groups, runtime and peak memory, to decide
whether the checkpoint can be tagged as a release without a performance loss.

Outcome (2026-10-16 audit, six incomplete RelocaTE2 samples excluded from all callers):
RelocaTE3 BLAT/bwa-aln had slightly higher pooled recall/F1 in each panel, but more multi-TE
false positives and about threefold higher peak RSS on 30x multi-TE samples. A universal
"no performance sacrifice" release claim is not supported. Full analysis:
`RelocaTE3_jason/RelocaTE3/docs/2026-10-16-full-checkpoint-results.md` and
`docs/2026-10-18-recovered-full-benchmark.md` in the RelocaTE3 repository.

## Datasets and callers

432 tasks: 72 samples (datasets `mping`, `ricetelib`, `ricetelib_divergence`) x 6 callers:
`relocate2` (2.0.1, digest-pinned BioContainer) and `relocate3-minimap2-minimap2`,
`relocate3-bwa-bwa`, `relocate3-bowtie2-bwa`, `relocate3-blat-bwa`, `relocate3-blat-bwaaln`
(version `213a0df`). Per-bundle versions, parameters and sample counts:
`bench run show 2026-10-07-checkpoint-213a0df`.

## Notes

- **History (SLURM job ids are in `run.toml`):**
  - Array 29610466 (tasks 0-431): the 72 RelocaTE2 tasks succeeded; all 360 RelocaTE3 tasks
    failed at the adapter's input check. Cause: a setup bug, not a RelocaTE3 failure.
    `pipeline/config_env.py` chose the settings export by adapter directory name, so the
    private checkpoint adapter got no settings. Fixed with `adapter_type = "relocate3"`; no
    scientific source, scoring, truth or successful result changed. Its aggregation job
    29610467 could never start (`afterok`) and was cancelled.
  - RelocaTE3 recovery array 29932898 (360 tasks) and aggregation 29932899 (completed
    2026-10-16 19:49:41 PDT).
  - The audit found six RelocaTE2 samples with missing chromosome outputs (a race creating the
    results directory). The RelocaTE2 adapter was fixed, and recovery array 30041652 with
    finalizer 30041653 reran insertion calling and characterization for those six from the
    existing BAMs (`runs/checkpoint-213a0df-r2-recovery/`), validated and promoted them;
    aggregation completed 2026-10-17 12:37:52 PDT. The source guard was refreshed for the
    RelocaTE2 adapter; the original is `config/checkpoint-213a0df.pre-r2-recovery.source.json`.
- **Six recovered RelocaTE2 samples have no timings.** Their recovery timings are partial
  reruns, kept separately in `logs/r2-recovery-resource.<array>_<task>.txt`, and must not be
  presented as full-pipeline runtimes. The `relocate2` bundles record them as explicit
  `missing_resources` exceptions (full tier otherwise needs a resource row per sample):
  - `mping`: `cov30x_rep2`, `cov30x_rep3`
  - `ricetelib`: `cov15x_rep1`, `cov15x_rep3`
  - `ricetelib_divergence`: `div010_rep02_cov5x`, `div010_rep03_cov5x`

  Paired resource comparisons must exclude these six samples from every caller.
- **Bundles:** the 18 bundles were imported on 2026-12-17 with `bench import-legacy`
  (`config/legacy_import.toml`), full tier, clean, before run records existed. They have no
  `run_id` or `run_date` and no `caller_version.json` record; they were listed here with
  `bench run link` and were not modified.
- `runs/checkpoint-213a0df` also holds the cached BAMs used by the dev replay tier
  (`config/replay/checkpoint-213a0df.json`).
