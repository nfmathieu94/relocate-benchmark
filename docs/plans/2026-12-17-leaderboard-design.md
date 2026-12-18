# TE-caller leaderboard: result history, previews, public site — design

Date: 2026-12-17 (America/Los_Angeles)
Branch: `feat/leaderboard` (worktree `../relocate-benchmark-leaderboard`, from `main` @ `7b4ef08`)
Status: design approved; implementation plan next.

## Purpose

Turn relocate-benchmark into the public, up-to-date leaderboard of TE insertion
callers, while keeping a fast private loop for RelocaTE3 development.

Goals:

1. Every benchmark result is saved permanently and can be re-displayed.
2. New RelocaTE3 results can be compared with older RelocaTE3 versions,
   RelocaTE2 and other callers **without rerunning** them.
3. Pre-release results can be shared with a supervisor/colleague by link or
   file, with no tunnel.
4. A public static site on GitHub Pages shows the latest leaderboard release;
   past releases stay reachable and citable.
5. CI validates data, scoring and the site, and deploys.

Non-goals: CI never runs callers (needs cluster + data). No author-submitted
results yet (layout leaves room for them). Streamlit is not extended.

## Current state (2026-12-17)

- Adapter contract `callers/<name>/{env.sh,run.sh,normalize.py}` → common call
  schema (`lib/calls.py`); identical scoring (`scoring/score_calls.py`,
  10 bp match window).
- Results scattered with different lifecycles: `reports/*.tsv` (overwritten),
  `reports/checkpoint-213a0df/` (pinned, partly tracked), `reports/dev/`
  (ignored, overwritten), `reports/longread/` (ignored).
- `head_to_head.tsv` is computed within one run: past versions cannot be
  added without rerunning.
- Dashboard is Streamlit (needs a server; sharing needs a tunnel).
- Provenance exists only for checkpoints (`config/checkpoint-*.source.json`).
- One full run's normalized calls (432 caller × sample runs) ≈ 4.3 MB.
- Repo is public (`nfmathieu94/relocate-benchmark`).

## Decisions

| Topic | Decision | Why |
|---|---|---|
| Dashboard | Static site is primary; Streamlit kept frozen, retired later | Pages is static; shareable links need no server |
| Previews | Unlisted links on the same Pages site (`/preview/<name>/`) + single-file HTML export | User: unlisted is fine; no tunnel |
| Storage | Immutable result bundles in this repo under `results/` | Small; history = git |
| Callers | Maintainer runs every caller; adapters via PR; datasets published on Zenodo | Consistent hardware/envs → comparable resources |
| Ranking | Headline rank by F1 within each dataset; no cross-dataset average | Field standard; adding datasets doesn't reshuffle |
| Plots | Python builds JSON; JS plot modules using Observable Plot, Vega-Lite, D3 (vendored, pinned); no Node | High-quality interactive plots; works offline and in single file |

Rejected: stlite (slow, fragile), hosted Streamlit (external, sleeps),
Observable Framework (Node toolchain, no single-file output; plot modules
would port later if wanted), Quarto (limited interactivity), separate data
repo, Releases/Zenodo-only bundle storage.

## 1. Data model

Store **normalized calls**, not only scores. Scores and comparisons are
derived and can always be regenerated; runs never need repeating when scoring
changes.

```
results/
├── datasets/<dataset>/
│   ├── dataset.json      # label, description, read_type, truth flag, panel source, Zenodo DOI
│   └── truth.tsv.gz      # normalized truth (CI needs it to rescore)
├── bundles/<dataset>/<caller>/<version>/      # immutable once written
│   ├── manifest.json     # see below
│   ├── calls/<sample>.tsv.gz
│   ├── resources.tsv     # time -v rows; not regenerable
│   └── scores/{correctness,precision}.tsv     # derived; rewritten only by `bench rescore`
├── previews/<name>.toml  # list of bundle ids (+ optional notes)
└── releases/<YYYY.MM>.toml   # list of bundle ids + notes
```

Bundle id = `<dataset>/<caller>/<version>`. Version string:
`v<semver>+<shortrev>` when tagged, `<shortrev>` otherwise, tool version for
third-party callers (`relocate2/2.0.1`). Suffix `-dirty` if the source tree
had uncommitted changes.

`manifest.json` fields: `schema_version`, `bundle_id`, `dataset`, `caller`,
`version`, `tier` (`full` | `dev` | `legacy`), `caller_git_rev`,
`caller_dirty`, `env_lock_sha256`, `container_digest` (if any),
`benchmark_git_rev`, `truth_sha256`, `scoring_version`, `match_window`,
`samples` (list), `calls_sha256` (per sample), `created`, `slurm_partition`,
`notes`.

Rules:

- `dev` tier (replay): accuracy only; resources hidden on site.
- `legacy`: imported without exact provenance; previews only.
- Releases accept only `full`, non-dirty bundles with one `scoring_version`
  and datasets with a DOI.

## 2. Workflow (`pixi run bench …`, env `env/benchmark`)

```bash
# 1. run (unchanged); adapters now also write caller_version.json
bash pipeline/submit_benchmark.sh --dataset full --caller relocate3
# 2. save run as bundle(s): refuses overwrite, incomplete samples, truth mismatch
pixi run bench save --runs runs/dev --dataset ricetelib --caller relocate3
# 3. preview = new bundles + current release
pixi run bench preview rt3-abc1234 --add ricetelib/relocate3/abc1234 --from-release latest
# 4. view privately
pixi run bench site --preview rt3-abc1234 --serve 8501
pixi run bench site --preview rt3-abc1234 --single-file out.html
# 5. share: commit + push to main → /preview/rt3-abc1234/ (unlisted); remove with `bench preview rm`
# 6. publish
pixi run bench release 2027.01 --from-preview rt3-abc1234 --notes "RelocaTE3 v0.3.0"
#    → PR → CI release-check → merge → homepage = 2027.01; old at /releases/<id>/
# scoring changed?
pixi run bench rescore            # rewrite scores/ in all bundles; commit
```

Pages serves one site from `main`, so previews go live by merging to `main`.
Accepted: the repo is public and unlisted is fine.

## 3. Site

Pages:

1. **Leaderboard (home):** per-dataset tabs, ranked by F1; recall,
   precision, status accuracy, exact-TSD, runtime, peak RSS (full tier only),
   version → manifest; ties within 0.01 flagged; release selector.
2. **Dataset:** simulation description, truth composition, Zenodo links,
   breakdowns (recall × coverage with replicate spread, het/hom/somatic,
   somatic recall × cellular fraction, TE family, divergence).
3. **Compare:** choose ≥2 caller-versions; deltas, UpSet of truth events
   found, genome tracks (TP/FP/FN per caller, zoomable).
4. **Caller:** description, citation, command/env, version-history chart.
5. **Cost:** F1 vs runtime / memory with Pareto front.
6. **Methods:** matching, metric definitions, reproduce, propose a caller.
7. **Releases:** list, notes, downloads, citation.

Truthless datasets (real ONT/Illumina) are never ranked; separate
concordance page (NB negative control).

Previews add a "Preview — not an official release" banner and a "What
changed" panel (per-dataset F1/recall/precision deltas vs latest release).
View state (page, filters, callers) is encoded in the URL. One theme with
light/dark, fixed per-caller colours, tables usable on phones.

Build: `bench/site.py` scores/joins bundles → small JSON per page →
templates in `site/`; plot modules in `site/src/plots/*.js`; libraries
vendored pinned in `site/vendor/`. `--single-file` inlines JS, CSS, JSON.

## 3b. Comparisons: named, living dashboards (added 2026-12-17)

The maintainer wants several separate dashboards, each revisited and updated
over time, each spanning several benchmark datasets (not only the current
simulation):

| Comparison | Contents |
|---|---|
| `rt3-aligners` | RelocaTE3 aligner variants / aligner parameters vs RelocaTE2 |
| `rt3-rust` | RelocaTE3 after Rust conversion vs pre-Rust RelocaTE3 (runtime, memory, accuracy parity) |
| `short-read` | best RelocaTE3 (optimal settings + Rust) vs RelocaTE2 and other leading short-read TE/SV callers |
| `long-read` | RelocaTE3 long-read module vs direct long-read TE callers and assembly-based TE callers |

Model: a **comparison** is `results/comparisons/<name>.toml` = title,
description, list of datasets, list of bundle ids (any caller/version), and
optional display groups (e.g. "read-based" vs "assembly-based"). It is
edited over time (git keeps its history) and is served at `/c/<name>/`.
This generalizes "preview": a preview is just a comparison not yet linked
from the homepage. A **release** snapshots one comparison at a date
(`results/releases/<name>/<YYYY.MM>.toml`), so `short-read` and `long-read`
each get their own versioned public leaderboard, while `rt3-aligners` and
`rt3-rust` can stay dev comparisons or be published as case studies.

Implications: bundles are unchanged (phase 1 unaffected); same caller key
with different versions (pre-Rust vs Rust) is a first-class comparison
axis; new benchmark datasets (third-party truth sets, real data) register
through `bench dataset-add` like the simulated ones; assembly-based callers
are ordinary adapters. Phase 2 implements comparisons in place of the
separate preview mechanism.

## 4. CI (GitHub Actions)

- `ci.yml` (PR + push main): unit tests + ruff in pinned pixi env
  (`prefix-dev/setup-pixi`); bundles append-only (only `scores/` may change);
  manifest schema + call checksums; preview/release references resolve;
  `bench rescore --check`; build site; Playwright smoke (each page loads, no
  console errors, each chart renders); upload site as PR artifact.
- `release-check.yml` (PRs adding `results/releases/*.toml`): strict release
  rules; posts "what changed" as PR comment.
- `pages.yml` (push main): build `/`, `/releases/<id>/`, `/preview/<name>/`;
  deploy via `actions/upload-pages-artifact` + `actions/deploy-pages`.
- `release-publish.yml` (new release on main): tag `leaderboard-<id>`,
  GitHub Release with tables zip; Zenodo–GitHub integration mints DOI.

CI never commits. Rescoring is a local, reviewed commit.

## 5. Layout, migration, testing

New: `bench/` (CLI package; reuses `scoring/score_calls.py` as the single
scoring engine), `site/`, `results/`, `.github/workflows/`,
`docs/leaderboard.md`, `CONTRIBUTING.md`, `config/legacy_import.toml`.
Changed: `callers/*/run.sh` write `caller_version.json`.
Unchanged: `runs/`, `reports/`, `dashboard/` (frozen), pipeline, adapters.

Migration (`bench import-legacy --dry-run` first; explicit mapping file):

| Source | Result |
|---|---|
| `runs/checkpoint-213a0df` RelocaTE3, 3 datasets | `full` bundles (provenance in `config/checkpoint-213a0df.source.json`) |
| RelocaTE2 (digest-pinned container) | `full` `relocate2/2.0.1` bundles |
| Long-read on `fad14a5` | `full` bundles on long-read datasets |
| Multi-aligner `relocate3-*`, `dev-*` | `legacy` / `dev` |

Golden test: rescoring imported checkpoint-213a0df + RelocaTE2 bundles
reproduces committed `reports/checkpoint-213a0df/datasets/*/{correctness,precision}.tsv`
exactly.

TDD throughout: save refusals, manifest schema, preview/release rules,
rescore, page JSON; golden test; Playwright e2e.

Phases (each usable alone):

1. Results store: bundles, `save`, `rescore`, `import-legacy`.
2. Site core: leaderboard, dataset, methods; `--serve`, `--single-file`;
   previews + "what changed".
3. CI + Pages deploy (preview links live).
4. Compare (UpSet, genome tracks), caller history, cost, releases + Zenodo.

## Open items needing the maintainer

- Upload datasets (reads, truth, reference, TE library) to Zenodo → DOIs.
- Enable GitHub Pages (source: GitHub Actions) in repo settings.
- Enable Zenodo–GitHub integration for release DOIs.
- Local `main` is 19 commits ahead of `origin/main`; push from a node with
  GitHub SSH access before CI work.

## 6. Run records and disk cleanup (added 2026-12-17)

Measured: one sample's intermediates are ~24-35 GB (BAMs + `raw/`); the
checkpoint `ricetelib` run alone is 565 GB; `/bigdata` is 97% full. Kept
results are <1 MB/sample. Decisions (user, 2026-12-17):

- **Run record per benchmark run:** `results/runs/<YYYY-MM-DD-slug>/`
  - `run.md` (human): why this run, how it differs from earlier runs, what it
    should determine, notes.
  - `run.toml` (machine): id, title, created, configs, SLURM job ids,
    bundle ids produced, prune log. Caller versions/parameters/datasets are
    derived from the listed bundles' manifests (not duplicated).
  - Every bundle belongs to exactly one run; new bundles also carry a
    top-level `run_id` in the manifest. The 18 imported bundles get a run record
    `2026-10-07-checkpoint-213a0df`.
- **Keep before deleting:** bundles keep normalized calls, resources, the
  raw `time -v` file, the caller's native final table(s) and log(s), declared
  per adapter in `callers/<name>/keep.txt` (globs relative to the sample run
  dir; per-file cap 50 MB). Re-normalization is possible without rerun.
- **Parameter variants:** one caller name per parameter set
  (e.g. `relocate3-blat-bwa-mm3`). `save` refuses a caller name whose stored
  parameters differ from an existing bundle with that name.
- **Default scoring:** `config/benchmark.toml` uses
  `coordinate_policy = "tsd-interval"`, matching registered datasets.
- **`bench prune --run <id> [--yes]`:** dry run by default. Deletes a
  sample's run dir contents only when its bundle exists, the run's calls
  match the bundle byte-for-byte, and keep-list files are in the bundle.
  Leaves `calls.normalized.tsv`, `.run_complete` and a `PRUNED.json`
  tombstone that marks the dir as pruned (rerunning pipeline tasks over a
  pruned dir is unsupported; see `docs/leaderboard.md`). Never follows symlinks,
  never touches inputs, `cache/`, or protected roots
  (`config/protected_runs.toml`; default: `runs/checkpoint-213a0df`, used by
  the dev replay tier). Refuses while the run's SLURM jobs are still queued.
  Appends what was deleted and bytes freed to `run.toml`.
- Cleanup of older, pre-record run dirs (multi-aligner, dev-*, etc.) is a
  separate, per-directory decision by the user.
