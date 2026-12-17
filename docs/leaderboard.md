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
├── runs/<YYYY-MM-DD-slug>/          one run record per benchmark run
│   ├── run.md                     why this run, how it differs, what it should determine, notes
│   └── run.toml                   id, title, created, configs, slurm_jobs, bundles, prunes
└── bundles/<dataset>/<caller>/<version>/
    ├── manifest.json              ids, tier, dirty, git revs, checksums, provenance
    ├── calls/<sample>.tsv.gz      normalized calls (input to scoring)
    ├── resources.tsv              wall time / RSS rows (when available)
    ├── resources/time-v/<sample>.txt.gz   raw `time -v` output (when available)
    ├── native/<sample>/<path>.gz  caller's native final tables + logs (keep list)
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

### Run records (before saving)

Every bundle belongs to exactly one run record. Create the record before the run, and say why
the run exists before any results are saved into it:

```bash
bench run new 2026-12-20-example --title "RelocaTE3 <rev> vs RelocaTE2 on mping"
$EDITOR results/runs/2026-12-20-example/run.md     # fill in "Why this run" (remove the TODO line)
bench run add-job 2026-12-20-example 1234567 --note "mping array"   # per SLURM job; rerun-safe
bench run show 2026-12-20-example                  # purpose + one row per bundle
bench check                                        # every bundle in exactly one run record
```

- The id is `YYYY-MM-DD-slug` (lowercase letters, digits, `-`).
- `bench save` refuses while `run.md` still holds the
  `<!-- TODO: describe why this run exists -->` line, or "Why this run" is empty.
- Caller versions, parameters and datasets are not written into the record: `bench run show`
  derives them from the listed bundles' manifests (dataset, caller, version, tier, dirty,
  params = first 12 characters of `params_sha256`, samples, run_date).
- `bench run link <id> <dataset>/<caller>/<version>... [--config PATH]` lists bundles that
  were saved before run records existed (the 18 checkpoint bundles). The bundles are not
  modified. A bundle that is listed in another run, or whose manifest has another `run_id`,
  is refused.
- `bench check` fails when a bundle is in no run record or in more than one, when a run lists
  a bundle that does not exist, or when a bundle's `run_id` names another run. Bundles saved
  before run records (no `run_id`) pass if they are listed exactly once. It also fails when a bundle's
  `native/` files do not match `native_sha256`, or are not listed there (see Keep list).
- Every change to `run.toml` (`save --run`, `run add-job`, `run link`, `prune --yes`)
  holds the run's lock file `results/runs/<id>/.run.lock` (created exclusively; it records
  pid, host and time) from reading to writing, so concurrent saves into one run do not lose
  listings. `prune --yes` holds it for its whole run, including deletion, which can take
  many minutes. A command waits up to 30 s for another writer, then stops with an error
  naming the lock. If no bench command is still running for that run, the lock is stale
  (a killed process): remove it with `rm results/runs/<id>/.run.lock`. A process removes
  the lock only while it still holds that process's own line. Otherwise it leaves the lock
  and warns.
- `run.toml` `slurm_jobs` entries must be tables `{id = "<digits or digits_digits>",
  note = "..."}`. `bench check` and `bench prune` refuse anything else (a bare `"1234"`
  would otherwise escape prune's SLURM check). The new `run.toml` is written to a unique
  temporary file, fsynced, checked to parse back to the same content, then renamed into
  place.
- `save --run` checks that the run and every other run record are readable, and that no
  other run lists the bundle, before writing the bundle. If listing it still fails after
  the bundle is written, the error gives the repair command
  (`bench run link <id> <bundle> --config <config>`).

### Save a finished run

```bash
bench save --run 2026-12-20-example --dataset mping --caller relocate3-bwa-bwa --dry-run   # validate + score, write nothing
bench save --run 2026-12-20-example --dataset mping --caller relocate3-bwa-bwa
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
  bench save --run 2026-12-20-example --dataset mping --caller relocate2 --version 2.0.1 --clean   # source unmodified
  bench save --run 2026-12-20-example --dataset mping --caller relocate2 --version 2.0.1 --dirty   # adds -dirty to the version
  bench save --run 2026-12-20-example --dataset mping --caller relocate2 --version 2.0.1 --tier dev   # dev/legacy: defaults to clean
  ```
- **Tiers:**
  - `full`: leaderboard. Every sample has resource rows, or a recorded exception.
  - `dev`: accuracy only, for example replay runs; resources are not compared.
  - `legacy`: older runs imported without exact provenance (unknown caller revision or
    source state). For previews only, never for releases.

  The five RelocaTE3 checkpoint aligner variants (`relocate3-*` at `213a0df`) are `full`,
  not `legacy`: their caller source is pinned file by file in
  `config/checkpoint-213a0df.source.json` and checked by `verify_source.py` before each
  task.

  Replay and frozen runs re-use earlier results, so they can only be saved with
  `--tier dev`. A caller is a replay run when its config has `replay_manifest`, and frozen
  when its adapter is `frozen` (the pipeline's rule: `adapter_type`, else the name of the
  `adapter` directory, default `callers/<caller>`), or when a recorded `mode` is not `run`.
- **Run:** `--run <id>` is required. The manifest gets a top-level `run_id`; after the bundle
  is in place, its id and the `--config` path are added to the run's `run.toml`. `--dry-run`
  links nothing.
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
  Omitted keys count as the adapter's default (from its `run.sh`, adapter chosen as the
  pipeline does: `adapter_type`, else the adapter directory name), so leaving out a default
  is not a different parameter set: relocate3 and the checkpoint adapter `tsd = "..."`,
  `require_both_junctions = 1`; relocate2 `aligner = "blat"`, `size = 250`, `mismatch = 2`;
  relocate3-longread `consensus_engine = "abpoa"`, `min_depth = ""`, `family_map = ""`.
  The RelocaTE3 aligners have no default here: an omitted aligner falls back to
  `RT3_ALIGNER` from the submitting shell, which the config does not determine.
- **Scoring:** a bundle is always scored with the dataset's registered scoring. If the
  config's `[scoring]` differs (a missing `coordinate_policy` counts as `legacy`, as in the
  pipeline), the save still succeeds and prints `WARNING: the config's [scoring] differs …`:
  the run's own pipeline report used other scoring rules than the bundle.

### Keep list (native outputs + logs)

`bench prune` later deletes a sample's run dir (BAMs, `raw/`: ~24-35 GB/sample), so
`bench save` first copies the caller's small native outputs into the bundle. Calls can then
be re-normalized without rerunning the caller.

- **Keep list:** `callers/<adapter>/keep.txt`, one glob per line relative to the sample run
  dir (`runs/.../<dataset>/<caller>/<sample>/`). The adapter dir is the caller config's
  `adapter` (default `callers/<caller>`), read from this repository, **not** from
  `--source-root`. A missing keep list is refused at `--tier full` (warning at other tiers).
- **Glob syntax** (Python `pathlib` glob, matched per sample):
  - A line starting with `#` is a comment. After whitespace, ` # …` is an inline comment.
    A `#` with no whitespace before it is part of the glob.
  - A leading `?` marks the glob optional (`?relocate2.driver.log`).
  - `*` matches any characters within one path component, including a leading dot (it
    matches dotfiles). `?` inside a glob matches one character. `[abc]` is a character
    class, so a literal `[` must be written `[[]`.
  - Refused: absolute globs, `..`, a line naming the run dir itself (`.` or `./`), and
    recursive `**`.

  | adapter | keeps |
  |---|---|
  | `relocate2` | `raw/repeat/results/ALL.all_nonref_insert.{characTErized.txt,characTErized.gff,txt}`, `?relocate2.driver.log` (optional) |
  | `relocate3`, `relocate3-checkpoint-213a0df` | `raw/results/*.all_nonref_insert.{characTErized.txt,characTErized.gff,txt}`, `raw/results/*.all_nonref_supporting.txt` |
| `relocate3-replay` | as `relocate3`, plus `replay_source.txt` (read by `callers/relocate3/run.sh` when the sample is rerun) |
  | `relocate3-longread` | `raw/results/ALL.*.all_nonref_insert.characTErized.*`, `provenance.txt`; optional `?raw/results/timing.tsv`, `?raw/results/ALL.*.ref_absence.txt` |
  | `frozen` | `frozen_source.tsv` (the source calls path; the adapter copies calls only) |

- **Stored as** `native/<sample>/<path>.gz` (deterministic gzip). The sha256 of each file's
  uncompressed content is in `provenance.native_sha256` = `{sample: {path: sha256}}`. That
  key is absent when the adapter has no keep list (only possible below `full`), and
  `{sample: {}}` for a keep list with no globs.
- **Only regular files:** symlinks are skipped and symlinked directories are never followed.
  A glob that is absolute or contains `..` is refused. Each file is capped at 50 MB (refused
  above that: fix the keep list).
- **A glob matching nothing** for a sample is refused at `--tier full` (the error lists each
  sample and glob) and a warning at `dev` / `legacy`. An optional (`?`) glob matching nothing
  is only a warning at every tier: the checkpoint-213a0df RelocaTE2 runs have no
  `relocate2.driver.log` (the run dirs predate it), so they warn.
- **`provenance.native_keep`** records what the keep list was when saved:
  `{keep_list: "callers/<adapter>/keep.txt", sha256: <of keep.txt>, globs: [as written,
  "?"-prefixed if optional], unmatched: {sample: [globs that matched nothing; optional ones
  keep their "?"]}}`. Bundles saved before this have no `native_keep`.
- **`time -v`:** `reports/.../resources/<caller>/<sample>.time-v.txt` is copied to
  `resources/time-v/<sample>.txt.gz` when present. Its sha256 (uncompressed) goes in
  `provenance.time_v_sha256` = `{sample: sha256}`, which is `{}` when there are none.
- **Integrity:** `bench check` (and `bench prune`) decompress every
  `native/<sample>/<path>.gz` and `resources/time-v/<sample>.txt.gz`. Each sha256 must
  equal its `native_sha256` / `time_v_sha256` entry. A file in either directory with no
  manifest entry is an error. Bundles without these keys (the 18 imported ones) pass.
- `--dry-run` makes the same checks and writes nothing. Bundles saved before the keep list
  (the 18 checkpoint bundles) have no `native/`; they stay valid.

### Prune a run's intermediates (`bench prune`)

A sample run dir holds ~24-35 GB of intermediates (BAMs, `raw/`). Once a run's bundles are
saved, `bench prune` deletes them. It checks every sample of every bundle listed in the
run's `run.toml`, and prunes a sample only if all checks pass. Otherwise it skips that
sample and prints the reason. A sample is never pruned in part.

**Always dry run first.** Without `--yes` nothing changes (not even `run.toml`):

```bash
bench prune --run 2026-12-20-example --source-root ../relocate-benchmark          # dry run
bench prune --run 2026-12-20-example --source-root ../relocate-benchmark --yes    # delete
```

The dry run prints one line per sample (`would prune … would free 31.2 GiB (412 files)`,
`skip …: <reason>` or `already pruned …`) and a total. It takes no lock.

**`--source-root` must be the checkout the bundle was saved from.** It must match the
bundle's `provenance.source_root` after resolving symlinks. Otherwise the whole bundle is
skipped: `saved from source root X; pass --source-root X`. Protected roots are resolved
against it, so a broader root (a parent directory, or `/`) cannot bypass them. Bundles
with a relative or missing `source_root`/`work_dir` (the 18 imported ones) are always
skipped.

**Exit code:** 0 when every sample was (or would be) pruned or was already pruned. 2 when
any sample was skipped or failed. 1 for a refusal before anything happens: running SLURM
jobs, a malformed `run.toml`, a missing protected-runs config, or a held lock.

Checks for each sample (run dir = the bundle's `provenance.work_dir/<sample>`):

- The bundle's manifest is valid, and its stored `calls/<sample>.tsv.gz` matches
  `calls_sha256`. Its `native/` files all pass the integrity check above. If any fails,
  every sample of that bundle is skipped.
- `work_dir` is absolute. The run dir is a real directory with no symlinked path component.
  It lies strictly inside `realpath(--source-root)`, and it is neither inside nor around a
  protected root.
- A run dir listed by two bundles is checked once, for the first bundle in `run.toml`. The
  later one is skipped: `already covered by <bundle id>`.
- An error reading the run dir (e.g. a permission error) skips the sample with the reason.
- `calls.normalized.tsv` is a regular file whose sha256 equals the bundle's
  `calls_sha256[sample]`.
- Every file in the bundle's `native_sha256[sample]` exists in the bundle and in the run
  dir, and both copies have that sha256. A native output whose kept copy differs is never
  deleted. A bundle without `native_sha256` (saved without a keep list, such as the 18
  imported checkpoint bundles) is skipped unless you pass `--allow-calls-only`.
- When the bundle was saved, no required (non-`?`) keep glob may have been unmatched for
  this sample (`native_keep.unmatched`). This can only happen below full tier. Otherwise
  the sample is skipped unless you pass `--allow-incomplete-keep`.
- **SLURM:** if `squeue` exists, prune refuses while any job in `run.toml` `slurm_jobs` is
  still queued or running (`squeue -h -j <ids> -o %i`). Purged job ids ("Invalid job id
  specified") count as finished. Any other `squeue` failure, or a timeout (120 s), refuses.
  Without `squeue`, you must pass `--no-slurm-check`.

**Protected runs:** `config/protected_runs.toml` lists run roots, relative to
`--source-root`, that prune never deletes from. One default entry is
`runs/checkpoint-213a0df`, which the dev replay tier
(`config/replay/checkpoint-213a0df.json`) and the frozen RelocaTE2 baseline read. Prune
refuses to run if this file is missing. The default also protects
`runs/checkpoint-213a0df-r2-recovery`, which holds the RelocaTE2 recovery runs and, under
`original-results/`, the original pre-recovery RelocaTE2 outputs.

**What is deleted:** everything in the sample dir except these top-level files:
`calls.normalized.tsv`, `.run_complete`, `caller_version.json`, `provenance.txt`,
`replay_source.txt`, `frozen_source.tsv` and `PRUNED.json`. Keeping `.run_complete` lets the pipeline's skip logic still work. Symlinks
are unlinked and never followed, so their targets are untouched. Directories are removed
bottom-up.

**Records:**

- Each pruned sample gets a `PRUNED.json` (date, run, bundle, sample, `bytes_freed`,
  `apparent_bytes`, `files_removed`). A rerun reports the sample as `already pruned` and
  leaves it alone.
- `bytes_freed` counts only files with no other hard link (`st_nlink == 1`), so it is a
  lower bound. `apparent_bytes` counts every size. Output shows `(apparent …)` when the two
  differ.
- `--yes` appends `{date, samples, bytes_freed, files_removed}` to `run.toml` `prunes`,
  under the run lock. `samples` lists `<bundle id>/<sample>`. If any sample failed, the
  entry also has `failed = [{sample, reason}]`.

If a deletion fails part way, that sample gets no `PRUNED.json`. The output marks it
`FAILED`, `run.toml` records it, and prune exits 2, so you can inspect it by hand.

**Do not resubmit pipeline tasks over a pruned run dir.** This is unsupported: the
`.run_complete` skip logic is not enough on its own. For example, RelocaTE2's `run.sh`
runs `validate.py` on complete dirs, and that needs files prune deleted. `PRUNED.json`
marks a pruned dir. To rerun a pruned sample, move the dir aside first and rerun from
scratch.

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

The mapping names its run record at the top (`run = "<id>"`, required). The record must
exist with "Why this run" filled in. New bundles get that `run_id` and are listed in its
`run.toml`; bundles that already exist are skipped, and if the run does not list them yet the
import prints the `bench run link` command to run.

The mapping is the explicit, reviewed statement for each run (see the header of
`config/legacy_import.toml`). Existing bundles are skipped, so reruns are safe. `--dry-run`
validates against a temporary copy of `results/datasets` and writes nothing. Full-tier entries
must state `dirty = true/false`.

## Reading runs from the main checkout (`--source-root`)

Run data is gitignored: `runs/`, `truth/*/` and `reports/**/resources/`. In a worktree it
exists only in the main checkout. Point the source at the main checkout and write `results/`
in the worktree. The source is only read:

```bash
bench save --run 2026-12-20-example --source-root ../relocate-benchmark --dataset mping --caller relocate2 ...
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
| `no run record <id> …` | Create it: `bench run new <id> --title "…"`. |
| `run <id>: fill in "Why this run" …` | Write why the run exists in `run.md` and delete the TODO line. |
| `<bundle> is already listed in run …` / `… has run_id …` | A bundle belongs to one run. Link it to that run only. |
| `provenance keys are reserved: …` | The provenance key name is used internally. Rename it. |
| `STALE <bundle>` (rescore `--check`) | The scoring code changed. Run `bench rescore` and commit `scores/`. |
