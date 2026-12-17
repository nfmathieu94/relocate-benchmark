# Leaderboard phase 1b: run records, keep lists, prune

## Date/time
2026-12-17 15:41 PST (America/Los_Angeles). Branch `feat/leaderboard`
(worktree `../relocate-benchmark-leaderboard`). Follows `docs/2026-12-17-leaderboard-phase1.md`.

## Purpose
Make every saved bundle belong to a documented run record, keep the small native outputs
needed to re-normalize calls, and free disk by pruning verified sample intermediates
(`/bigdata` was 97% full; one sample's intermediates are ~24-35 GB; the checkpoint ricetelib
run alone is 565 GB). Plan: `docs/plans/2026-12-17-leaderboard-phase1b-runs-and-prune.md`.
Design: `docs/plans/2026-12-17-leaderboard-design.md` section 6. How-to: `docs/leaderboard.md`.

## Current status
- Done (commits `6da6bd8..HEAD`): review fixes (replay/frozen never full tier,
  `coordinate_policy` required, scoring-difference warning), one parameter set per caller
  name, run records (`bench run new/add-job/link/show`, `bench check`, `bench save --run`),
  run record for the 18 checkpoint bundles (`2026-10-07-checkpoint-213a0df`), keep lists and
  native outputs + `time -v` in bundles, native file integrity checks, `bench prune`
  (dry run unless `--yes`), prune review fixes.
- No real prune has been run. Tests use temp dirs only.
- Long-read data: the HiFi 30x long-read reads were accepted as-is by the user on 2026-12-17.
  data-sim and r3-longread verified them intact (~739k reads, 11.09 Gb, 29.7x). Panel QC
  files and `.complete` are still pending from data-sim. The benchmark does not use reference
  controls.

## Commands
```bash
alias bench='pixi run --manifest-path env/benchmark/pixi.toml bench'
bench run new <id> --title "..." ; $EDITOR results/runs/<id>/run.md
bench run add-job <id> <slurm_job_id> --note "..."
bench save --run <id> --dataset <d> --caller <c> --source-root ../relocate-benchmark --dry-run
bench save --run <id> --dataset <d> --caller <c> --source-root ../relocate-benchmark
bench run show <id> ; bench check ; bench rescore --check
bench prune --run <id> --source-root ../relocate-benchmark          # dry run first
bench prune --run <id> --source-root ../relocate-benchmark --yes
pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests
```

## Failures / issues
- Pre-existing: `tests/test_coordinate_policy.py` imports `pytest`, which is not in the
  benchmark env, so unittest discovery reports 1 error.
- Pre-record run dirs (older runs with no run record) cannot be pruned by `bench prune`
  (bundles imported without absolute `work_dir`/`source_root`, or no native outputs). They
  need a per-directory decision.
- Resubmitting pipeline tasks over a pruned run dir is unsupported (`.run_complete` skip logic
  is not enough; RelocaTE2 `run.sh` runs `validate.py` on complete dirs).
- Review rounds found and fixed: lock ownership and scope, `--source-root` mismatch,
  `slurm_jobs` validation, optional keep globs, hard-link byte counting.

## Decisions
- Run records are required for saves (`bench save --run`); `run.md` "Why this run" must be
  filled in. The manifest has a top-level `run_id`.
- One caller name per parameter set. Omitted keys count as the adapter's default
  (normalization), so omitting a default is not a new set.
- `tsd-interval` is the default scoring `coordinate_policy` (registered per dataset, fixed).
- Replay and frozen runs are never saved at full tier (`--tier dev` only).
- Keep lists (`callers/<adapter>/keep.txt`): one glob per line; `?` prefix marks an optional
  glob. Missing keep list is refused at full tier; unmatched required glob refused at full.
- Prune safety rules: dry run unless `--yes`; `--source-root` must equal the bundle's saved
  source root; protected runs (`config/protected_runs.toml`); calls and native files must
  match bundle sha256s; refuses while SLURM jobs run; a sample is pruned whole or not at all;
  exit 0 / 2 (skipped or failed) / 1 (refusal); small provenance files are kept.
- Long-read HiFi 30x reads accepted as-is (user, 2026-12-17); see Current status.

## Next steps
1. First real prune dry run on a non-protected run, after the long-read session releases the
   main checkout. Needs the user's go-ahead before `--yes`.
2. Import long-read L8 runs (`relocate3-longread-l8` @ `1fa4314`, clean) and pre-L8 runs
   (`2dcbaac` ricetelib_lr; `fad14a5` real_ont) into run records.
3. Truthless datasets.
4. Phase 2: comparisons between bundles + static site.
5. Cleanup decisions for pre-record run dirs, per directory (the user decides).
6. Merge prerequisites: 19+ unpushed main commits; rebase onto main `c0f3612` or later.
