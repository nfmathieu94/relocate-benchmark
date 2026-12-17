# Leaderboard phase 1: results store

Superseded in part by `docs/2026-12-17-leaderboard-phase1b.md` (run records, keep lists, prune; `bench save` now needs `--run`).

## Date/time
2026-12-17 10:55 PST (America/Los_Angeles). Branch `feat/leaderboard`
(worktree `../relocate-benchmark-leaderboard`).

## Purpose
Save every finished benchmark run as an immutable, re-scorable result bundle under
`results/`, and import the existing checkpoint-213a0df results. Plan:
`docs/plans/2026-12-17-leaderboard-phase1-results-store.md`. How-to: `docs/leaderboard.md`.

## Current status
- `bench/` package + CLI (`dataset-add`, `save`, `rescore`, `import-legacy`) done, test-first.
- Array tasks record `<sample>.caller_version.json` beside the resource rows.
- Imported: 3 datasets (mping, ricetelib, ricetelib_divergence) x 6 callers = 18 bundles
  (RelocaTE2 2.0.1, plus RelocaTE3 213a0df with the aligners minimap2-minimap2, bwa-bwa,
  bowtie2-bwa, blat-bwa and blat-bwaaln). All are tier `full`, `dirty = false`.
- Golden check: all 18 bundles reproduce the frozen `reports/checkpoint-213a0df` correctness
  and precision tables exactly (36/36 subtests).
- `bench rescore --check`: 0 stale.
- `results/` is 4.4 MB of file content (36 MB on disk because of GPFS block size; 551 files).
- Full suite: 581 tests, 1 error (pre-existing, see below). Bench modules: all pass.

## Commands
```bash
pixi run --manifest-path env/benchmark/pixi.toml bench import-legacy --source-root ../relocate-benchmark --dry-run
pixi run --manifest-path env/benchmark/pixi.toml bench import-legacy --source-root ../relocate-benchmark
pixi run --manifest-path env/benchmark/pixi.toml python -m unittest tests.test_bench_golden -v
pixi run --manifest-path env/benchmark/pixi.toml bench rescore --check
pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests
ruff check bench pipeline/write_caller_version.py tests/test_bench_*.py tests/test_write_caller_version.py tests/bench_fixtures.py
```

## Failures / issues
- Pre-existing (baseline): `tests/test_coordinate_policy.py` imports `pytest`, which is not in
  the benchmark env, so unittest discovery reports 1 error.
- Pre-existing: the RelocaTE3 checkout `RelocaTE3_jason/RelocaTE3` is currently at `1fa4314`,
  so checkpoint-213a0df `verify_source` fails until it is reset to 213a0df. This did not affect
  the import, which only reads stored calls.
- Task 11 STOP condition hit and resolved: 6 RelocaTE2 samples have no resource rows (see
  Decisions).
- Deferred minor review items (not fixed):
  - `write_files` accepts "." as a file name
  - checksum dicts with mixed-type keys
  - the umask read is process-wide
  - TSV quoting and duplicate headers are not handled
  - no fsync
  - rescore errors print the bundle id twice
  - `ArrayHookTest` only checks the script text
  - the CLI's invalid-TOML message names `args.config`

## Decisions
- Tiers: `full` = leaderboard; `dev` = accuracy only (e.g. replay runs); `legacy` = imported
  without exact provenance, previews only. The 5 checkpoint aligner variants
  (`relocate3-*` @ `213a0df`) are `full`, not `legacy`, because their caller source is pinned
  file by file (`config/checkpoint-213a0df.source.json`, checked by `verify_source.py`).
- `bench` runs through the pixi task, which `cd`s to the repository root: relative
  `--results-root` / `--source-root` resolve from there. Global options (`--results-root`)
  go before the subcommand.
- Each dataset has fixed scoring parameters, recorded at registration:
  `coordinate_policy = tsd-interval`, `match_window = 10`.
- `caller_version.json` is written beside the resource rows
  (`reports/.../resources/<caller>/<sample>.caller_version.json`). The hook is non-fatal, and
  it records `dirty` only when git actually checked the tree.
- The checkpoint source was re-pinned. The previous pin was kept as
  `config/checkpoint-213a0df.pre-leaderboard.source.json`.
- A full-tier save needs an explicit clean/dirty decision when nothing recorded it
  (`--clean` / `--dirty`, or `dirty =` in the legacy mapping). Dev/legacy tiers default to clean.
- RelocaTE2 `missing_resources` exceptions (user decision): these recovered runs had their
  partial-rerun timing deliberately excluded (`docs/2026-10-16-r2-recovery-setup.md`, main
  checkout). They stay tier `full`, with the exceptions recorded in the manifest:
  - mping: cov30x_rep2, cov30x_rep3
  - ricetelib: cov15x_rep1, cov15x_rep3
  - ricetelib_divergence: div010_rep02_cov5x, div010_rep03_cov5x
- Legacy import uses an explicit mapping, `config/legacy_import.toml`. The main checkout is
  read only (`--source-root ../relocate-benchmark`).

## Phase 1b Task 8: `bench prune` (2026-12-17)
- `bench prune --run <id> [--source-root S] [--yes] [--allow-calls-only] [--no-slurm-check]`:
  a dry run unless `--yes`. See `docs/leaderboard.md` "Prune a run's intermediates".
- `config/protected_runs.toml` protects `runs/checkpoint-213a0df`, which both the replay
  manifest `run_root` and the `relocate2-frozen` `source_root` read.
- No real prune has run: the tests use temp dirs only. Before the first real prune, dry run
  against the main checkout once its SLURM arrays are done.
- Small fixes: the run lock is removed only by its owner; `run.toml` `bundles` and
  `configs` entries must be strings; keep-list lines starting with `?` are optional
  (`?relocate2.driver.log`).
- Task 7 review additions: keep lists for replay (`replay_source.txt`), frozen
  (`frozen_source.tsv`) and longread (optional `timing.tsv`, `ref_absence.txt`). Stricter
  keep-list parsing. A missing keep list is refused at full tier. `provenance.native_keep`
  is recorded. `bench check` and prune verify `native/` files. Prune adds
  `--allow-incomplete-keep`. Resubmitting pipeline tasks over pruned dirs is unsupported.
- Task 8 review fixes: `--source-root` must match the bundle's saved `source_root`.
  `slurm_jobs` entries are validated. `prune --yes` holds the run lock throughout. Run dirs
  are deduplicated. Exit code 2 on skipped or failed samples. Freed bytes exclude
  hard-linked files. `time_v_sha256` is recorded and checked. The r2-recovery runs are
  protected.

## Next steps
1. Phase 2 plan: comparisons between bundles + a static leaderboard site.
2. Bundles for truthless datasets and long-read runs:
   - relocate3-longread-l8 @ `1fa4314` (clean)
   - pre-L8 relocate3-longread @ `2dcbaac` (ricetelib_lr) and @ `fad14a5` (real_ont)
3. Optionally fix the deferred minor review items above.
