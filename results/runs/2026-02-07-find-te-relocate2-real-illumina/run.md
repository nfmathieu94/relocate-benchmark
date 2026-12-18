# RelocaTE2 2.0.1 on the real Illumina libraries (find_TE, legacy)

Run id: `2026-02-07-find-te-relocate2-real-illumina`

## Why this run

Legacy RelocaTE2 baseline for real-line concordance. The existing RelocaTE2 calls on the
22 trimmed real Illumina libraries (HEG4_1-4, A119_0, A119_1, A119_1.2, A119_1.3, A119_2,
A119_2.2, A123_0, A123_1, A123_1.2, A123_2, EG4_1-4, NB_1-4) are stored as the bundle
`real_illumina/relocate2/2.0.1`, so `bench concordance` can compare long-read and short-read
RelocaTE3 against RelocaTE2 from stored calls instead of reading the find_TE tree in place.

## How it differs from earlier runs

- Not run by the benchmark pipeline: the calls were produced by the find_TE RelocaTE2 runs and
  imported with `bench import-legacy` (`calls_template` entry,
  `config/legacy_import_relocate2_real_illumina.toml`), normalized as
  `callers/relocate2/normalize.py` does.
- No resource rows, no `time -v` files and no `caller_version.json`: runtime and memory are not
  comparable with pipeline runs.
- Tier `legacy` (previews only, never releases). The dataset `real_illumina` has no truth: no
  scores, only concordance.

## What it should determine

How well the L8 long-read RelocaTE3 calls (`real_ont/relocate3-longread-l8`) and the
short-read RelocaTE3 calls (`real_illumina/relocate3-blat-bwaaln`) agree with RelocaTE2 on the
real lines (HEG4, A119, A123, EG4), at windows 10 and 100 bp, with NB (reference line) as the
negative control: calls on NB are expected to be near zero for every caller.

## Limitations

- 5 libraries (A123_2, EG4_2, EG4_4, NB_1, NB_3) come from the 2026-10-19 rerun (SLURM
  30094904). The rerun script was not found and the module version was not logged, so
  RelocaTE2 2.0.1 is assumed (`relocate2/2.0.1` is the only module on the cluster).
- Inputs differ from the benchmark adapter (`callers/relocate2`): the run used pre-aligned,
  duplicate-marked CRAM converted to BAM (`--bam`), not the adapter's own bwa-mem alignment.
- The TE library `lib/mping.fa` has the same sequence as the dataset's TE library but a
  different header (`>mPing` vs `>mPing#DNA/Harbinger`).
- The bundle's `provenance.caller_config` shows the benchmark `relocate2` adapter config
  (blat / 250 / 2, the parameters that match); that adapter did not produce these files.
- No resource rows: runtime and memory cannot be compared.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-02-07-find-te-relocate2-real-illumina`.

## Notes

- Caller: RelocaTE2 2.0.1 (cluster module `relocate2/2.0.1`, the only version installed),
  script `find_TE/pipeline/find_mping_new/01_relocate_native_cram.sh`: aligner blat,
  `--size 250`, `--mismatch 2`, `--step 1234567 --split`, TE fasta `find_TE/lib/mping.fa`,
  genome `find_TE/genome/MSU_r7.fa`, RepeatMasker `find_TE/repeatmasker/test2_5.11.25`,
  trimmed reads (`fq_input/trim`) and pre-aligned CRAMs (`aln/<library>.sorted.markdup.cram`).
- Calls read from
  `find_TE/relocate2_raw_mping_results_trim_new/<library>/repeat/results/ALL.all_nonref_insert.characTErized.txt`
  (same files as `[concordance].relocate2_calls` in `config/benchmark.longread.toml`); each TXT
  is kept in the bundle as `native/<library>/…characTErized.txt.gz` with its sha256.
- History of the files (checked read-only 2026-12-18):
  - the full 722-library run on 2025-11-01/02 (logs `relocate2_new_11.1.2025_cram.*`);
  - 17 of the 22 files rewritten 2026-02-07/10 by the same script (its logs overwritten
    under the same 11.1.2025 name);
  - 5 libraries (A123_2, EG4_2, EG4_4, NB_1, NB_3) rerun 2026-10-19 in SLURM 30094904
    (`relocate2_rerun_20261019.30094904_<task>.log`) with the same settings; the rerun script
    was not found and the module version is not logged.
- run_date 2026-02-07 = the earliest file date (user decision 2026-12-18).
- Tier `legacy` by user decision (2026-12-18).
- Scratch import (2026-12-18): 22 libraries, 8,699 calls (NB_1-4: 2 each), byte-identical to
  `normalize.py`; bundle 189 KiB.
