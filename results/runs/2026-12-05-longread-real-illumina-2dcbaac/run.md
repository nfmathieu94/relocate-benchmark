# Short-read RelocaTE3 2dcbaac (blat/bwaaln) on real Illumina libraries

Run id: `2026-12-05-longread-real-illumina-2dcbaac`

## Why this run

The short-read side of the real-line concordance in the long-read benchmark
(`config/benchmark.longread.toml`, `[concordance]`): short-read RelocaTE3 calls on the
22 trimmed Illumina libraries of the real lines HEG4, A119, A123, EG4 and NB, compared
with long-read RelocaTE3 on ONT reads of the same lines and with RelocaTE2. Real lines
have no truth, so agreement between callers (with NB as a negative control) is the
measure.

## How it differs from earlier runs

- Caller `relocate3-blat-bwaaln`: RelocaTE3 short-read with R2-parity settings
  (TE aligner BLAT, genome aligner bwa aln, `tsd = "UNK"`, two-sided junctions), from
  the pinned checkout `RelocaTE3_jason/RelocaTE3-bench-2dcbaac`.
- Dataset `real_illumina` (truth = false): mPing library, MSU7 reference and the find_TE
  RepeatMasker annotation, the same as the RelocaTE2 find_TE runs.
- Run by r3-longread from the main checkout on 2026-12-05/06 as part of the long-read
  benchmark; it predates the caller-version hook, so no `caller_version.json` exists.

## What it should determine

How well short-read RelocaTE3 (2dcbaac) agrees with long-read RelocaTE3 (L8, `1fa4314`)
and with RelocaTE2 on real lines, per line and overall, at 10 and 100 bp windows,
and that NB stays near zero non-reference calls.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-05-longread-real-illumina-2dcbaac`.

## Notes

- **Tier legacy** (user decision 2026-12-18, relayed by the relocate-dev orchestrator),
  because provenance is incomplete:
  - Version: RelocaTE3 `2dcbaacc3fc7a770569d07d872b2f5e375fa8d00`
    (`0.3.0rc1.post138+g2dcbaac`), per r3-longread and the checkout's HEAD today.
  - **Clean state at submit: unknown.** The checkout is clean today, but nothing
    recorded its state when the jobs were submitted (confirmed by r3-longread). The
    manifest's `dirty: false` reflects that no modification is known, not a verified
    check.
  - **SLURM job ids: unknown** (not recorded; r3-longread did not find them).
- Run dates from `.run_complete`: 1 library on 2026-12-05, 21 on 2026-12-06; run date
  recorded as 2026-12-05.
- Resource rows (`time -v`) exist for all 22 libraries.
