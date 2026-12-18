# Truthless Bundles and Stored-Call Concordance — Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (or executing-plans) to implement this plan task-by-task.

Date: 2026-12-18 (America/Los_Angeles). Branch `feat/truthless-bundles`, worktree
`../relocate-benchmark-truthless`, from `main` @ `5cdb973`.
Status: **plan only.** Writing it was approved by the user via the relocate-dev
orchestrator (2026-12-18). Implementation, saving any `real_ont` bundle, and every
step marked *needs approval* below are **not** approved.

**Goal:** Save runs on real data without truth (the 5 real ONT lines A119, A123, EG4,
HEG4, NB; the real Illumina libraries) as result bundles, and compute real-line
concordance (long vs short RelocaTE3 vs RelocaTE2, NB as negative control) from stored
calls instead of from run dirs, so those run dirs can be pruned later.

**Architecture:** A dataset registered with `truth = false` stores sample metadata
only. Its bundles hold calls, resources, time-v and native files, with no truth
checksums and no `scores/`. `rescore` and `check` skip scoring for them. A new
`bench concordance` command reads stored calls from bundles and reuses
`scoring/concordance.py`'s matching (`match_sets`, `union_calls`, `pair_row`), so
there is one concordance implementation.

**Tech stack:** Python 3.12 stdlib, unittest, pixi env `env/benchmark`, ruff. TDD for
every behavior (failing test, see it fail, implement, pass, commit). Refusals raise
`BenchError`.

**Fixed, not touched:** existing datasets and truth, scoring (`match_window = 10`,
`tsd-interval`, headline F1), `scoring/concordance.py` behavior and its outputs under
`reports/longread/concordance/`.

---

### Task 1: Register truthless datasets

`bench dataset-add` for a dataset with `truth = false`:
- reads samples from the panel manifest via `lib/panel.read_panel_manifest(panel_root,
  read_type)` (as `scoring/combine_reports.py --no-truth` does), keeping `sample` plus
  the `SAMPLE_META_FIELDS` present;
- writes `results/datasets/<d>/{dataset.json, samples.tsv}` with `"truth": false`,
  `"scoring": null`, no `truth/` and no `truth_index.tsv`;
- re-registering identical content is `unchanged`; a changed sample list or flipping
  `truth` is refused; `load_dataset` returns `truth = {}` and `truthless = True`.

Tests: register, idempotency, refusals, `load_dataset` shape; existing truth datasets
unchanged.

### Task 2: Manifest and save for truthless bundles

- Manifest gains optional top-level `"truthless": true`. `validate_manifest`: when
  truthless, `truth_sha256` must be `{}`; otherwise the current rule (keys equal
  samples). Existing bundles validate unchanged.
- `save_bundle` on a truthless dataset: sample list from the registered `samples.tsv`;
  skip the run-truth checksum checks; write calls, resources, time-v and native files
  exactly as for truth datasets (same tiers, keep-list and resource rules); write no
  `scores/`. Truth-specific refusals don't apply; all others do (incomplete run,
  replay/frozen at full tier, params per caller name, run record required in the CLI).

Tests: save happy path (no `scores/`, `truthless` set), missing sample refused, full
tier still needs resources/keep list, dry run writes nothing.

### Task 3: rescore, check, run show and prune with truthless bundles

- `rescore` / `rescore --check`: skip truthless bundles (report them as "no scores").
- `bench check`: a truthless bundle must have no `scores/` and must belong to a
  truthless dataset; native and time-v integrity are checked as for any bundle.
- `bench run show`: works for runs mixing truth and truthless bundles.
- `bench prune`: unchanged; it verifies calls and native files only. Add a test that a
  truthless bundle's sample dir prunes.

### Task 4: `bench concordance` from stored calls

`bench concordance --long <bundle-id> --short <bundle-id> [--relocate2 <bundle-id>]
--windows 10,100 --control NB [--out DIR]`:
- loads calls from the bundles' `calls/<sample>.tsv.gz` (checksums verified);
- maps short-read libraries to lines with `concordance.line_of_library`;
- computes pairs and control rows with `match_sets` / `union_calls` / `pair_row`;
- writes `pairs.tsv` and `control.tsv` atomically. Default `--out` is
  `results/runs/<run-id of the long bundle>/concordance/<long caller>/`, a derived
  view that can be regenerated. Inputs are recorded in a small `inputs.json` (bundle
  ids and sha256s).

**Equivalence test (golden):** on a fixture, the output equals running
`scoring/concordance.py`'s `compute()` over the same calls laid out as per-sample
report files. On real data (after the bundles exist, see Task 6), it must reproduce
r3-longread's L8 concordance tables (RelocaTE3 PR #81,
https://github.com/stajichlab/RelocaTE3/pull/81, branch `analysis/l8-concordance`, commit
`b1f5db8`, script `scripts/l8_concordance.py`, worktree `RelocaTE3-l8-concordance`; the
result TSVs are local and gitignored in that worktree) for the same inputs.
Any difference is investigated, not tolerated.

### Task 5: RelocaTE2 real-line calls as a bundle source — DONE (2026-12-18)

Done on `feat/relocate2-legacy-import`: `bench import-legacy` entries with `calls_template`
(and `caller_config_file`), via a calls source in `save_bundle` (`RunDirCalls` /
`TemplateCalls`); `bench prune` skips these bundles. Mapping
`config/legacy_import_relocate2_real_illumina.toml` (tier legacy, version 2.0.1). Scratch
import: 22 libraries, 8,699 calls, byte-identical to `normalize.py`, bundle 189 KiB. The
files date from 2026-02-07/10 and 2026-10-19, not 2025-11-01; user decision 2026-12-18:
run_date 2026-02-07, run `2026-02-07-find-te-relocate2-real-illumina` (draft run.md in
`docs/run-records/`). Details: `docs/2026-12-18-truthless-bundles.md`.

`[concordance].relocate2_calls` reads RelocaTE2 results in place from
`pop2_and_pop3_analysis/find_TE/relocate2_raw_mping_results_trim_new/{library}/...`,
outside this repo and not produced by the benchmark pipeline. For stored-call
concordance they need to become a bundle: `real_illumina/relocate2/<version>` at tier
`legacy`, imported through `bench import-legacy` with an explicit mapping. The adapter
is `relocate2` normalization of each library's characTErized TXT.

This needs a small importer extension: a mapping entry with `calls_template` instead
of a run dir; calls normalized with `lib/calls.parse_characterized_txt`; resources
absent (legacy tier); native file = the characTErized TXT. Tests with a fixture.

**Decision needed from the user before Task 5:** the RelocaTE2 version and provenance
for those find_TE runs. They predate this repo; the tier is `legacy` unless provenance
is recorded.

### Task 6: Docs and verification (no data writes)

- `docs/leaderboard.md`: truthless datasets, bundles, `bench concordance`.
- Progress note `docs/2026-12-18-truthless-bundles.md`.
- Full suite, ruff, `bench check`, `bench rescore --check`, golden tests.

---

## After implementation (each step needs approval)

1. Register `real_ont` and `real_illumina` (truthless) — needs approval (new datasets).
2. Save `real_ont/relocate3-longread-l8/1fa4314` into run record
   `2026-12-17-longread-l8` (`--version 1fa4314 --clean --caller-git-rev 1fa4314d…
   --run-date 2026-12-17`) — needs approval.
3. Save `real_illumina/relocate3-blat-bwaaln/2dcbaac` (short-read side) and, after the
   Task 5 decision, `real_illumina/relocate2/<version>` — needs approval, with
   provenance from r3-longread (clean state and job ids for the 2dcbaac runs are
   unknown; r3-longread says the checkout is clean today and the job ids are not
   recorded, so these may be saved `--dirty` or at tier `legacy` unless the user decides
   otherwise).
4. `bench concordance` for L8 vs short-read vs RelocaTE2 and the comparison with
   r3-longread's tables.
5. Pruning the run dirs (real_ont L8, ~hours of ONT data) — needs approval
   (merge/push/prune/delete are confirmed with the user directly).

## Estimated size

Tasks 1-4 and 6: about one day of agent work with reviews. Task 5 depends on the
provenance decision.
