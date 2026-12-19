# Locus window (100 bp), reported beside the primary 10 bp window

Date: 2026-12-19. Branch `feat/locus-window`, worktree `relocate-benchmark-locus-window`.

## Purpose

Competitor callers with coarse breakpoints (RetroSeq, PoPoolationTE2, TE-locate) find the
right locus but miss at 10 bp. Add a second, looser window so they get a locus-level view.
User approval relayed by the relocate-dev orchestrator (2026-12-19). It covers only an
additive change, on a local branch, built test-first, before any new caller runs. The
10 bp window stays the primary, unchanged headline metric.

## Decisions / logic

- Window: `LOCUS_WINDOW_BP = 100` in `bench/rescore.py`. Same `tsd-interval` policy,
  same one-to-one matching and TE-family rule as the primary scores; only the distance
  differs.
- The value was chosen from the truth sets only (no caller results were looked at).
  Adjacent true insertions are at least 676 bp apart in mping, ricetelib,
  ricetelib_divergence and ricetelib_lr (none within 500 bp), so one call cannot be
  within 100 bp of two true insertions. 100 bp is also under one 150 bp short read,
  and it matches the wide window `bench concordance` uses.
- Output: `scores/locus/{correctness,precision}.tsv` and `scores/locus/scoring.json`
  (`match_window` 100, `primary_match_window`, `role: "locus"`, `scoring_version`).
- Not changed: `scoring/score_calls.py` (the scoring version is unchanged), dataset
  records, truth, and the primary scores files. The golden test still reproduces
  checkpoint-213a0df.

## Status

- Tests: `tests/test_bench_rescore.py`, class `LocusWindowTest` plus 2 updated tests.
  Written red first, then green. Full suite: 938 tests; the only error is the known
  pre-existing `test_coordinate_policy` (needs pytest).
- Additive-only proof on a copy of `results/`:
  - `bench rescore` rescored the 19 truth bundles and skipped the 3 truthless bundles.
  - sha256 of every file before and after: 0 files changed or removed; 57 files added,
    each `scores/locus/{correctness.tsv,precision.tsv,scoring.json}` × 19.
  - Afterwards `rescore --check` reports 0 stale, and `bench check` is consistent.
- On this branch the committed bundles are stale (no `scores/locus/` yet). Merging needs
  the one additive rescore, which needs its own user approval.

## Done (2026-12-19)

Merged to main (779c196) and rescored with user approval. `bench rescore` added the 57
`scores/locus/` files to the 19 truth bundles (commit c0c9df2): no other file changed,
and `bench check` is consistent with 0 stale bundles.
