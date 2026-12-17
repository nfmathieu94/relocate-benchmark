# Result bundles (`bench`)

Every finished benchmark run is saved as an immutable, re-scorable **bundle** under
`results/`. Scores are always recomputed from the stored calls with the repository's one
scoring implementation (`scoring/score_calls.py` + `scoring/combine_reports.py`).

All commands run from the repository root through the frozen env:

```bash
alias bench='pixi run --manifest-path env/benchmark/pixi.toml bench'   # task cds to repo root
bench --help
```

- **Global options go before the subcommand:** `bench --results-root R save …`, not
  `bench save --results-root R …`.
- **Relative paths resolve from the repository root**, because the pixi task `cd`s there
  first. This applies to `--results-root`, `--source-root`, `--config` and `--mapping`, so
  `--source-root ../relocate-benchmark` means the sibling of the repository root, whatever
  directory you ran `pixi run` from.

## Layout

```
results/
├── datasets/<dataset>/            registered once per dataset (truth + fixed scoring)
│   ├── dataset.json               label, te_name, read_type, scoring {match_window, coordinate_policy}
│   ├── samples.tsv
│   ├── truth_index.tsv            sample -> truth sha256
│   └── truth/<sha256-prefix>.tsv.gz   deduplicated truth tables
└── bundles/<dataset>/<caller>/<version>/
    ├── manifest.json              ids, tier, dirty, git revs, checksums, provenance
    ├── calls/<sample>.tsv.gz      normalized calls (input to scoring)
    ├── resources.tsv              wall time / RSS rows (when available)
    └── scores/                    derived: correctness.tsv, precision.tsv, scoring.json
```

Rule: `results/bundles/**` is append-only. Nothing is ever overwritten, except `scores/`,
which only `bench rescore` rewrites. A dataset's scoring parameters are fixed when it is
registered. Re-registering with different truth or scoring is refused.

## Commands

### Register a dataset (once)

```bash
bench dataset-add --dataset mping --config config/benchmark.toml
```

Reads `truth/<dataset>/` and the config's `[scoring]`. Both `match_window` and
`coordinate_policy` are required: registration fixes them for good, so the policy is never
defaulted. `config/benchmark.toml` states `match_window = 10`, `coordinate_policy =
"tsd-interval"`, the same as the registered datasets. Rerun-safe: the same content prints
`unchanged`.

### Save a finished run

```bash
bench save --dataset mping --caller relocate3-bwa-bwa --dry-run   # validate + score, write nothing
bench save --dataset mping --caller relocate3-bwa-bwa
```

- **Version:** taken from `reports/.../resources/<caller>/<sample>.caller_version.json`.
  The array job writes this file for each task. If no version was recorded, pass `--version`.
  A rerun task whose sample is already complete (`.run_complete`) keeps the existing record,
  or writes none: it is never relabelled with the version checked out at rerun time.
- **Clean or dirty (changed workflow):** a full-tier save needs an explicit decision about
  whether the caller source was modified. The decision comes from the recorded `dirty` key
  when git was checked. If nothing was recorded, or the record has no `dirty` key (the
  version came from the config or is unknown), you must pass it yourself:
  ```bash
  bench save --dataset mping --caller relocate2 --version 2.0.1 --clean   # source unmodified
  bench save --dataset mping --caller relocate2 --version 2.0.1 --dirty   # adds -dirty to the version
  bench save --dataset mping --caller relocate2 --version 2.0.1 --tier dev   # dev/legacy: defaults to clean
  ```
- **Tiers:**
  - `full`: leaderboard. Every sample has resource rows, or a recorded exception.
  - `dev`: accuracy only, for example replay runs; resources are not compared.
  - `legacy`: older runs imported without exact provenance (unknown caller revision or
    source state). For previews only, never for releases.

  The five RelocaTE3 checkpoint aligner variants (`relocate3-*` at `213a0df`) are `full`,
  not `legacy`: their caller source is pinned file by file in
  `config/checkpoint-213a0df.source.json` and checked by `verify_source.py` before each task. Replay and frozen runs (caller config has `replay_manifest`, adapter
  `callers/frozen`, or the recorded `mode` is not `run`) re-use earlier results, so they can
  only be saved with `--tier dev`.
- `--notes "..."` is stored in the manifest.
- `--caller-git-rev REV` records the caller's git revision when nothing recorded it. It must
  agree with a recorded one.
- `--clean` / `--dirty` must agree with a recorded git `dirty` state, if there is one.
- **Run date:** `run_date` (YYYY-MM-DD) is the UTC date of the earliest `recorded_at` in the
  samples' `caller_version.json`. When no record has one, pass `--run-date YYYY-MM-DD`
  (legacy import: `run_date = "…"` in the mapping entry); otherwise it is left out.
- **Provenance:** `source_config` (the config path), `source_root` and `work_dir` (absolute,
  resolved), and `benchmark_dirty` (tracked files of this repository modified at save time,
  from `git status --porcelain --untracked-files=no`; `null` if git failed).
- **One parameter set per caller name:** the caller's parameters are its config block minus
  `enabled`, `repo`, `label`, `adapter`, `adapter_type`, `version`. Their sha256 (canonical
  JSON) is stored as `provenance.params_sha256`. A save is refused if any existing bundle of
  the same caller name (any dataset or version) has different parameters: give each parameter
  set its own caller name (for example `relocate3-blat-bwa-mm3`).
- **Scoring:** a bundle is always scored with the dataset's registered scoring. If the
  config's `[scoring]` differs (a missing `coordinate_policy` counts as `legacy`, as in the
  pipeline), the save still succeeds and prints `WARNING: the config's [scoring] differs …`:
  the run's own pipeline report used other scoring rules than the bundle.

### Rescore / check

```bash
bench rescore --check   # exit 1 and list STALE bundles if stored scores differ; writes nothing
bench rescore           # rewrite scores/ for every bundle (after a scoring code change)
```

Run `--check` in CI and after any change to `scoring/`.

### Import runs that predate `bench save`

```bash
bench import-legacy --mapping config/legacy_import.toml --source-root ../relocate-benchmark --dry-run
bench import-legacy --mapping config/legacy_import.toml --source-root ../relocate-benchmark
```

The mapping is the explicit, reviewed statement for each run (see the header of
`config/legacy_import.toml`). Existing bundles are skipped, so reruns are safe. `--dry-run`
validates against a temporary copy of `results/datasets` and writes nothing. Full-tier entries
must state `dirty = true/false`.

## Reading runs from the main checkout (`--source-root`)

Run data is gitignored: `runs/`, `truth/*/` and `reports/**/resources/`. In a worktree it
exists only in the main checkout. Point the source at the main checkout and write `results/`
in the worktree. The source is only read:

```bash
bench save --source-root ../relocate-benchmark --dataset mping --caller relocate2 ...
```

A relative `--source-root` is resolved from the repository root, because the pixi task
`cd`s there.

## Samples without resource rows (`missing_resources`)

A full-tier bundle needs a resource row for every sample, unless that sample is listed as a
recorded exception with a reason. This is currently supported for legacy import only, with
one table per dataset:

```toml
[[bundle]]
# ... config, datasets, callers, version, tier = "full", dirty = false ...

[bundle.missing_resources.mping]
cov30x_rep2 = "recovered run (Oct 2026); partial rerun timing deliberately excluded, see docs/2026-10-16-r2-recovery-setup.md"
```

The exceptions are stored in `manifest.json` under `provenance.missing_resources`.
A listed sample that does have resource rows is refused (`stale exception`).
A missing sample that is not listed is still refused.

## Refusals and what to do

All refusals print `ERROR: ...` and exit 1. Nothing is written.

| Message (start) | Meaning / fix |
|---|---|
| `bundle already exists: …` | Bundles are immutable. Bump the version, or leave it as is. |
| `incomplete run: no calls.normalized.tsv …` | Not every sample finished. Rerun the missing tasks first. |
| `truth for <s> … differs from registered dataset` | The truth was regenerated after registration. Investigate. Do not re-register over it. |
| `dataset '<d>' is not registered` | Run `bench dataset-add` first. |
| `dataset … is registered with scoring …` / `… a different …` | Registered truth and scoring are fixed. A change needs a new dataset name. |
| `config [scoring] has no coordinate_policy` | State `coordinate_policy` (`legacy` or `tsd-interval`) in the config before registering. |
| `no caller version was recorded for this run; pass --version` | Pass `--version`. |
| `no caller_version.json recorded …; pass --clean or --dirty …` | Decide clean or dirty explicitly, or use `--tier dev`. |
| `recorded caller_version.json did not check git …` | Same: pass `--clean` or `--dirty`, or use `--tier dev`. |
| `--version X conflicts with recorded version Y` | The run used Y. Save it as Y. |
| `samples were run with different caller versions` | Rerun those samples with one version. |
| `version '…-dirty' … marked clean` | Drop the suffix, or mark the run `--dirty`. |
| `full tier needs resource rows; missing for: …` | Recover the timing rows, use `--tier dev`, or (legacy import) record a `missing_resources` exception. |
| `… replay/frozen runs measure replays or copies; save with --tier dev` | The run re-used cached or copied results; its timings and calls are not a real run. Use `--tier dev`. |
| `--clean/--dirty contradicts the recorded git state …` | The run recorded the opposite. Drop the flag; the record wins. |
| `run_date … conflicts with the recorded run date …` | The record states when it ran. Drop `--run-date`, or fix it. |
| `stale exception: <s> has resources` | Remove `<s>` from `missing_resources`. |
| `caller name X was saved with different parameters (…)` | Another bundle of this caller name used other parameters. Use a new caller name for this parameter set. |
| `provenance keys are reserved: …` | The provenance key name is used internally. Rename it. |
| `STALE <bundle>` (rescore `--check`) | The scoring code changed. Run `bench rescore` and commit `scores/`. |
