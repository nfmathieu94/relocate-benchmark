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
│   ├── dataset.json               label, te_name, read_type, truth, scoring {match_window, coordinate_policy}
│   ├── samples.tsv
│   ├── truth_index.tsv            sample -> truth sha256      (truth datasets only)
│   └── truth/<sha256-prefix>.tsv.gz   deduplicated truth tables (truth datasets only)
├── runs/<YYYY-MM-DD-slug>/          one run record per benchmark run
│   ├── run.md                     why this run, how it differs, what it should determine, notes
│   ├── run.toml                   id, title, created, configs, slurm_jobs, bundles, prunes
│   └── concordance/<long caller>/ derived: bench concordance (pairs, control, inputs.json)
└── bundles/<dataset>/<caller>/<version>/
    ├── manifest.json              ids, tier, dirty, git revs, checksums, provenance
    ├── calls/<sample>.tsv.gz      normalized calls (input to scoring)
    ├── resources.tsv              wall time / RSS rows (when available)
    ├── resources/time-v/<sample>.txt.gz   raw `time -v` output (when available)
    ├── native/<sample>/<path>.gz  caller's native final tables + logs (keep list)
    └── scores/                    derived: correctness.tsv, precision.tsv, scoring.json
        └── locus/                 same three files at the 100 bp locus window
                                   (no scores/ at all for truthless bundles)
```

**Two matching windows.** `scores/` holds the **primary** scores, at the dataset's
registered `match_window` (10 bp): the headline metric, used for ranking. `scores/locus/`
holds the same files at `LOCUS_WINDOW_BP = 100` (`bench/rescore.py`): a locus-level view
for callers whose breakpoints are coarse. Only the distance differs; the coordinate
policy, one-to-one matching and TE-family rule are the same. `locus/scoring.json` records
`match_window: 100`, `primary_match_window` and `role: "locus"`. The value was fixed on
2026-12-19, before any new competitor caller ran. Adjacent true insertions are at least
676 bp apart in every registered truth dataset, so one call is never within 100 bp of two
true insertions. 100 bp is also under one short-read length, and `bench concordance` uses
the same wide window. Changing `LOCUS_WINDOW_BP` changes every bundle's locus scores (a
`bench rescore`); the primary scores are unaffected.

A **truthless** dataset (`truth = false` in the config: real reads, nothing to score
against) has `"truth": false`, `"scoring": null`, `samples.tsv` and no truth files; its
bundles have `"truthless": true`, empty `truth_sha256` and no `scores/`. Real-line
call sets are compared with each other instead (`bench concordance`).

Rule: `results/bundles/**` is append-only. Nothing is ever overwritten, except `scores/`,
which only `bench rescore` rewrites. A dataset's scoring parameters are fixed when it is
registered. Re-registering with different truth or scoring is refused.

## Run lifecycle (command-first)

Steps 1-5 for every benchmark run. `<id>` = `YYYY-MM-DD-slug` (lowercase letters, digits, `-`).

```bash
# 1. Create the run record, then say why the run exists.
bench run new <id> --title "RelocaTE3 <rev> vs RelocaTE2 on mping"
$EDITOR results/runs/<id>/run.md        # fill "Why this run"; delete the TODO line

# 2. Submit the SLURM array(s) (see the repository's pipeline docs), then list each job.
bench run add-job <id> 1234567 --note "mping array"      # rerun-safe

# 3. Save each caller x dataset as a bundle (dry run first).
bench save --run <id> --dataset mping --caller relocate3-bwa-bwa --source-root ../relocate-benchmark --dry-run
bench save --run <id> --dataset mping --caller relocate3-bwa-bwa --source-root ../relocate-benchmark

# 4. Review and validate.
bench run show <id>      # purpose + one row per bundle
bench check              # every bundle in exactly one run record; native/ files intact
bench rescore --check    # 0 stale

# 5. Free disk: dry run, read it, then delete.
bench prune --run <id> --source-root ../relocate-benchmark
bench prune --run <id> --source-root ../relocate-benchmark --yes
```

### Disk context

On 2026-12-17 `/bigdata` was 97% full. One sample's intermediates (BAMs, `raw/`) take
~24-35 GB; the checkpoint ricetelib run alone is 565 GB. Save, then prune, as soon as a run
is finished.

### Register a dataset (once)

```bash
bench dataset-add --dataset mping --config config/benchmark.toml
```

Reads `truth/<dataset>/` and the config's `[scoring]`. `match_window` and `coordinate_policy`
are both required and fixed at registration (never defaulted). `config/benchmark.toml` uses
`match_window = 10`, `coordinate_policy = "tsd-interval"`. Rerun-safe (`unchanged`).

**Truthless datasets** (`truth = false`, real reads: e.g. `real_ont`, `real_illumina` in
`config/benchmark.longread.toml`) register sample metadata only: `samples.tsv` from the
panel manifest (`<source-root>/<panel_root>` when `panel_root` is relative, read as
`combine_reports.py --no-truth` does) and `dataset.json` with `"truth": false`,
`"scoring": null` and the panel manifest's resolved path and sha256 as provenance
(`source_panel_manifest*`, not compared on re-registration); no `truth/`, no
`truth_index.tsv`, no `[scoring]` needed. Short-read rows get `read_type = short`,
`platform = illumina` unless stated, as in the pipeline's truthless `samples.tsv`. A changed
sample list or a flipped `truth` flag is refused.

```bash
bench dataset-add --dataset real_ont --config config/benchmark.longread.toml \
  --source-root ../relocate-benchmark
```

Their bundles (`bench save`, same flags, `--run` required) hold calls, resources, time -v
and keep-list files under the same tier rules, with manifest `"truthless": true`, empty
`truth_sha256` and no `scores/`. `bench rescore` skips them (`no scores (truthless
dataset) <bundle>`); `bench check` validates them instead (manifest, calls checksums, no
`scores/`, dataset is truthless, samples equal the registered dataset's; corrupt or
symlinked stored files are reported). `bench prune` treats them like any bundle (it checks
calls and native files only).

```bash
bench run new 2026-12-17-longread-l8 --title "..."       # or an existing run record
bench save --run 2026-12-17-longread-l8 --dataset real_ont --caller relocate3-longread-l8 \
  --config config/benchmark.longread.toml --source-root ../relocate-benchmark --dry-run
```

### Run records

Every bundle belongs to exactly one run record.

- `bench save` refuses while `run.md` still holds the
  `<!-- TODO: describe why this run exists -->` line, or "Why this run" is empty.
- Caller versions, parameters and datasets are not written into the record: `bench run show`
  derives them from the bundles' manifests (dataset, caller, version, tier, dirty,
  params = first 12 characters of `params_sha256`, samples, run_date).
- `bench run link <id> <dataset>/<caller>/<version>... [--config PATH]` lists bundles saved
  before run records existed (the 18 checkpoint bundles). Bundles are not modified. A bundle
  listed in another run, or whose manifest has another `run_id`, is refused.
- `bench check` fails when a bundle is in no run record or in more than one, when a run lists
  a missing bundle, when a bundle's `run_id` names another run, or when `native/` files do not
  match `native_sha256` or are not listed there. Bundles without `run_id` pass if listed once.
- Every change to `run.toml` (`save --run`, `run add-job`, `run link`, `prune --yes`) holds
  `results/runs/<id>/.run.lock` (created exclusively; records pid, host, time). `prune --yes`
  holds it for the whole run, including deletion. A command waits up to 30 s, then stops
  naming the lock. If no bench command is still running for that run, the lock is stale:
  `rm results/runs/<id>/.run.lock`. A process removes the lock only if it still holds its own
  line.
- `created` may be hand-written as an unquoted TOML date/time; it is read as its ISO string.
  Any other unquoted date/time value in `run.toml` is refused (quote it).
- `slurm_jobs` entries must be tables `{id = "<digits or digits_digits>", note = "..."}`;
  `bench check` and `bench prune` refuse anything else (a bare `"1234"` would escape prune's
  SLURM check). `run.toml` is written to a temp file, fsynced, re-parsed, then renamed.
- `save --run` first checks that every run record is readable and no other run lists the
  bundle. If listing fails after the bundle is written, the error gives the repair command
  (`bench run link <id> <bundle> --config <config>`).

### Save a finished run (`bench save`)

`--run <id>` is required. The manifest gets a top-level `run_id`; afterwards the bundle id
and the `--config` path are added to `run.toml`. `--dry-run` validates and scores in a
temporary directory (a truthless dataset: validates only), and writes or links nothing.

- **Version:** from `reports/.../resources/<caller>/<sample>.caller_version.json` (written by
  each array task). If none was recorded, pass `--version`. A rerun of an already complete
  sample (`.run_complete`) keeps the existing record; it is never relabelled.
- **Clean or dirty:** a full-tier save needs an explicit decision on whether the caller source
  was modified. It comes from the recorded `dirty` key when git was checked. Otherwise pass it:
  ```bash
  bench save --run <id> --dataset mping --caller relocate2 --version 2.0.1 --clean   # unmodified
  bench save --run <id> --dataset mping --caller relocate2 --version 2.0.1 --dirty   # adds -dirty to version
  bench save --run <id> --dataset mping --caller relocate2 --version 2.0.1 --tier dev # dev/legacy: defaults to clean
  ```
  `--clean` / `--dirty` must agree with a recorded git state. `--caller-git-rev REV` records the
  caller's git revision when nothing recorded it, and must agree with a recorded one.
- **Tiers** (`--tier full|dev|legacy`):
  - `full`: leaderboard. Every sample has resource rows or a recorded exception.
  - `dev`: accuracy only (replay runs); resources not compared.
  - `legacy`: imported without exact provenance. Previews only, never releases.

  The five RelocaTE3 checkpoint aligner variants (`relocate3-*` at `213a0df`) are `full`: their
  source is pinned file by file in `config/checkpoint-213a0df.source.json` and checked by
  `verify_source.py` before each task.

  Replay and frozen runs re-use earlier results and can only be saved with `--tier dev`. A
  caller is a replay run when its config has `replay_manifest`, frozen when its adapter is
  `frozen` (the pipeline's rule: `adapter_type`, else the `adapter` directory name, default
  `callers/<caller>`), or when a recorded `mode` is not `run`.
- **Run date:** `run_date` (YYYY-MM-DD) is the UTC date of the earliest `recorded_at` in the
  samples' `caller_version.json`. If none has one, pass `--run-date YYYY-MM-DD` (legacy import:
  `run_date = "..."` in the mapping entry); otherwise it is left out.
- `--notes "..."` is stored in the manifest.
- **Provenance:** `source_config`, `source_root` (absolute, resolved), `work_dir`
  (`<resolved source_root>/<work_root>/<dataset>/<caller>`; the source root is resolved, the
  rest is not, so `bench prune` refuses a run dir reached through a symlink), and
  `benchmark_dirty` (tracked files of this repository modified at save time; `null` if git
  failed).
- **One parameter set per caller name:** parameters are the caller's config block minus
  `enabled`, `repo`, `label`, `adapter`, `adapter_type`, `version`; their canonical-JSON sha256
  is `provenance.params_sha256`. A save is refused if any existing bundle of the same caller
  name (any dataset or version) has different parameters: give each parameter set its own
  caller name (e.g. `relocate3-blat-bwa-mm3`). Omitted keys count as the adapter's default (its
  `run.sh`; adapter chosen as the pipeline does), so leaving out a default is not a different
  set: relocate3 and the checkpoint adapter `tsd = "..."`, `require_both_junctions = 1`;
  relocate2 `aligner = "blat"`, `size = 250`, `mismatch = 2`; relocate3-longread
  `consensus_engine = "abpoa"`, `min_depth = ""`, `family_map = ""`. RelocaTE3 aligners have no
  default: an omitted aligner falls back to `RT3_ALIGNER` from the submitting shell, which the
  config does not determine.
- **Scoring:** a bundle is always scored with the dataset's registered scoring. If the config's
  `[scoring]` differs (a missing `coordinate_policy` counts as `legacy`, as in the pipeline),
  the save succeeds and prints `WARNING: the config's [scoring] differs ...`.

#### Samples without resource rows (`missing_resources`)

A full-tier bundle needs a resource row for every sample, unless the sample is a recorded
exception with a reason. Supported for legacy import only, one table per dataset in the
mapping:

```toml
[[bundle]]
# ... config, datasets, callers, version, tier = "full", dirty = false ...

[bundle.missing_resources.mping]
cov30x_rep2 = "recovered run (Oct 2026); partial rerun timing deliberately excluded, see docs/2026-10-16-r2-recovery-setup.md"
```

Stored in `manifest.json` under `provenance.missing_resources`. A listed sample that has
resource rows is refused (`stale exception`); an unlisted missing one is refused too.

#### Keep list (native outputs + logs)

`bench prune` deletes a sample's run dir, so `bench save` first copies the caller's small
native outputs into the bundle; calls can then be re-normalized without rerunning the caller.

- **File:** `callers/<adapter>/keep.txt`, one glob per line, relative to the sample run dir
  (`runs/.../<dataset>/<caller>/<sample>/`). The adapter is the config's `adapter` (default
  `callers/<caller>`), read from this repository, **not** `--source-root`. A missing keep list
  is refused at `--tier full` (warning below).
- **Syntax** (Python `pathlib` glob, per sample): `#` starts a comment line; ` # ...` after
  whitespace is an inline comment (a `#` with no whitespace before it is part of the glob). A
  leading `?` marks the glob optional (`?relocate2.driver.log`). `*` matches within one path
  component, dotfiles included; `?` inside a glob is one character; `[abc]` is a class (write a
  literal `[` as `[[]`). Refused: absolute globs, `..`, `.` / `./`, recursive `**`.

  | adapter | keeps |
  |---|---|
  | `relocate2` | `raw/repeat/results/ALL.all_nonref_insert.{characTErized.txt,characTErized.gff,txt}`, `?relocate2.driver.log` |
  | `relocate3`, `relocate3-checkpoint-213a0df` | `raw/results/*.all_nonref_insert.{characTErized.txt,characTErized.gff,txt}`, `raw/results/*.all_nonref_supporting.txt` |
  | `relocate3-replay` | as `relocate3`, plus `replay_source.txt` (read when the sample is rerun) |
  | `relocate3-longread` | `raw/results/ALL.*.all_nonref_insert.characTErized.*`, `provenance.txt`; optional `?raw/results/timing.tsv`, `?raw/results/ALL.*.ref_absence.txt` |
  | `frozen` | `frozen_source.tsv` (source calls path; the adapter copies calls only) |

- **Stored as** `native/<sample>/<path>.gz` (deterministic gzip). Uncompressed sha256s are in
  `provenance.native_sha256` = `{sample: {path: sha256}}`: absent when the adapter has no keep
  list (only below `full`), `{sample: {}}` for a keep list with no globs.
- **Only regular files:** symlinks are skipped, never followed. Cap 50 MB per file (refused
  above: fix the keep list).
- **A glob matching nothing** for a sample: refused at `full` (error lists sample and glob),
  warning at `dev` / `legacy`. An optional (`?`) glob matching nothing is only a warning at
  every tier (the checkpoint-213a0df RelocaTE2 runs have no `relocate2.driver.log`).
- **`provenance.native_keep`** = `{keep_list, sha256 (of keep.txt), globs (as written),
  unmatched: {sample: [globs]}}`. Bundles saved before it have none.
- **Committed to git** (user decision, 2026-12-17): bundle `native/` files are tracked like
  the rest of the bundle (~0.4 MB compressed per sample; ~130 MB per 6-caller run on
  `ricetelib_divergence`). Revisit (Git LFS, or an ignored `/bigdata` store with only checksums
  tracked) once the repo grows past a comfortable size.
- **`time -v`:** `reports/.../resources/<caller>/<sample>.time-v.txt` is copied to
  `resources/time-v/<sample>.txt.gz` when present; sha256 in `provenance.time_v_sha256`
  (`{}` when none).
- **Integrity:** `bench check` and `bench prune` decompress every `native/.../*.gz` and
  `resources/time-v/*.gz` and compare with the manifest sha256s. A file with no manifest entry
  is an error. Bundles without these keys (the 18 imported ones, no `native/`) pass.

### Failed samples: the pre-declared rule and incomplete bundles

**Rule (user decision 2026-12-21, fixed before any further results; applies to every
caller alike, including TELR, TLDR, TEMP2 and later ones):**

1. A failure caused by OUR setup (wrong environment, missing input, scratch full, adapter
   bug) is fixed and rerun, and is not counted against the tool.
2. A failure within the tool's documented limits (a crash on valid input, or no result
   within the stated time limit) counts as a missed sample with ZERO calls. Recall for it
   is 0, and it is scored, not dropped.
3. Every failed sample is listed with its log tail and cause; nothing is dropped silently.
4. Summaries show both the all-sample result and the completed-samples-only result.

Saving a run with failures under rule 2:

```bash
# failed.tsv: sample<TAB>cause_class<TAB>cause<TAB>log   (cause_class: tool_crash | time_limit)
bench save --run <id> --dataset <d> --caller <c> --failed-samples failed.tsv
```

- **Manifest:** gains `"incomplete": true` and `failed_samples` (cause class, cause, log
  path, sha256 of the kept log tail).
- **Failed sample:** gets a header-only calls file (zero calls), and the last 200 log lines
  are kept as `failed/<sample>.log.gz`.
- **Scores:** `scores/` holds the all-sample result, with the failed samples as zero calls;
  `scores/completed/` holds the completed-samples-only view and lists the excluded samples
  in `scoring.json`.
- **Refusals:** setup failure classes are refused, as are a "failed" sample that has calls
  or `.run_complete`, and an unregistered sample.
- **Unchanged:** without `--failed-samples`, a missing sample still refuses the save, and
  complete bundles are exactly as before. `bench check` verifies the kept log tails.

### Prune a run's intermediates (`bench prune`)

Once a run's bundles are saved, `bench prune` deletes the sample intermediates. It checks every
sample of every bundle listed in `run.toml` and prunes a sample only if all checks pass;
otherwise it skips it and prints the reason. A sample is never pruned in part.

**Always dry run first.** Without `--yes` nothing changes (not even `run.toml`) and no lock is
taken:

```bash
bench prune --run <id> --source-root ../relocate-benchmark          # dry run
bench prune --run <id> --source-root ../relocate-benchmark --yes    # delete
```

Output: one line per sample (`would prune ... would free 31.2 GiB (412 files)`,
`skip ...: <reason>`, `already pruned ...`) and a total.

**One dataset of a run** (`--dataset`, repeatable): only that dataset's bundles are
checked and pruned; the others are not looked at, and a line lists them as not selected.
A dataset with no bundle in the run refuses. Example: the L8 run's simulated samples
only, keeping its real ONT run dirs:

```bash
bench prune --run 2026-12-17-longread-l8 --dataset ricetelib_lr            # dry run
bench prune --run 2026-12-17-longread-l8 --dataset ricetelib_lr --yes      # delete
```

Options: `--allow-calls-only` (also prune samples whose bundle has no native outputs),
`--allow-incomplete-keep` (also prune samples where a required keep glob matched nothing),
`--no-slurm-check` (needed only when `squeue` is not available).

**`--source-root` must equal the bundle's `provenance.source_root`** (symlinks resolved),
else the whole bundle is skipped (`saved from source root X; pass --source-root X`). Protected
roots are resolved against it, so a broader root cannot bypass them. Bundles with a relative or
missing `source_root`/`work_dir` (the 18 imported ones) are always skipped. Bundles imported
from `calls_template` files are skipped whole (no run dir; the external files are never touched).

**Exit codes:** 0 when every sample was (or would be) pruned or was already pruned; 2 when any
sample was skipped or failed; 1 for a refusal before anything happens (running SLURM jobs,
malformed `run.toml`, missing protected-runs config, held lock).

**Checks per sample** (run dir = `provenance.work_dir/<sample>`):

- The bundle manifest is valid, `calls/<sample>.tsv.gz` matches `calls_sha256`, and all
  `native/` files pass the integrity check; otherwise every sample of that bundle is skipped.
- `work_dir` is absolute; the run dir is a real directory with no symlinked path component,
  strictly inside `realpath(--source-root)`, and neither inside nor around a protected root.
- A run dir listed by two bundles is checked once, for the first in `run.toml`; the later is
  skipped (`already covered by <bundle id>`). A read error (e.g. permissions) skips the sample.
- `.run_complete` is a regular file in the run dir (the caller finished); otherwise skipped.
- `calls.normalized.tsv` is a regular file with sha256 = `calls_sha256[sample]`.
- Every file in `native_sha256[sample]` exists in the bundle and the run dir with that sha256.
  A bundle without `native_sha256` is skipped unless `--allow-calls-only`.
- No required (non-`?`) keep glob was unmatched at save time (`native_keep.unmatched`; only
  possible below full tier), unless `--allow-incomplete-keep`.
- **SLURM:** if `squeue` exists, prune refuses while any `slurm_jobs` id is queued or running
  (`squeue -h -j <ids> -o %i`). Purged ids ("Invalid job id specified") count as finished. Any
  other `squeue` failure or a 120 s timeout refuses.

**Protected runs:** `config/protected_runs.toml` lists run roots, relative to `--source-root`,
that prune never deletes from; it refuses to run if the file is missing. Defaults:
`runs/checkpoint-213a0df` (read by the dev replay tier `config/replay/checkpoint-213a0df.json`
and the frozen RelocaTE2 baseline) and `runs/checkpoint-213a0df-r2-recovery` (RelocaTE2
recovery runs and, under `original-results/`, the original pre-recovery outputs).

**What is kept:** everything in the sample dir is deleted except these top-level files:
`calls.normalized.tsv`, `.run_complete`, `caller_version.json`, `provenance.txt`,
`replay_source.txt`, `frozen_source.tsv`, `PRUNED.json`. Symlinks are unlinked, never followed.
Directories are removed bottom-up.

**Records:**

- Each pruned sample gets `PRUNED.json` (date, run, bundle, sample, `bytes_freed`,
  `apparent_bytes`, `files_removed`); a rerun reports `already pruned`.
- `bytes_freed` counts only files with no other hard link (`st_nlink == 1`), a lower bound;
  `apparent_bytes` counts all sizes (`(apparent ...)` is shown when they differ).
- `--yes` appends `{date, samples, bytes_freed, files_removed}` to `run.toml` `prunes`
  (`samples` = `<bundle id>/<sample>`; failures add `failed = [{sample, reason}]`), one
  line per entry.
- If a deletion fails part way, the sample gets no `PRUNED.json`, the output marks it `FAILED`,
  `run.toml` records it, and prune exits 2: inspect it by hand.

**Do not resubmit pipeline tasks over a pruned run dir.** Unsupported: `.run_complete` is not
enough (e.g. RelocaTE2's `run.sh` runs `validate.py` on complete dirs, which needs deleted
files). `PRUNED.json` marks a pruned dir. To rerun, move the dir aside and start from scratch.

## Other commands

### Rescore / check

```bash
bench rescore --check   # exit 1 and list STALE bundles if stored scores differ; writes nothing
bench rescore           # rewrite scores/ for every bundle (after a scoring code change)
```

Both windows count: a bundle whose `scores/locus/` is missing or different is
listed as stale too. Bundles saved before the locus window existed (2026-12-19) are
stale until one `bench rescore` adds their `scores/locus/`. That rescore only adds
files: the primary `scores/*` come out byte-identical.

Run `--check` in CI and after any change to `scoring/`. Truthless bundles are skipped:
the `no scores (truthless dataset) <bundle>` lines are informational (not stale, exit
code unaffected); `bench check` validates those bundles instead (manifest, samples equal
to the registered dataset's, calls checksums, no `scores/`).

### Real-line concordance from stored calls (`bench concordance`)

```bash
bench concordance --long real_ont/relocate3-longread-l8/<v> \
  --short real_illumina/relocate3-blat-bwaaln/<v> [--relocate2 real_illumina/relocate2/<v>] \
  --windows 10,100 --control NB [--out DIR]
```

Reads each bundle's `calls/<sample>.tsv.gz` (checksums verified; unreadable or symlinked
files and rows of another caller refused) and computes `pairs.tsv` / `control.tsv` with `scoring/concordance.py`
(`build_rows`: `match_sets`, `union_calls`, `pair_row`, the same code `compute()` uses).
Long samples are lines; short samples are libraries (line = text before the first `_`);
`--long` and `--short` must be on different datasets, the long one not of `read_type`
short; `--relocate2` must be on the short bundle's dataset. Libraries are taken sorted, which
equals `compute()` when each line's libraries are sorted in the panel manifest (true for
`panels/real_illumina`). Default `--out`: `results/runs/<run of the long
bundle>/concordance/<long caller>/`, with `inputs.json` (bundle ids, manifest and calls
sha256, windows, control lines, `concordance_version`). An existing output dir with
identical content is `unchanged`; one that differs is refused (move it aside to
regenerate). `concordance_version` hashes `scoring/concordance.py` and
`scoring/score_calls.py`, so any change to either file makes a rerun into an existing
output dir refuse: choose a new `--out` or remove the old view.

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

#### Calls read in place (`calls_template`, RelocaTE2 characTErized TXT)

For RelocaTE2 outputs that were never run by the benchmark pipeline (e.g. the find_TE runs on
the real Illumina libraries), an entry gives `calls_template` instead of reading
`<work_root>/<dataset>/<caller>/<sample>/calls.normalized.tsv`:

```toml
run = "<run id>"
[[bundle]]
config             = "config/benchmark.longread.toml"  # defines the dataset
caller_config_file = "config/benchmark.toml"           # defines [callers.relocate2]
dataset            = "real_illumina"
caller             = "relocate2"
version            = "2.0.1"
tier               = "legacy"                          # legacy | dev, never full
calls_template     = "/abs/path/{sample}/repeat/results/ALL.all_nonref_insert.characTErized.txt"
source_note        = "free text: script, module, parameters"   # optional
```

- One dataset and one caller per entry. `calls_template` is an absolute path whose only
  fields are plain `{sample}` (no `!r`, `:spec`, `.attr`, `[i]`, no `{{`/`}}`).
- Every registered sample of the dataset is read from `calls_template` with `{sample}`
  replaced (sample names checked first); only registered samples are imported. A missing
  file refuses, listing samples; a file over the 50 MB per-file cap refuses.
- Calls are normalized exactly as `callers/relocate2/normalize.py` does
  (`parse_characterized_txt` + `write_normalized`, caller column `relocate2` as
  `normalize.py` writes it, sample = the registered sample). The caller's adapter must be
  `callers/relocate2`. As for pipeline runs, a caller name other than `relocate2` then holds
  rows labelled `relocate2`, which `bench concordance` refuses: name the caller `relocate2`.
- Each TXT is kept as `native/<sample>/<basename>.gz`, basename from the template (not a
  symlink target), with `native_sha256`; no `native_keep` (no keep list was used).
- Provenance: `calls_template`, `calls_files` (`{sample: {path (symlinks resolved), sha256}}`),
  `source_note`, `caller_config_file`; no `work_dir`. No resource rows, `caller_version.json` or
  time -v files are read, so `missing_resources` is refused and tier `full` is refused.
- `caller_config_file` (only with `calls_template`): the caller's table comes from that config
  (refused if `config` defines the caller too). The usual rule holds: one caller name, one
  parameter set across all bundles (`relocate2` = blat / 250 / 2).
- `bench prune` skips these bundles whole (`imported from calls_template files ...; nothing to
  prune`); the external files are never touched.

Mapping for the real Illumina RelocaTE2 runs: `config/legacy_import_relocate2_real_illumina.toml`
(run record `2026-02-07-find-te-relocate2-real-illumina`, run_date 2026-02-07 = earliest file
date; see its header for the commands and the files' history). Draft run.md for that record:
`docs/run-records/2026-02-07-find-te-relocate2-real-illumina.run.md`.

## Reading runs from the main checkout (`--source-root`)

Run data is gitignored: `runs/`, `truth/*/` and `reports/**/resources/`. In a worktree it
exists only in the main checkout. Point the source at the main checkout and write `results/`
in the worktree. The source is only read:

```bash
bench save --run <id> --source-root ../relocate-benchmark --dataset mping --caller relocate2 ...
```

## Refusals and what to do

All refusals print `ERROR: ...` and exit 1. Nothing is written, except for
`bundle <bid> saved but not listed; run: bench run link …`: the bundle was written but the
run record could not list it. Run the `bench run link` command the message prints.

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
| `run <id>: fill in "## Why this run" in <path> (and remove the TODO line) before saving results into it` | Write why the run exists in `run.md` and delete the TODO line. |
| `<bundle> is already listed in run …` / `… has run_id …` | A bundle belongs to one run. Link it to that run only. |
| `bundle <bid> saved but not listed; run: bench run link <id> <bid> … (<reason>)` | The bundle **was written**; only the run listing failed (e.g. lock timeout). Fix the reason, then run the printed `bench run link` command. |
| `provenance keys are reserved: …` | The provenance key name is used internally. Rename it. |
| `no calls_template file for N sample(s): …` | Those registered samples have no file at the template path. Find the files or fix the template. |
| `… calls_template …: tier must be legacy or dev` | Calls read in place have no run dir, resources or version record. Use `legacy` (or `dev`). |
| `dataset '<d>' is registered with truth = …; this config has truth = …` | A dataset is truth or truthless for good. Use a new dataset name. |
| `dataset '<d>' has truth = false and no panel_root` | Set `panel_root` for the dataset in the config. |
| `dataset '<d>': cannot read the panel manifest: …` | Check `--source-root` and `panel_root` (relative paths are under the source root). |
| `dataset '<d>': …/dataset.json is missing` | The registration is incomplete. Restore it from git; do not re-register over it. |
| `<bundle> is a truthless bundle: it has no scores` | Truthless bundles are never scored; compare them with `bench concordance`. |
| `<out> exists and differs (…)` (concordance) | The output is a derived view of other inputs. Move it aside to regenerate, or pass another `--out`. |
| `--relocate2 … must be on the short bundle's dataset …` | Use the RelocaTE2 bundle of the same libraries (`real_illumina/relocate2/<v>`). |
| `<bundle>: calls/<s>.tsv.gz has rows of caller …` | The stored calls are mislabelled. Investigate the bundle; nothing is dropped silently. |
| `<bundle>: calls/<s>.tsv.gz is missing or fails calls_sha256` | The bundle is damaged. Restore it from git. |
| `<bundle> belongs to no single run record …; pass --out` | The long bundle has no run record (or several): pass `--out`. |
| `windows must be …` / `--windows must be comma-separated integers` | Pass e.g. `--windows 10,100`. |
| `STALE <bundle>` (rescore `--check`) | The scoring code changed. Run `bench rescore` and commit `scores/`. |
| `no scores (truthless dataset) <bundle>` (rescore) | Informational, not an error: truthless bundles are skipped. |

`bench check` errors for truthless bundles (exit 1): `a truthless bundle has no scores/`,
`bundle is truthless but dataset <d> is not`, `dataset <d> is truthless but the bundle is
not`, `samples differ from registered dataset <d>`, `calls/<s>.tsv.gz is unreadable` /
`fails calls_sha256 …`, and the manifest's own validation errors. Each means the bundle or
its dataset registration was edited by hand or damaged: restore it from git.
