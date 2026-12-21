# TLDR @46d9718 on ricetelib_lr (competitor batch 1)

Run id: `2026-12-21-tldr-ricetelib-lr`

## Why this run

TLDR is the first competitor caller on the long-read simulated panel `ricetelib_lr`. Batch 1
was chosen by the user: current, maintained, widely used TE callers, each run from its own
release (plan: `docs/plans/2026-12-19-competitor-batch1.md`). TLDR is a maintained ONT and
PacBio TE caller (183 citations) that accepts a user TE library. A one-sample check
(ont-hq_cov15x_rep1) came first; the other 17 samples followed after it succeeded.

## How it differs from earlier runs

- Caller `tldr`: TLDR at adamewing/tldr `46d9718591505f66dad4a76c8419549c9b054fed`. Its last
  tag, 1.2.2 (2021), is 32 commits older, so the latest commit is pinned (the version rule).
  - Installed as a pinned git dependency in the pixi environment `env/callers/tldr`
    (lock sha256 `2c028cbc…`), used through `COMPETITOR_ENV_ROOT` from the competitors
    worktree. `tqdm` was added because the code imports it but TLDR's `tldr.yml` omits it.
- Command:
  - reads mapped with minimap2 by platform (`map-ont` for ONT-HQ, `map-hifi` for HiFi),
    sorted and indexed with samtools;
  - then `tldr -b BAM -e LIB -r MSU_r7 -p 8 -o OUT --min_te_len 80 --max_te_len 16547`,
    other options at their defaults.
- The size window 80-16547 bp is the riceTElib library's length range. It was decided by
  the user on 2026-12-19, before any TLDR run (f3dbaf7); TLDR's defaults of 200/10000 bp
  would drop 54 of the 500 families.
- Library: the same riceTElib library as every caller, written with TLDR's required
  `>Superfamily:Subfamily` headers (Subfamily = the tool-safe name, scored and mapped back).
- Calls: TLDR's own PASS rows only. Position = Start + 1 (Start is the 0-based first TSD
  base, checked on TLDR's test data).
- Scoring: the dataset's tsd-interval 10 bp window (headline), plus the 100 bp locus window.

## What it should determine

TLDR's precision, recall and F1 on ricetelib_lr by platform (ONT-HQ, HiFi) and coverage
(5/15/30x), against RelocaTE3 long-read L8 (1fa4314) and pre-L8 (2dcbaac), on identical
reads, truth and windows.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-21-tldr-ricetelib-lr`.

## Notes

- Compute: every task had 8 CPU (like every caller), a 32 GB memory ceiling and a 12 h
  limit, on partition highclock. RelocaTE3 long-read ran on epyc with 8 CPU: same CPUs,
  slower cores, so runtime is reported as CPU-hours with a node-type note.
- SLURM:
  - 33355500 (task 57, ont-hq_cov15x_rep1);
  - 33427198 (17 tasks: 54-56 and 58-71, throttled to 4 at a time).
  - All COMPLETED, exit 0.
- Wall per sample (time -v): HiFi about 3 / 8 / 15.5 min, ONT-HQ about 6 / 18 / 33 min at
  5 / 15 / 30x. Peak RSS 5.5-6.7 GB.
- Run dirs (mostly the minimap2 BAMs): about 1-1.4 GB at 5x, 2.9-4.2 GB at 15x,
  5.7-8.3 GB at 30x; about 75 GB in total. Kept until the user decides on pruning.
