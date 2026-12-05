# Long-read RelocaTE3 benchmark — implementation plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** Run RelocaTE3 long-read (`run-all --read-type`) on the simulated
riceTElib long-read panel and on real ONT lines, run short-read R3 on the
lines' Illumina libraries, compare real lines by concordance, and add a
dashboard tab comparing long-read and short-read R3 (accuracy, time, memory),
without re-running or overwriting any existing short-read job.

**Architecture:** extend the harness with per-dataset `read_type` /
`callers` / `truth`, single-file long-read manifests and a long-read adapter;
everything new runs from `config/benchmark.longread.toml` with its own
`runs/longread` and `reports/longread`; a new concordance script for
truthless real data; a new Streamlit page.

**Tech Stack:** bash + SLURM, Python 3.12 (unittest; pixi env
`env/benchmark`), Streamlit + plotly, RelocaTE3 (pixi) at main `2dcbaac`.

Design: `docs/plans/2026-12-05-longread-benchmark-design.md` (approved 2026-12-05).

---

## Fixed facts

| Name | Value |
|---|---|
| Worktree | `/rhome/nmath020/bigdata/github/github_tools/RelocaTE/relocate_benchmark/relocate-benchmark-longread`, branch `feat/longread-benchmark` from main `5775e92` |
| Tests | `pixi run --manifest-path env/benchmark/pixi.toml python -m unittest discover -s tests -v` (single file: `... python -m unittest tests.test_x -v`) |
| Task enumeration | `pipeline/config_env.py:264-284` (dataset -> every enabled caller -> manifest row); env map `ADAPTER_ENV_MAP` `:73-91`; `CALLER_VARIABLES` allowlist `pipeline/run_benchmark_array.sh:85-88` (enforced by `tests/test_config_env.py:543-553`) |
| Manifest reader | `lib/panel.py:77-112` (requires `coverage`, `r1`, `r2`; `panel_path` `:115-120` refuses absolute paths and `..`) |
| Submit | `pipeline/submit_benchmark.sh` (index check `:117-126`, truth export `:156-167`, gzip check `:196-217`, sbatch `:274-289`) |
| Array task | `pipeline/run_benchmark_array.sh` (truth required `:59-63`; `time -v` `:99-101`; normalize `:104`; score `:111`; resources `:121-127`) |
| Aggregate | `pipeline/aggregate.sh` (`combine_reports.py`, `compare_callers.py`, `make_report.R`; `reports/datasets.tsv` `:62-72`) |
| Dashboard | Streamlit, `dashboard/app.py`, pages `dashboard/pages/NN_*.py`, loaders `dashboard/data/{loaders,validation,transforms}.py`, plots `dashboard/plots/`, UI test `tests/test_dashboard_ui.py:19-25`, docs `docs/dashboard.md` |
| Hash guard | `config/checkpoint-213a0df.source.json` (`benchmark_sha256` of shared files; `tests/test_checkpoint_source_manifest.py`); re-pin when a listed file changes, same key set |
| RelocaTE3 | detached checkout `/rhome/nmath020/bigdata/github/github_tools/RelocaTE/RelocaTE3_jason/RelocaTE3-bench-2dcbaac` at `2dcbaac` (created in Task 0), its own pixi env (`pixi install` + `-e blat`) |
| Sim panel | `/bigdata/wesslerlab/shared/Rice/Nathan/rice/make_simulated_genome/make_simulation_new/results/riceTElib_lr_benchmark` (`panel_manifest.tsv`: `sample platform coverage replicate reads control_reads`; sample names repeat across platforms -> benchmark sample = `<platform>_<sample>`); reference/te_library/repeatmasker/te_name as `[datasets.ricetelib]` in `config/benchmark.toml:20-28` (full MSU_r7, 12 chr, `.mmi` present) |
| Short baseline | `reports/checkpoint-213a0df/datasets/ricetelib/` (read-only) |
| Real ONT | `/rhome/nmath020/bigdata/nanopore_data/all_fq_final/concat_fq/{HEG4,A119,A123}.ont.fq.gz`; `/rhome/nmath020/bigdata/nanopore_data/UCD_03.16.2026_EG4_NB/concat_fq/{EG4,NB}.ont.fq.gz` (R10.4.1 sup -> `ont-hq`) |
| Real Illumina | `/bigdata/stajichlab/nmath020/pop2_and_pop3_analysis/find_TE/fq_input/trim/<lib>_trim_R{1,2}.fastq.gz`, libs from `find_TE/samp_files/all_trimmed_samples.csv`: HEG4_1-4, A119_{0,1,1.2,1.3,2,2.2}, A123_{0,1,1.2,2}, EG4_1-4, NB_1-4 (22) |
| Real reference | `find_TE/genome/MSU_r7.fa` (bwa + `.mmi` + `.fai` present), RM `find_TE/repeatmasker/test2_5.11.25/MSU_r7.fa.out` (mping/ping/pong), TE library `make_simulation_new/input/TE_lib/mping_superfam_header.fa` (= `[datasets.mping].te_library`) |
| RelocaTE2 real calls | `find_TE/relocate2_raw_mping_results_trim_new/<lib>/repeat/results/ALL.all_nonref_insert.characTErized.txt` (read-only) |

Rules: compute only via sbatch (never the login node); never bare `git
stash`; never submit with the default or checkpoint profile; a finished
task is never re-dispatched (it would overwrite its `time -v` resources);
reads are symlinked, never copied; commits end with
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and
`Claude-Session: https://claude.ai/code/session_01CT7G8cegsRz9swmwiAErPL`.

---

### Task 0: baseline and pinned RelocaTE3
Full unittest suite on a compute node; record counts. Create the detached
RelocaTE3 checkout at `2dcbaac` (`git -C <RelocaTE3 main checkout> worktree
add --detach ../RelocaTE3-bench-2dcbaac 2dcbaac`), `pixi install` and
`pixi install -e blat` there (sbatch or compute node); verify
`pixi run relocaTE3 run-all --help` lists `--read-type`. No commit.

### Task 1: per-dataset `read_type`, `callers`, `truth`
`lib/config.py` / `pipeline/config_env.py`: dataset keys `read_type`
(`short` default, or `ont`/`ont-hq`/`hifi`/`clr`/`long` = per-row platform),
`callers` (list; absent = every enabled caller, today's behaviour), `truth`
(bool, default true). Task enumeration skips caller/dataset pairs not
listed. TDD: (a) enumeration of every existing profile (`benchmark.toml`,
`checkpoint`, `dev`, `bisect`, `chr3fixes`, `full-aligners`) is byte-identical
to before (capture the current `config_env.py tasks` output per profile as
the expected value first); (b) a toy config with `callers` lists only those
pairs; (c) unknown read type / unknown caller name in `callers` is a clear
error. Commit.

### Task 2: single-file long-read manifests
`lib/panel.py`: rows for long-read datasets need `reads` (and `platform`
when `read_type = "long"`), not `r1`/`r2`; sample id `<platform>_<sample>`
when the dataset mixes platforms. Task lines carry the read file and the
platform (keep the short-read task line format unchanged). Submit's gzip
check validates one file for long-read rows; the array script exports
`READS`/`READ_TYPE` for long rows (add to `CALLER_VARIABLES`). TDD on toy
manifests (absolute path and `..` still refused; missing `reads` is an
error). Commit.

### Task 3: truthless datasets and index checks
`truth = false`: submit skips truth export; the array task runs the caller,
normalize and `time -v` resources but skips scoring; `aggregate.sh` /
`combine_reports.py` produce resources (and normalized-call listings) for
such datasets and leave them out of correctness tables without failing;
`datasets.tsv` gains a `truth` column (dashboard loaders tolerate it). Index
check by read type: long -> `.fai` + `.mmi`; short -> as today. TDD. Commit.

### Task 4: `relocate3-longread` adapter
`callers/relocate3-longread/{run.sh,normalize.py}` (reuse
`callers/relocate3/env.sh` by sourcing it): `relocaTE3 run-all --read-type
$READ_TYPE -1 $READS -g $REFERENCE -T $TE_LIBRARY --repeatmasker
$REPEATMASKER --consensus-engine abpoa --te-name $TE_NAME -n $SAMPLE -o
$OUTDIR/raw --threads $THREADS`; `.run_complete` skip as the short adapter;
abPOA requires AVX2 (refuse with a clear message when `/proc/cpuinfo` lacks
avx2). Output `$OUTDIR/raw/results/ALL.$TE_NAME.all_nonref_insert.characTErized.txt`
-> `calls.normalized.tsv` with `caller = relocate3-longread`. Register in
`ADAPTER_ENV_MAP`. Dashboard caller label: make `loaders.py` map
`relocate3-longread` to "RelocaTE3 long-read" (not the key-derived name).
TDD: adapter dry run with a stub `relocaTE3` on PATH (argument list),
normalize on a fixture characTErized file. Commit.

### Task 5: long-read profile and panels
`config/benchmark.longread.toml`: `[run]` work_root `runs/longread`,
report_root `reports/longread`, truth_root `truth/longread`; datasets
`ricetelib_lr` (read_type `long`, callers `["relocate3-longread"]`, panel
under `panels/ricetelib_lr`), `real_ont` (`ont-hq`, `["relocate3-longread"]`,
`truth = false`), `real_illumina` (`short`, `["relocate3-blat-bwaaln"]`,
`truth = false`); callers `relocate3-longread` and `relocate3-blat-bwaaln`
with `repo` = the pinned checkout. `scripts/build_longread_panels.py`:
writes `panels/<ds>/panel_manifest.tsv` + read symlinks (ricetelib_lr: from
the sim manifest, plus `truth_events.tsv` symlink; real_ont: 5 lines;
real_illumina: 22 libraries from `all_trimmed_samples.csv`); refuses to
overwrite a different existing link. `panels/` gitignored except a README.
TDD (toy inputs). Commit config, script, README; run the script.

### Task 6: real-line concordance
`scoring/concordance.py` (new file): inputs = normalized calls of
`real_ont`, `real_illumina`, and RelocaTE2 characTErized files (paths from
config key `relocate2_calls` on `real_illumina`: a template
`.../{library}/repeat/results/ALL.all_nonref_insert.characTErized.txt`).
Line of a library = text before the first `_`. Match: same chrom, normalized
family (reuse `scoring/score_calls._norm`), |pos diff| <= window, 1:1
greedy nearest. Windows 10 and 100. Outputs in
`reports/longread/concordance/`: `pairs.tsv` (line, set_a, set_b, window,
n_a, n_b, shared, a_only, b_only, jaccard) for long vs each library, long
vs library union, long vs each R2 library, R2 vs R3 per library, library vs
library; `nb_control.tsv` (caller, sample, nonref_calls). Hook into
`aggregate.sh` for the long-read profile only. TDD with toy call sets
(window edge, family mismatch, duplicate calls, empty sets). Commit.

### Task 7: dashboard tab
`dashboard/pages/06_long_vs_short.py`, transforms in
`dashboard/data/transforms.py`, figures in `dashboard/plots/longread.py`,
an optional loader for `reports/longread` (+ concordance tables) and the
checkpoint riceTElib tables (path from the long-read profile config). Two
sections: Simulated (recall/precision vs coverage by technology: short R3
@213a0df, ONT-HQ, HiFi; recall by biological class and TE group;
wall time and peak RSS vs coverage, short labeled "213a0df, before the
memory fix") and Real lines (concordance bars per line at 10/100 bp, R2
agreement, NB control, time/RSS per job). Missing long-read reports -> an
info message, not an error. Add to `PAGES` in `tests/test_dashboard_ui.py`
and fixtures; `docs/dashboard.md` Pages. TDD for transforms + page smoke.
Commit.

### Task 8: re-pin, docs, full suite
Re-pin `config/checkpoint-213a0df.source.json` `benchmark_sha256` for
changed listed files (same key set); confirm `verify_source.py` passes;
README "Long-read benchmark" section (profile, submit commands, panels);
full suite green. Commit.

### Task 9: smoke run (controller, sbatch)
`pipeline/submit_benchmark.sh --config config/benchmark.longread.toml
--dataset ricetelib_lr --sample ont-hq_cov5x_rep1` and `--dataset real_ont
--sample NB` (epyc). Check outputs, resources, normalized calls, scoring
for the sim sample; set long-read SBATCH memory/time from NB's `time -v`.
Record in the results note.

### Task 10: full runs (controller, sbatch)
`ricetelib_lr` (18), `real_ont` (5), `real_illumina` (22), each submitted
with `--config config/benchmark.longread.toml --dataset <ds>`; aggregate;
build the dashboard; check the tab with the real reports.

### Task 11: results note, review, merge
`docs/2026-12-xx-longread-benchmark.md` (what ran, numbers, caveats:
short-read sim @213a0df pre memory fix; real data has no truth); final
whole-branch review; ask the maintainer before merging into main (and
before any push).

---

## Implementation notes (2026-12-05, Tasks 1-8)

Where the build deviated from the task text above:

- **ricetelib_lr panel** is read in place from
  `make_simulation_new/results/riceTElib_lr_benchmark` (`panel_root` in the
  profile); there is no `panels/ricetelib_lr`. `build_longread_panels.py`
  builds only `panels/real_ont` and `panels/real_illumina`.
- **Long task line**: `dataset caller sample coverage replicate reads - read_type`
  (8 fields; literal `-` in the r2 slot because bash `read` collapses empty
  tab fields). Short lines are unchanged (7 fields). See `LONG_READ_R2` in
  `pipeline/config_env.py`.
- **Truthless publish**: a `truth = false` task runs `scoring/publish_calls.py`,
  which copies `calls.normalized.tsv` into the report dir with the `caller`
  column rewritten to the caller key (adapters write their own name, e.g.
  `relocate3`, which `combine_reports.py` would otherwise drop).
- **Long-read adapter** refuses a non-empty run dir without `.run_complete`
  (as the short adapter) instead of resuming: a resumed task's `time -v` would
  record only the remaining stages.
- **Concordance config** is a top-level `[concordance]` section
  (`long_dataset`, `short_dataset`, `long_caller`, `short_caller`,
  `relocate2_calls`, `windows`, `control_lines`), not a key on
  `real_illumina`. Outputs `reports/longread/concordance/pairs.tsv` (union rows
  list their input sets in a `members` column) and `control.tsv` (not
  `nb_control.tsv`). `aggregate.sh` runs it only when the section exists
  (`concordance.py --configured`).
- **Dashboard** paths come from a `[dashboard]` section of the long-read
  profile (`short_baseline`, `short_baseline_caller`); the page reads the
  profile directly (`RELOCATE_LONGREAD_CONFIG` overrides), not `--report-dir`.
- **Partition**: `run_benchmark_array.sh` and `aggregate.sh` already request
  `epyc` (AVX2, needed by abPOA) for every task; no per-read-type partition.
- **Checkpoint hash re-pin (Task 8)**: `config/checkpoint-213a0df.source.json`
  `benchmark_sha256` re-pinned for `pipeline/config_env.py`,
  `pipeline/run_benchmark_array.sh`, `pipeline/submit_benchmark.sh`,
  `pipeline/aggregate.sh`, `scoring/combine_reports.py` (same key set;
  `revision`/`source_sha256` unchanged). Previous manifest kept as
  `config/checkpoint-213a0df.pre-longread.source.json` (precedent:
  `pre-r2-recovery`, `pre-dev-replay`). Checkpoint behaviour is unchanged: its
  config has no `read_type`/`callers`/`truth`/`[concordance]` keys, so task
  enumeration is byte-identical (`tests/test_dataset_pairing.py` golden files),
  short task lines keep 7 fields, truth-dataset combine outputs are
  byte-identical (`tests/fixtures/combine_truth_golden`), and the short-read
  reference-index check is the same list. The only visible difference: a
  checkpoint aggregate now writes `datasets.tsv` with an extra `truth` column
  (`true`), which the dashboard loader accepts.
- **Submitting inside an interactive SLURM job**: set
  `SLURM_SUBMIT_DIR=$PWD` (repo root); `submit_benchmark.sh` changes into it.

### Final-review fixes (2026-12-05)

- **Concordance input**: `scoring/concordance.py` reads each sample's
  published `per_sample/<caller>/<sample>/calls.normalized.tsv`; a sample is
  present iff that file exists. The combined `calls.tsv` is no longer read
  (missing/stale before aggregation gave wrong zero-call rows).
- **head_to_head.tsv** groups by `platform` too (ONT-HQ and HiFi rows no
  longer collide). Short-read output is byte-identical (checked against the
  tracked `reports/checkpoint-213a0df` tables).
- **Fixed long read types** (`ont`, `ont-hq`, `hifi`, `clr`): `lib/panel.py`
  sets `platform = read_type`, so `real_ont` tables carry `platform=ont-hq`;
  a conflicting manifest `platform` is an error. `long` panels and short
  panels are unchanged.
- `submit_benchmark.sh --no-aggregate` hint includes `CONFIG`; `--help`
  dataset text is config-driven. Re-pinned `pipeline/submit_benchmark.sh` and
  `scoring/compare_callers.py` in `config/checkpoint-213a0df.source.json`.
- Dashboard page 06 lists configured real lines (panel manifest of
  `[concordance].long_dataset`) that have no concordance rows yet.
- Task 0's `pixi install -e blat` in the RelocaTE3 checkout is not needed:
  the short-read adapter takes BLAT from `callers/relocate3/blat-env`.
