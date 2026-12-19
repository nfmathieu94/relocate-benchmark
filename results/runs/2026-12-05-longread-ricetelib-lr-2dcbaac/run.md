# Long-read RelocaTE3 2dcbaac (pre-L8) on ricetelib_lr

Run id: `2026-12-05-longread-ricetelib-lr-2dcbaac`

## Why this run

This was the first benchmark run of the RelocaTE3 long-read module (`relocate3-longread`)
on the simulated long-read panel `ricetelib_lr`, which has known truth. It is the pre-L8
baseline that the L8 run (`2026-12-17-longread-l8`, RelocaTE3 `1fa4314`) is compared
against. It was saved afterwards so that the comparison is read from stored bundles, not
from the pipeline's report tables.

## How it differs from earlier runs

- Caller `relocate3-longread`: RelocaTE3 `2dcbaacc3fc7a770569d07d872b2f5e375fa8d00`
  (`0.3.0rc1.post138+g2dcbaac`), checkout `RelocaTE3_jason/RelocaTE3-bench-2dcbaac`.
  - Command: `relocaTE3 run-all --read-type <platform> --consensus-engine abpoa`.
  - The commit is recorded in each sample's `provenance.txt`, which is kept in the bundle.
- Dataset `ricetelib_lr`: 18 samples (ONT-HQ and HiFi × 5/15/30x × 3 replicates).
  Scoring is tsd-interval at 10 bp, with the 100 bp locus window beside it.
- Run by r3-longread from the main checkout on 2026-12-05, before the caller-version
  hook existed, so no `caller_version.json` exists.

## What it should determine

The long-read baseline accuracy and cost per platform and coverage, before the L8
ghost-call filters. With the L8 bundle `ricetelib_lr/relocate3-longread-l8/1fa4314`,
it shows what L8 changed.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-05-longread-ricetelib-lr-2dcbaac`.

## Notes

- **Tier legacy** (user decision 2026-12-19, relayed by the relocate-dev orchestrator).
  The same rules as the other 2dcbaac legacy save apply:
  - **Clean state at submit: unknown.** The manifest's `dirty: false` means no
    modification is known, not that one was checked.
  - **SLURM job ids: unknown** (not recorded).
- **Caller config mismatch.** `provenance.caller_config.repo` shows the
  `RelocaTE3-bench-fad14a5` checkout. `config/benchmark.longread.toml` was switched to
  fad14a5 on 2026-12-11 (commit 61f13fb, for the real_ont runs), after this run. The
  other settings (adapter, `consensus_engine = "abpoa"`) are the ones this run used. The
  per-sample `native/<sample>/provenance.txt.gz` records the commit actually run
  (2dcbaac).
- Run date 2026-12-05 comes from `provenance.txt` (14:12–14:42 PST). All 18 samples
  have `.run_complete` and resource rows (`time -v`).
- **HiFi 30x samples:** they ran on the HiFi 30x reads as they were on 2026-12-05.
  data-sim later verified those reads as intact (see `2026-12-17-longread-l8`).
