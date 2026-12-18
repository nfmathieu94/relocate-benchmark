# relocate-benchmark

A benchmark harness that runs transposable-element (TE) insertion callers —
RelocaTE2, RelocaTE3, and future callers — on simulated rice data with known
truth, then scores and compares them. It is the gold-standard measure of
whether RelocaTE3 outperforms RelocaTE2 (and, later, other TE callers): every
caller is run from raw reads through a fixed adapter contract, normalized to a
common schema, and scored identically so the comparison is apples-to-apples.

## Separation of concerns

This repo runs **callers + comparison only**. It does not generate simulated
data.

- Simulated reads, truth, and genomes are generated elsewhere (in the
  `make_simulation_new` project) and referenced by config path
  (`config/benchmark.toml` → `[datasets.<key>].panel_root`). See
  [`docs/data_provenance.md`](docs/data_provenance.md) for where the data lives
  and how to regenerate it.
- External panels are read-only. Caller libraries are staged under
  `cache/te_libraries/<dataset>/` before aligner indexes are created.
- Large caller outputs and alignments (BAMs, raw caller results) live inside
  this repo under `runs/`, which is **gitignored**. Only scripts, config, docs,
  small normalized truth, and the three combined summary tables under `reports/`
  are tracked.

## Requirements

- **Python ≥ 3.11** for the glue code. The repo standardizes on `python3.12`
  because the default cluster `python3` is 3.9 and lacks `tomllib`. Glue is
  pure stdlib (no external Python deps).
- **RelocaTE2** via `module load relocate2` (bundles bwa / blat / bowtie2 /
  samtools).
- **RelocaTE3** via its pixi environment, located at the repo path in
  `config/benchmark.toml` → `[callers.relocate3].repo`.
- **SLURM** for running the benchmark array.
- **R** (`module load R`) with `ggplot2` for the multipage PDF report
  (`scoring/make_report.R`). Optional — the numeric TSV reports do not need R.

## Setup / environments

Provision the frozen pixi environments once before first use (requires `pixi`
on PATH):

```bash
bash pipeline/setup_envs.sh
```

This installs the two committed pixi manifests into gitignored `.pixi/` dirs.
The benchmark uses three frozen stacks:

- **RelocaTE3** — a pixi env (`callers/relocate3/pixi.toml` + lock) pinned to a
  RelocaTE3 git rev, plus bcftools/minimap2/samtools. Activated by
  `callers/relocate3/env.sh` via `pixi shell-hook`.
- **benchmark** — a pixi env (`env/benchmark/pixi.toml` + lock) with python 3.12
  and the R report stack. Runs scoring/reporting.
- **RelocaTE2** — a **digest-pinned BioContainer** (portable), NOT pixi: its
  bioconda package is a dead python-2.7 build that no longer resolves.
  `relocaTE2.py`/`blat`/`samtools` come from a `relocate2` image and `bwa 0.7.19`
  from a separate `bwa` image, run via apptainer-exec shims that
  `callers/relocate2/env.sh` puts on PATH (run.sh unchanged). `setup_envs.sh`
  pulls both images (digest-pinned in `callers/relocate2/images.txt`; requires
  apptainer). The **pinned cluster modules**
  (`callers/relocate2/pinned-modules.txt`: `relocate2/2.0.1` + `bwa/0.7.19`) are
  an automatic fallback when the container path is unavailable. See
  [`docs/2026-07-17-rt2-container.md`](docs/2026-07-17-rt2-container.md).

Each `env.sh` also has an **UNPINNED fallback** (module/system tools) that warns
when the frozen env is unavailable — an escape hatch, not the intended path.

See [`docs/2026-07-17-env-pinning.md`](docs/2026-07-17-env-pinning.md) for the
add-a-caller recipe and how to bump the RelocaTE3 pin.

## Layout

```
relocate-benchmark/
├── config/     benchmark.toml — dataset paths, caller registry, scoring params
├── callers/    per-caller adapters: relocate2/, relocate3/, relocate3-longread/ {env.sh, run.sh, normalize.py}
├── scoring/    export_truth, score_calls, combine_reports, compare_callers, parse_time_v, make_report.R
├── pipeline/   submit_benchmark.sh, run_benchmark_array.sh, aggregate.sh, update_relocate3.sh, config_env.py
├── lib/        config.py (TOML), panel.py (manifest normalization), calls.py (schema)
├── bench/      result bundles CLI: dataset-add, save, rescore, import-legacy (docs/leaderboard.md)
├── results/    immutable result bundles: datasets/<dataset>/, bundles/<dataset>/<caller>/<version>/
├── truth/      normalized truth exported under truth/<dataset>/
├── reports/    independent combined reports under reports/datasets/<dataset>/
├── runs/       dataset × caller × sample outputs + alignments (GITIGNORED)
└── docs/       plans/ + data_provenance.md
```

## Quickstart

1. Edit `config/benchmark.toml` — set dataset paths and which callers are
   enabled (`[callers.<name>].enabled`).

2. Submit one dataset or the full suite:

   ```bash
   bash pipeline/submit_benchmark.sh --dataset mping
   bash pipeline/submit_benchmark.sh --dataset ricetelib
   bash pipeline/submit_benchmark.sh --dataset ricetelib_divergence
   bash pipeline/submit_benchmark.sh --dataset full
   ```

   This exports truth per dataset, submits the SLURM array (one task per
   dataset × caller × sample), and submits a
   dependent **aggregation job** that runs automatically once the array finishes
   — combining the reports and rendering the PDF. No manual step needed.

3. Read the results (written by the aggregation job):

   ```
   reports/datasets/<dataset>/correctness.tsv
   reports/datasets/<dataset>/precision.tsv
   reports/datasets/<dataset>/head_to_head.tsv
   reports/datasets/<dataset>/resources.tsv
   reports/datasets/<dataset>/benchmark_report.pdf
   ```

   To aggregate manually (e.g. after a `--no-aggregate` run):

   ```bash
   sbatch --export=ALL,DATASET_SELECTION=ricetelib pipeline/aggregate.sh
   ```

## Running a subset (troubleshooting)

Re-run only specific data groups by filtering on caller, coverage, divergence,
sample, or replicate—the task indices stay stable, so only matching array tasks
run:

```bash
bash pipeline/submit_benchmark.sh --dataset ricetelib --caller relocate2
bash pipeline/submit_benchmark.sh --dataset ricetelib_divergence --divergence 0,5,20
bash pipeline/submit_benchmark.sh --dataset full --coverage 30
bash pipeline/submit_benchmark.sh --sample cov30x_rep1          # one sample, matching callers
bash pipeline/submit_benchmark.sh --caller relocate3 --coverage 5,15   # combine filters
```

Add `--no-aggregate` to skip the dependent aggregation job.

## Fast development tier

For RelocaTE3 changes downstream of the TE search, `config/benchmark.dev.toml`
replays trim through characterize from cached checkpoint BAMs and copies
RelocaTE2's frozen calls, so BLAT (most of the full-tier runtime) is skipped.
Outputs go to `runs/dev/` and `reports/dev/`. Run `pixi install` once in a new
RelocaTE3 worktree before pointing `--rt3-repo` at it.

```bash
CONFIG=config/benchmark.dev.toml bash pipeline/submit_benchmark.sh --dataset full
CONFIG=config/benchmark.dev.toml bash pipeline/submit_benchmark.sh \
  --dataset full --coverage 5,15 --replicate 1 --rt3-repo ../../RelocaTE3_jason/<worktree>
```

Accuracy only: `resources.tsv` in `reports/dev` measures replays and file
copies, not real runs. Changing the TE search (or `aligners.py` /
`ReadLibrary.py`) makes replay refuse to run: use the full tier.

Between dev runs of different RelocaTE3 trees, move `runs/dev` and
`reports/dev` aside (e.g. `mv runs/dev runs/dev-<label>`). Each replay records
its RelocaTE3 tree in `replay_source.txt`; a completed replay is reused only for
the same tree and otherwise refused, never silently re-scored. The
`relocate2-frozen` copies do not depend on RelocaTE3 and may be kept or moved.
See [docs/2026-10-19-dev-replay-tier.md](docs/2026-10-19-dev-replay-tier.md).

## Long-read benchmark

Compares RelocaTE3 long-read (`relocaTE3 run-all --read-type`) with short-read
RelocaTE3 (R2-parity BLAT + bwa aln):

- **Simulated** (`ricetelib_lr`): 18 long-read samples (ONT-HQ and HiFi,
  5/15/30x, 3 replicates) of the riceTElib panel, scored against the same 500
  truth events, reference and TE library as the short-read riceTElib dataset.
  The short-read side is the frozen checkpoint report
  `reports/checkpoint-213a0df/datasets/ricetelib` (read-only, never re-run).
- **Real lines** (no truth): ONT reads of HEG4, A119, A123, EG4 and NB
  (`real_ont`) vs the 22 trimmed Illumina libraries of the same lines
  (`real_illumina`) and the existing RelocaTE2 calls for those libraries;
  compared by concordance (`scoring/concordance.py`), NB as negative control.

Everything runs from its own profile, `config/benchmark.longread.toml`, with
its own roots (`runs/longread`, `reports/longread`, `truth/longread`), so it
never touches short-read runs or reports. Design and plan:
`docs/plans/2026-12-05-longread-benchmark-design.md`,
`docs/plans/2026-12-05-longread-benchmark.md`.

**Setup** (once, on a compute node, not the login node):

```bash
# Pinned RelocaTE3 checkout used by both long-read profile callers (main 2dcbaac)
git -C <RelocaTE3 checkout> worktree add --detach ../RelocaTE3-bench-2dcbaac 2dcbaac
# (its default env is enough: the short-read adapter takes BLAT from
# callers/relocate3/blat-env below, not from the checkout's blat env)
cd <RelocaTE3-bench-2dcbaac> && pixi install && cd -
# The long-read callers use their own checkouts the same way:
# RelocaTE3-bench-fad14a5 (relocate3-longread, real data) and
# RelocaTE3-bench-1fa4314 (relocate3-longread-l8); see the profile.
# Benchmark-side frozen envs (bcftools fallback, blat)
pixi install --frozen --manifest-path callers/relocate3/pixi.toml
pixi install --frozen --manifest-path callers/relocate3/blat-env/pixi.toml
# Real-data panels (symlinks into panels/; the simulated panel is read in place)
pixi run --manifest-path env/benchmark/pixi.toml python scripts/build_longread_panels.py
```

**Submit** one dataset at a time. `submit_benchmark.sh` changes into
`$SLURM_SUBMIT_DIR`; inside an interactive SLURM job that variable points at
wherever the job was started, so set it to the repository root:

```bash
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml \
  bash pipeline/submit_benchmark.sh --dataset ricetelib_lr
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml \
  bash pipeline/submit_benchmark.sh --dataset real_ont
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml \
  bash pipeline/submit_benchmark.sh --dataset real_illumina
```

Each submission queues a dependent aggregation job for its dataset. To
aggregate everything afterwards (also runs the real-line concordance, because
the profile has a `[concordance]` section):

```bash
sbatch --export=ALL,CONFIG=config/benchmark.longread.toml,DATASET_SELECTION=full \
  pipeline/aggregate.sh
```

Outputs: `reports/longread/datasets/<dataset>/` (scored tables for
`ricetelib_lr`; `calls.tsv`, `samples.tsv`, `resources.tsv` for the real
datasets) and `reports/longread/concordance/{pairs,control}.tsv`.

**View** with `bash pipeline/run_dashboard.sh`, page **Long vs short reads**. It
reads the long-read profile directly (override with
`RELOCATE_LONGREAD_CONFIG`), not `--report-dir`; see
[`docs/dashboard.md`](docs/dashboard.md).

**L8 rerun** (2026-12-17). Caller `relocate3-longread-l8` ("RelocaTE3
long-read L8") is the same adapter on RelocaTE3 main 1fa4314 (PR #80: lr-call
filters that drop ghost calls, i.e. reads of a true insertion re-counted at
paralogous copies), pinned at `RelocaTE3-bench-1fa4314`. It reruns the 18
`ricetelib_lr` samples and the 5 `real_ont` lines under its own key, so the
pre-L8 `relocate3-longread` results stay for comparison, and it is the
profile's `[concordance].long_caller` (the pre-L8 concordance is kept in
`docs/2026-12-13-longread-benchmark.md`). Submit only the L8 tasks (never
re-dispatching a finished pre-L8 or short-read task), then aggregate once:

```bash
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml \
  bash pipeline/submit_benchmark.sh --dataset ricetelib_lr --caller relocate3-longread-l8 --no-aggregate
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml \
  bash pipeline/submit_benchmark.sh --dataset real_ont --caller relocate3-longread-l8 --no-aggregate
```

After BOTH arrays finish, keep a copy of the pre-L8 concordance tables (the
aggregate rewrites them for the L8 caller) and aggregate every dataset once:

```bash
cp -r reports/longread/concordance reports/longread/concordance.pre-L8
sbatch --export=ALL,CONFIG=config/benchmark.longread.toml,DATASET_SELECTION=full pipeline/aggregate.sh
```

Do not change the checkout (pull, merge, edit `config/benchmark.longread.toml`)
while these arrays are pending or running: each array task re-reads the config
and panel manifests when it starts and maps its index to a task then, so a
changed config can point an index at a different (finished) task.

> **Warning.** Always submit with `CONFIG=config/benchmark.longread.toml` and a
> `--dataset` filter (add `--sample` etc. for subsets). Never re-dispatch a
> finished task: the array script re-runs `/usr/bin/time -v` and overwrites that
> task's resource row (wall time, peak RSS), even when the adapter skips the
> completed run. The long-read adapter also refuses an incomplete, non-empty
> run dir; move it aside before resubmitting that sample.

## Updating RelocaTE3 between runs

RelocaTE3 is installed *editable* in its pixi env, so code edits in its dev repo
are live on the next benchmark run. To sync the environment (after dependency or
entry-point changes) and optionally pull/test:

```bash
bash pipeline/update_relocate3.sh              # pixi install (sync env)
bash pipeline/update_relocate3.sh --pull       # git pull origin first
bash pipeline/update_relocate3.sh --pull --test  # then run RelocaTE3's unit tests
```

It prints the resolved RelocaTE3 git commit so you know which version the next
benchmark will use.

## Outputs

- **`reports/datasets/<dataset>/correctness.tsv`** — per caller · coverage · replicate · class ·
  `cellular_fraction`: recall, genotype-status accuracy, exact-TSD accuracy, and
  `class_call_share` (this class's true detections ÷ all of that caller's calls
  — a diagnostic, **not** a precision; see `precision.tsv` for precision).
  Somatic rows break out by cellular fraction (VAF tier).
- **`reports/datasets/<dataset>/precision.tsv`** — per caller × sample: `total_calls`,
  `matched_calls`, `overall_precision` (matched ÷ total), and
  `false_discovery_rate`. This is the trustworthy precision metric.
- **`reports/datasets/<dataset>/head_to_head.tsv`** — side-by-side per class · cellular_fraction ·
  coverage with per-caller recall + status accuracy and recall deltas. N-caller
  ready.
- **`reports/datasets/<dataset>/resources.tsv`** — runtime and memory per caller × sample, parsed
  from `/usr/bin/time -v`.
- **`reports/datasets/<dataset>/benchmark_report.pdf`** — multipage figures: recall by class,
  status accuracy, precision + false-positive counts, somatic recall by cellular
  fraction, and compute resources.

## Saving results

Save each finished run as an immutable, re-scorable bundle under `results/`:

```bash
pixi run --manifest-path env/benchmark/pixi.toml bench save --dataset mping --caller relocate3-bwa-bwa --dry-run
pixi run --manifest-path env/benchmark/pixi.toml bench save --dataset mping --caller relocate3-bwa-bwa
pixi run --manifest-path env/benchmark/pixi.toml bench rescore --check
```

From a worktree, read run data from the main checkout with `--source-root ../relocate-benchmark`.
See [docs/leaderboard.md](docs/leaderboard.md) for datasets, tiers, `--clean`/`--dirty`,
legacy import and refusal messages.

## Interactive dashboard

After aggregation, launch the read-only Streamlit dashboard from the repository
root:

```bash
bash pipeline/run_dashboard.sh
```

It reads the dataset manifest and provides Overview, Accuracy, Somatic, TE
groups, Resources, and Provenance pages with a dataset selector and data-driven
filters. It never runs
callers or recalculates authoritative benchmark metrics. To open a copied or
historical result set:

```bash
bash pipeline/run_dashboard.sh --report-dir results/history/run_2026_07_17
```

See [`docs/dashboard.md`](docs/dashboard.md) for metric interpretation, HPCC
port forwarding, and troubleshooting.

## Adding a new caller

No scoring changes are required. To add caller `<name>`:

1. Drop `callers/<name>/{env.sh, run.sh, normalize.py}`. `run.sh` consumes the
   fixed env-var contract (`SAMPLE, R1, R2, REFERENCE, TE_LIBRARY,
   REPEATMASKER, OUTDIR, THREADS` plus its `[callers.<name>]` block), runs the
   caller, and produces `<OUTDIR>/calls.normalized.tsv` via its `normalize.py`
   using `lib/calls.py` (common schema:
   `chrom position te_family tsd strand status caller sample`).
   Long-read datasets (`read_type = "long"`) export `READS` (one FASTQ) and
   `READ_TYPE` (`ont`/`ont-hq`/`hifi`/`clr`) instead of `R1`/`R2`; see
   `callers/relocate3-longread/` (`relocaTE3 run-all --read-type`).
2. Register it under `[callers.<name>]` in `config/benchmark.toml` with
   `enabled = true`.
3. If it needs extra env vars, extend `ADAPTER_ENV_MAP` in
   `pipeline/config_env.py` and list each new variable in `CALLER_VARIABLES`
   in `pipeline/run_benchmark_array.sh` (`tests/test_config_env.py` checks).

## Testing

```bash
pixi run --manifest-path env/benchmark/pixi.toml \
  python -m unittest discover -s tests -v
```

## Multi-dataset design

See
[`docs/2026-07-28-multi-dataset-benchmark-integration.md`](docs/2026-07-28-multi-dataset-benchmark-integration.md)
for the output-isolation contract, full reference-TE annotation conversion,
TE-taxonomy scoring, TSD provenance, validation, and operational cautions.
