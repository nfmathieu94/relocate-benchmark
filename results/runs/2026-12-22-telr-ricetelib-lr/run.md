# TELR v1.1 on ricetelib_lr (competitor batch 1)

Run id: `2026-12-22-telr-ricetelib-lr`

## Why this run

TELR is the second competitor caller on the long-read simulated panel `ricetelib_lr`. Batch 1
was chosen by the user: current, maintained, widely used TE callers, each run from its own
release (plan: `docs/plans/2026-12-19-competitor-batch1.md`). A one-sample check
(ont-hq_cov15x_rep1, job 33427053) came first; the other 17 samples followed (job 33443123).

## How it differs from earlier runs

- Caller `telr`: TELR v1.1 (bergmanlab/TELR 406a704, bioconda telr 1.1), in the pixi
  environment `env/callers/telr` (lock sha256 `3530a8fd…`), used through
  `COMPETITOR_ENV_ROOT` from the competitors worktree.
- Command (`callers/telr/run.sh`): `telr -i READS -r MSU_r7 -l LIB -x {ont|pacbio} -t 8 -o OUT`.
  All defaults (NGMLR, Sniffles, wtdbg2, one polishing round, TELR's own RepeatMasker
  annotation) except the documented platform preset. Gzipped reads are decompressed to
  node-local scratch because TELR rejects `.fastq.gz`.
- Library: the same riceTElib library as every caller, with tool-safe names mapped back.
- Calls: TELR's JSON; family = first nested family; genotype 1/1 = homozygous, 0/1 =
  heterozygous.
- Scoring: the dataset's tsd-interval 10 bp window (headline), plus the 100 bp locus window.

## What it should determine

TELR's precision, recall and F1 on ricetelib_lr by platform (ONT-HQ, HiFi) and coverage
(5/15/30x), against TLDR (46d9718) and RelocaTE3 long-read L8, on identical reads, truth and
windows.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-22-telr-ricetelib-lr`.

## Failed samples (pre-declared failure rule, user decision 2026-12-21)

The bundle is **incomplete**: 3 of 18 samples crashed and are saved as zero calls and scored,
not dropped (`failed_samples.tsv`; log tails kept in the bundle under `failed/`). Saving them
this way was approved by the user via the orchestrator on 2026-12-22. TELR was not modified
and nothing was rerun.

| Sample | Task | Cause class |
|---|---|---|
| ont-hq_cov5x_rep1 | 33443123_36 | tool_crash |
| ont-hq_cov5x_rep2 | 33443123_37 | tool_crash |
| hifi_cov5x_rep2 | 33443123_46 | tool_crash |

Cause, identical in all three: at 5x, Sniffles reported no insertion with a repeat. The
insertion FASTA was empty (tasks 36, 46) or RepeatMasker found no repeat in it (task 37).
RepeatMasker then writes no `.out.gff`, and TELR exits with
`[Errno 2] No such file or directory: '.../vcf_ins_repeatmask/<sample>.vcf_ins.fasta.out.gff'`
/ `Repeatmasking VCF insertion sequences failed, exiting...` instead of reporting zero calls.
The other three 5x samples completed with 1 call each. The bundle's `scores/completed/` gives
the 15-completed-sample view next to the headline 18-sample scores.

## Notes

- Compute: every task had 8 CPU (like every caller), a 64 GB memory ceiling and a 72 h
  limit, on partition highclock. RelocaTE3 long-read ran on epyc with 8 CPU: same CPUs,
  slower cores, so runtime is reported as CPU-hours with a node-type note.
- CPU time (time -v): 233.5 CPU-hours for the 15 completed samples; 9.3 for the 3 crashes.
- Wall per sample: HiFi about 57 min / 1.7 h / 2.8 h, ONT-HQ about 59 min / 1.8 h / 3.1 h at
  5 / 15 / 30x. Peak RSS 4.5-6.2 GB.
- Low recall is expected from TELR's design: Sniffles' default minimum read support (10)
  removes most insertions at 5-15x (`docs/2026-12-21-fairness-check-tldr-telr.md`).
- Run dirs: 7.0 GB in total. Kept until the user decides on pruning.
