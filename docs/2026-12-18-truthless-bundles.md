# Truthless bundles and stored-call concordance

## Date/time
2026-12-18 10:55 PST (America/Los_Angeles). Branch `feat/truthless-bundles`
(worktree `../relocate-benchmark-truthless`, from `main` @ `5cdb973`). Plan:
`docs/plans/2026-12-18-truthless-bundles.md`. How-to: `docs/leaderboard.md`.

## Purpose
Save runs on real data (no truth: the 5 real ONT lines, the real Illumina libraries) as
result bundles, and compute real-line concordance (long vs short RelocaTE3 vs RelocaTE2,
NB as negative control) from stored bundle calls, so the run dirs can be pruned later.

## Current status
- Done, fixture tests only (temp dirs), no real data touched:
  - Task 0 `f17a208`: params_sha256 test invariant fixed.
  - Task 1 `88d6d2d`: `bench dataset-add` for `truth = false` datasets.
  - Task 2 `91ba5d4`: manifest `"truthless": true`; `bench save` without `scores/`.
  - Task 3 `f15c4e3`: rescore skips, check validates truthless bundles; run show, prune.
  - Task 4 `4c1154b`: `bench concordance` from stored calls (golden = `compute()`).
  - Review fixes `5936e11` (Tasks 1-3: I1-I2, M1-M4) and `0665685` (Task 4 review:
    unreadable/symlinked calls refused, `concordance_version` covers `score_calls.py`,
    public helper names, long/short dataset checks).
  - Task 6: this note and `docs/leaderboard.md`.
- Task 5 (2026-12-18 ~11:50 PST, branch `feat/relocate2-legacy-import`, worktree
  `../relocate-benchmark-r2legacy`, from `main` @ `62cc604`): `bench import-legacy`
  `calls_template` entries (RelocaTE2 characTErized TXT read in place), `caller_config_file`,
  `bench prune` skips them; mapping `config/legacy_import_relocate2_real_illumina.toml`.
  Scratch import only (see "Task 5 scratch import" below); nothing saved in `results/`.
- Not registered or saved: `real_ont`, `real_illumina`, any real-data bundle.
- Verification at each commit: full suite (only the known `test_coordinate_policy`
  import error), ruff clean, `bench check` consistent, `bench rescore --check` 0 stale
  on the 19 existing bundles.

## Commands
```bash
alias bench='pixi run --manifest-path env/benchmark/pixi.toml bench'
# all below need approval for real data (see Next steps)
bench dataset-add --dataset real_ont --config config/benchmark.longread.toml \
  --source-root ../relocate-benchmark
bench save --run 2026-12-17-longread-l8 --dataset real_ont --caller relocate3-longread-l8 \
  --config config/benchmark.longread.toml --source-root ../relocate-benchmark --dry-run
bench concordance --long real_ont/relocate3-longread-l8/<v> \
  --short real_illumina/relocate3-blat-bwaaln/<v> [--relocate2 real_illumina/relocate2/<v>] \
  --windows 10,100 --control NB
bench check && bench rescore --check
# tests
pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests
```

## Task 5 scratch import (2026-12-18, read-only on real data)
Copy of `results/` in the session scratchpad; `real_illumina` registered there, run record
`2025-11-01-find-te-relocate2-real-illumina` (the id before the run-date decision) created there; `import-legacy --dry-run` then a
real import into the scratch root only.
- `real_illumina/relocate2/2.0.1`: 22 libraries, 8,699 calls; per library A119_0 472,
  A119_1 455, A119_1.2 461, A119_1.3 466, A119_2 443, A119_2.2 440, A123_0 415, A123_1 281,
  A123_1.2 279, A123_2 309, EG4_1 634, EG4_2 508, EG4_3 449, EG4_4 538, HEG4_1 632,
  HEG4_2 635, HEG4_3 642, HEG4_4 632, NB_1-4 2 each.
- Every library's calls byte-identical to `callers/relocate2/normalize.py` on the same TXT.
- Bundle 189 KiB apparent (280 KiB on disk), 45 files. `bench check` consistent,
  `rescore --check` 0 stale, `bench prune` (dry run) skips it with the calls_template reason,
  rerun of the import skips it (exists).
- Provenance conflict: no TXT dates from 2025-11-01. The 722-task array ran 2025-11-01/02,
  but 17 of these 22 files were written 2026-02-07/10 (same script, modified 2026-02-07;
  logs with the 11.1.2025 name overwritten) and 5 (A123_2, EG4_2, EG4_4, NB_1, NB_3) on
  2026-10-19 (job 30094904, `relocate2_rerun_20261019.*` logs; blat/250/2; script not found,
  module not logged). User decision 2026-12-18: run_date 2026-02-07 (earliest file date),
  run `2026-02-07-find-te-relocate2-real-illumina`; mapping notes carry the history. Draft
  run.md: `docs/run-records/2026-02-07-find-te-relocate2-real-illumina.run.md`.

## Failures / issues
- Task 0: `tests/test_bench_runs.py` `RepoBundlesTest.test_params_sha256_matches_recomputation`
  failed on `main` after the L8 bundle `ricetelib_lr/relocate3-longread-l8/1fa4314` was
  saved (`5cdb973`). The test asserted that filling adapter defaults never changes the
  params hash; that held only for the 18 imported checkpoint bundles (configs state every
  key). The L8 config omits defaulted keys, so its stored (normalized) hash differs from
  the raw hash by design. Fixed invariant: stored `params_sha256` == hash of normalized
  params; normalized == raw only for bundles without a stored hash. No bundle changed.
- `test_coordinate_policy` fails to import (known, unrelated to this branch).

## Decisions
- Task 5 calls source: `save_bundle(calls_source=...)`, `RunDirCalls` (default, unchanged
  behavior) or `TemplateCalls` (no run dir: no `caller_version.json`, resource rows or
  time -v; tier legacy/dev only; native = the TXT; provenance `calls_template` +
  `calls_files`, no `work_dir`). One save path, no duplicated logic.
- Task 5 caller config: `benchmark.longread.toml` defines `real_illumina` but not
  `relocate2`; `benchmark.toml` defines `relocate2` (blat/250/2) but not `real_illumina`. The
  mapping entry names the caller's config with `caller_config_file` (only with
  `calls_template`; refused if both configs define the caller) rather than adding a
  `[callers.relocate2]` to the long-read profile (which would change a config used for
  dispatch) or an inline table (a second definition of the same parameters).
- Truthless `samples.tsv` applies the pipeline's short-read fill (`read_type = short`,
  `platform = illumina` unless stated; `combine_reports._TRUTHLESS_SHORT_FILL`), so it
  matches the pipeline's truthless `samples.tsv`. Long-read rows keep `platform`/`read_type`.
- `dataset.json` of a truthless dataset records `source_panel_manifest` (resolved absolute
  path, e.g. under `/bigdata/...`) and its sha256 as provenance; not compared on
  re-registration (only the sample list, truth flag and scoring are fixed).
- `bench concordance` reuses `scoring/concordance.py`: `compute()`'s pair/control loop was
  moved unchanged into `build_rows()`, which both use (one matching implementation;
  existing concordance tests unchanged and green).
- Output idempotency: an existing concordance output dir with identical
  `pairs.tsv`/`control.tsv`/`inputs.json` is `unchanged`; a differing one is refused (move it
  aside to regenerate). `inputs.json` includes `concordance_version` (sha256 prefix over
  `scoring/concordance.py` and `scoring/score_calls.py`), so any change to either file makes
  a rerun into an existing output dir refuse: choose a new `--out` or remove the old view.
- Helpers shared across modules are public: `bench.runs.check_bundle_id`/`run_ids`,
  `scoring.concordance.parse_call`. Exception: `combine_reports._TRUTHLESS_SHORT_FILL` stays
  private and the file untouched, because `combine_reports.py` is hashed into
  `rescore.scoring_version` (any edit would mark all stored scores stale); the dependency is
  commented at the import in `bench/datasets.py`.
- `bench concordance` refuses `--long`/`--short` on the same dataset and a long bundle whose
  dataset has `read_type = short`.
- Library ordering caveat: bundles store samples sorted; `union_calls` and
  `short_vs_short` follow library order within a line. Output equals `compute()` when each
  line's libraries are sorted in the panel manifest. True for `panels/real_illumina`
  (checked read-only 2026-12-18; only the order of lines differs, which does not matter).
- `--relocate2` must be on the short bundle's dataset (same libraries, fair comparison).
  Calls rows labelled with another caller are refused, not silently dropped.
- Truthless bundles are checked by `bench check` (manifest, samples, calls checksums, no
  `scores/`), since `rescore` never reads them.

## Next steps
1. Task 5 is implemented (branch `feat/relocate2-legacy-import`). After merge (each step
   needs approval): register `real_illumina`, `bench run new
   2026-02-07-find-te-relocate2-real-illumina`, replace its run.md with the draft in
   `docs/run-records/`, then the mapping (dry run first).
2. Each needs the user's approval:
   - register `real_ont` and `real_illumina`;
   - save the `real_ont` L8 bundle (`relocate3-longread-l8`, 1fa4314) into run
     `2026-12-17-longread-l8`, and the `real_illumina` bundles (`relocate3-blat-bwaaln`
     2dcbaac; RelocaTE2 after Task 5);
   - run `bench concordance` on real data and compare with r3-longread's L8 concordance
     (RelocaTE3 PR #81, commit `b1f5db8`, `scripts/l8_concordance.py`); any difference is
     investigated;
   - merge `feat/truthless-bundles` into `main`.
3. Pruning the real_ont run dirs after the bundles exist needs separate approval.
