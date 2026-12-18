# Leaderboard Phase 1b: Review Fixes, Run Records, Keep List, Prune — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans (or subagent-driven-development) to implement this plan task-by-task.

**Goal:** Close the phase-1 final-review gaps, give every benchmark run a documented run record, keep small native outputs in bundles, and safely delete large intermediates after saving.

**Architecture:** Extends `bench/` (phase 1). Run records live in `results/runs/<id>/{run.md,run.toml}`; `bench run new` creates them, `bench save --run` links bundles, `bench prune --run` deletes verified intermediates. Design: `docs/plans/2026-12-17-leaderboard-design.md` §6.

**Tech Stack:** Python 3.12 stdlib, unittest, pixi env `env/benchmark`, ruff.

**Worktree:** `../relocate-benchmark-leaderboard`, branch `feat/leaderboard`. The main checkout `../relocate-benchmark` is FROZEN for writes until the long-read session pings (its SLURM arrays use it). No real prune runs in this plan.

**Conventions:** as phase 1. TDD for every behavior: failing test → see it fail → implement → pass → commit. Refusals raise `BenchError`. Commit trailers:
```
Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01CT7G8bbFTtLxTXeb4MV9eR
```
Test command: `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests 2>&1 | tail -4` (known pre-existing error: `test_coordinate_policy` needs pytest).

This plan is specification-level (behavior + tests to write); implementers write the code test-first and follow existing module patterns.

---

### Task 1: Scoring rule consistency (final review Important 1)

Files: `bench/datasets.py`, `bench/bundle.py`, `bench/cli.py`, `config/benchmark.toml`, `docs/leaderboard.md`, tests.

1. `scoring_params`: `coordinate_policy` becomes **required** at registration (BenchError if absent). Test.
2. `config/benchmark.toml` `[scoring]`: add `coordinate_policy = "tsd-interval"` (user decision). Check no test/pin hashes `benchmark.toml` (`grep -rn "benchmark.toml" config/*.json tests/`); run config tests.
3. `save_bundle`: if the config's `[scoring]` (window, policy) differs from the dataset's registered scoring, return/emit a warning (not refusal) that the run's own pipeline report used different scoring; the bundle is scored with the dataset's. Implement as `save_bundle(..., warn=print_to_stderr)` callback or by returning `(bid, warnings)`; CLI prints `WARNING: …`. Test that the warning is produced and the save succeeds.
4. Fix `docs/leaderboard.md` example (uses `benchmark.toml`, now consistent).

### Task 2: Replay / frozen runs cannot be full tier (Important 2)

1. `pipeline/write_caller_version.py`: record `"mode"`: `"replay"` if the caller config has `replay_manifest`, `"frozen"` if `adapter` ends with `callers/frozen`, else `"run"`. Test.
2. `save_bundle`: refuse `tier == "full"` when the caller config has `replay_manifest`, or adapter is `callers/frozen`, or the record's `mode` is not `"run"`. Message: "replay/frozen runs measure replays or copies; save with --tier dev". Tests (config-based and record-based).

### Task 3: Rerun must not relabel finished samples (Important 3)

`pipeline/run_benchmark_array.sh`: if `$OUTDIR/.run_complete` exists, do not delete an existing `$VERSION_FILE`; if none exists, write nothing (save will then require explicit flags). Only when the sample is not complete: `rm -f` + record. Keep non-fatal. Update `ArrayHookTest`; add a test that runs the extracted hook block under `bash -euo pipefail` with a fake completed OUTDIR and a pre-existing version file and asserts the file is unchanged (this also addresses the "text-only test" minor). Re-pin `pipeline/run_benchmark_array.sh` sha256 in `config/checkpoint-213a0df.source.json` (keep the `pre-leaderboard` backup unchanged). Note: the main checkout's running arrays use main's copy, not this branch.

### Task 4: Review minors that phase 2 depends on

1. Provenance key: CLI `save` stores `source_config` (same as legacy). Test.
2. `work_dir` and `source_root` recorded as absolute resolved paths. Test.
3. CLI `save --caller-git-rev REV`. Test.
4. Explicit `--clean/--dirty` that contradicts a recorded git `dirty` → refuse. Test.
5. `rescore` computes all bundles first, then writes (no partial rewrite on a later failure). Test with a failing second bundle: first bundle's stale scores unchanged.
6. Manifest gets optional `run_date` (ISO date): from the record's write time if a caller_version.json exists (add `recorded_at` UTC timestamp to `write_caller_version`), else from the `--run-date` CLI option / legacy mapping `run_date` key. `validate_manifest` accepts optional `run_date` (YYYY-MM-DD) and optional `run_id` (name pattern) without a schema bump. Tests.
7. `benchmark_dirty` (bool) recorded in provenance from `git status --porcelain --untracked-files=no` of the benchmark repo. Test via injected value.
8. Docs: relative `--results-root` resolves from repo root under the pixi task; global options go before the subcommand; what `legacy` tier is for; why the 5 checkpoint aligner variants are `full` (source-pinned run) — in `docs/leaderboard.md` and the phase-1 note.

### Task 5: Parameter-set consistency per caller name (user decision)

`save_bundle`: compute `params` = caller config minus non-parameter keys `{"enabled","repo","label","adapter","adapter_type","version"}`. Before saving, scan existing bundles of the same caller name (any dataset/version, via `iter_bundles`); if any has different `params` (from its `provenance.caller_config`), refuse: "caller name X was saved with different parameters (<diff keys>); use a new caller name per parameter set". Store `params_sha256` (sha256 of canonical JSON of `params`) in provenance. Tests: same params different version OK; different params refused; non-parameter key differences (repo path) OK. Verify against the 18 imported bundles: the import must still be accepted (dry run in scratch).

### Task 6: Run records

Module `bench/runs.py`; CLI `bench run new`, `bench run show`; `save --run`.

1. `bench run new <id> --title "…"`: id must match `^\d{4}-\d{2}-\d{2}-[a-z0-9][a-z0-9-]*$`. Creates `results/runs/<id>/run.md` from a template with sections `## Why this run`, `## How it differs from earlier runs`, `## What it should determine`, `## Datasets and callers` (filled later from bundles by `run show`), `## Notes`; and `run.toml` = `{id, title, created, configs = [], slurm_jobs = [], bundles = [], prunes = []}`. Refuses existing id. Tests.
2. `bench run add-job <id> <jobid> [--note]` appends to `slurm_jobs`. Test.
3. `bench save … --run <id>`: required for new saves (BenchError if missing, unless `--no-run` for tests/dev is NOT offered — keep it required). Run must exist; save writes top-level `run_id` (decision 2026-12-17: top-level, not provenance) and `run_date`; after the bundle is in place, appends the bundle id and the config path to `run.toml` atomically (write temp + `os.replace`). Refuses if `run.md` still contains the template placeholder text in "Why this run" (forces documenting purpose before results enter the store). Tests.
4. `bench run show <id>`: prints title, purpose (first section of run.md), and a table derived from bundle manifests: dataset, caller, version, tier, dirty, params_sha256 (short), samples, run_date. Test on fixture.
5. Validation `bench check` (also used by CI later): every bundle listed in exactly one run.toml; every run.toml bundle exists; bundles with top-level `run_id` match the run listing them. Test.
6. Legacy: mapping supports top-level `run = "<id>"`; `import-legacy` requires the run record to exist (created first with `bench run new`), links bundles, skips linking for already-listed bundles. Then, in this worktree: create `results/runs/2026-10-07-checkpoint-213a0df/` with run.md summarizing (from `docs/2026-10-07-checkpoint-benchmark.md`, `docs/2026-10-16-r2-recovery-setup.md`): purpose (pinned RelocaTE3 213a0df checkpoint vs RelocaTE2, five aligner combinations, three simulated datasets), differences, question, notes (6 recovered R2 samples without timings). Link the existing 18 bundles via a one-off `bench run link <id> <bundle-id>...` command (adds to run.toml; bundles stay immutable; `bench check` accepts bundles without `run_id` if listed exactly once). Tests for `link`.

### Task 7: Keep list (native outputs + logs) in bundles

1. `callers/<adapter>/keep.txt`: one glob per line relative to the sample run dir, `#` comments. Create for `relocate2`, `relocate3`, `relocate3-checkpoint-213a0df`, `relocate3-longread` (and `frozen`/`relocate3-replay` if they produce native tables). Contents (verify against adapters' `run.sh`/`normalize.py`):
   - relocate2: `raw/repeat/results/ALL.all_nonref_insert.characTErized.txt`, `raw/repeat/results/ALL.all_nonref_insert.characTErized.gff`, `raw/repeat/results/ALL.all_nonref_insert.txt`, `relocate2.driver.log`
   - relocate3 / checkpoint: `raw/results/*.all_nonref_insert.characTErized.txt`, `raw/results/*.all_nonref_insert.characTErized.gff`, `raw/results/*.all_nonref_insert.txt`, `raw/results/*.all_nonref_supporting.txt`, plus any driver log the adapter writes
   - relocate3-longread: `raw/results/ALL.*.all_nonref_insert.characTErized.*`, `provenance.txt`
   Note: `checkpoint-213a0df.source.json` may pin adapter files; adding a new `keep.txt` file is not a pinned-file edit, but check `verify_source.py` doesn't hash whole adapter dirs.
2. `save_bundle`: for each sample, copy matching files (not symlinks; regular files only; per-file cap 50 MB → BenchError naming file) into `native/<sample>/<relative path>.gz` (deterministic gzip), record `native_sha256: {sample: {relpath: sha}}` in provenance; copy `<sample>.time-v.txt` from the resources dir into `resources/time-v/<sample>.txt.gz` when present. A glob matching nothing for a sample is a refusal at full tier, a warning otherwise. Tests with fixture files, including symlink ignored and oversize refused.
3. Adapter's keep list path: `cfg["callers"][caller]["adapter"]` relative to the benchmark repo root (not source root). Missing keep.txt → no native files, warning.

### Task 8: `bench prune`

Module `bench/prune.py`; config `config/protected_runs.toml`:
```toml
# Run directories that bench prune must never delete from.
# runs/checkpoint-213a0df: cached BAMs used by the dev replay tier
# (config/replay/checkpoint-213a0df.json).
protected = ["runs/checkpoint-213a0df"]
```
`bench prune --run <id> [--source-root S] [--yes]`:
1. For each bundle in the run: for each sample, sample dir = `provenance.work_dir/<sample>` (absolute). Checks, any failure → that sample is skipped with a reason (never partial):
   - bundle exists and validates; dir exists and resolves inside the source root's work root; not under a protected root (resolved paths);
   - `calls.normalized.tsv` sha256 == bundle `calls_sha256[sample]`;
   - all keep-list files recorded for that sample are present in the bundle (`native_sha256`), or the bundle has no keep list and `--allow-calls-only` is given;
   - no job in run.toml `slurm_jobs` is still in `squeue -h -j <ids>` (if `squeue` exists; if not, require `--no-slurm-check`).
2. Deletes everything in the sample dir except `calls.normalized.tsv`, `.run_complete`, `caller_version.json`, `provenance.txt`; uses `os.unlink` for files and symlinks, removes directories bottom-up with `os.walk(topdown=False)` without following symlinks; writes `PRUNED.json` (date, bundle id, bytes freed, files removed count).
3. Dry run (default): prints per sample the bytes that would be freed and total; `--yes` performs it. Appends `{date, samples, bytes_freed, dry_run=false}` to run.toml `prunes`.
4. Idempotent: a dir with `PRUNED.json` is reported as already pruned.
Tests (all in temp dirs): happy path frees and keeps the right files; checksum mismatch skipped; protected root refused; symlink to a file outside is unlinked, target untouched; symlinked dir not traversed; dry run deletes nothing; running jobs (mocked squeue) refused.

### Task 9: Docs and verification

- `docs/leaderboard.md`: run lifecycle — `bench run new` → fill run.md → submit + `bench run add-job` → `bench save --run` per caller × dataset → `bench run show` → `bench prune --run` (dry run, then `--yes`). Keep list, protected runs, disk notes (`/bigdata` 97% full on 2026-12-17; ~24-35 GB/sample intermediates).
- Progress note `docs/2026-12-17-leaderboard-phase1b.md` (date/time, purpose, status, commands, failures, decisions, next steps).
- Full suite + ruff; `bench check` passes on the worktree's `results/`; `bench rescore --check` 0 stale; golden test passes.

## Out of scope
Real prune of any directory (needs the user's go-ahead per run, after the long-read session releases the main checkout). Cleanup of older pre-record run dirs. Phase 2 site.
