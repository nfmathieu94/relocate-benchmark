# TEMP2 v1.0.3 on ricetelib (competitor batch 1)

Run id: `2026-12-19-temp2-ricetelib`

## Why this run

This is the first competitor caller on the short-read leaderboard dataset `ricetelib`.
Batch 1 was chosen by the user: the current, maintained, widely used TE callers, each run
from its own release (plan: `docs/plans/2026-12-19-competitor-batch1.md`). TEMP2 is the
only short-read, library-based TE caller that is both maintained and widely used. The run
began as a one-sample check (cov15x_rep1); after that succeeded, the other 8 samples were
run, and the 9-sample bundle was saved (user decision: bundle only with all 9 samples).

## How it differs from earlier runs

- Caller `temp2`: TEMP2 v1.0.3 (weng-lab/TEMP2 `01c126c35dabbaa48610c78d53510f57a9b0777f`).
  - The source clone is clean at that commit.
  - The pixi environment is `env/callers/temp2` (lock sha256 `2c88753f…`), used through
    `COMPETITOR_ENV_ROOT` from the competitors worktree.
- Command: `TEMP2 insertion` with all documented defaults (`-M 2 -m 5 -U 0.8 -N 300`,
  fragment length estimated, no `-A/-T/-L/-S/-d`). TEMP2 maps the reads itself with bwa
  against MSU_r7.
- Inputs:
  - TE library: the same riceTElib library as every caller, with tool-safe names and a
    name map.
  - Reference TE copies (`-t`): RepeatMasker 4.1.8 of that library on MSU_r7 (job
    33342481; `cache/competitor_annotations/MSU_r7.fa.ac28471510ba7bcb/`).
- Call filter (fixed before any run): support class `1p1` and frequency >= 0.1, the
  published McClintock 2 default, applied in normalize.py.
- TSD: TEMP2 v1.0.3 reports its TSD column as coordinates, not as a sequence, so every TSD
  is `UNK` (fix 80c846f, applied to all 9 samples). TSD-exact is therefore 0 for TEMP2;
  detection metrics are unaffected.
- Scoring: the dataset's tsd-interval 10 bp window (headline), plus the 100 bp locus window.

## What it should determine

TEMP2's precision, recall and F1 on ricetelib at 5/15/30x, against RelocaTE2 and the
RelocaTE3 variants scored on identical inputs, truth and windows.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-19-temp2-ricetelib`.

## Notes

- Compute: every task had 8 CPU (like every caller in the benchmark), a 32 GB memory
  ceiling and a 16 h limit, on partition highclock. The RelocaTE2/3 runs used epyc: same
  CPUs, but slower cores, so wall times are not directly comparable (CPU-hours with a
  node-type note).
- SLURM:
  - 33347785 (task 21, cov15x_rep1), 24.4 min;
  - 33355822 (tasks 18-20 and 22-26, throttled to 4 at a time). Wall per sample: about
    10.7 min at 5x, 25 min at 15x, 48-49 min at 30x. Peak RSS (time -v) 5.2 GB at 5x and
    6.7 GB at 15x/30x.
  - All tasks COMPLETED, exit 0.
- cov15x_rep1 was re-normalized after the TSD fix from TEMP2's existing output (TEMP2 not
  rerun); all other columns and the scores were unchanged.
- Run dirs: about 7 GB at 5x, 21 GB at 15x, 40 GB at 30x (mostly `tmpTEMP2/`, which TEMP2
  keeps without `-d`), about 204 GB in total. Kept until the user decides prune or temp-dir
  removal.
