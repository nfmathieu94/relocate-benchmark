# RelocaTE3 long-read L8 (1fa4314) on ricetelib_lr

Run id: `2026-12-17-longread-l8`

## Why this run

RelocaTE3 PR #80 ("long-read L8", merged as `1fa4314`) removes long-read "ghost"
false calls: reads supporting one true insertion were re-counted at paralogous
repeat copies of the same TE, producing extra calls. This run measures the L8
long-read caller on the simulated long-read panel with known truth, so its
accuracy and cost can be compared with the pre-L8 long-read caller.

## How it differs from earlier runs

- Caller: `relocate3-longread-l8` = RelocaTE3 `1fa4314d2471f64b2b4865ff5ffe36f6a24b3875`
  (checkout `RelocaTE3_jason/RelocaTE3-bench-1fa4314`, clean at submit per
  r3-longread), `relocaTE3 run-all --read-type <platform> --consensus-engine abpoa`.
- Pre-L8 baseline: `relocate3-longread` on RelocaTE3 `2dcbaac` (2026-12-05 run of the
  same 18 samples), saved 2026-12-19 at tier legacy as bundle
  `ricetelib_lr/relocate3-longread/2dcbaac` (run record
  `2026-12-05-longread-ricetelib-lr-2dcbaac`).
- Same dataset, truth and scoring as the pre-L8 run: `ricetelib_lr`, match window
  10 bp, `tsd-interval` coordinate policy (from `config/benchmark.longread.toml`).

## What it should determine

Whether L8 raises long-read precision on simulated data without losing recall, by
platform (ONT-HQ, HiFi) and coverage (5/15/30x), and what it costs in runtime and
memory. The headline metric is F1 per dataset, as scored by `bench` from stored calls.

## Datasets and callers

Derived from the bundles listed in `run.toml`: `bench run show 2026-12-17-longread-l8`.

- `ricetelib_lr`: 18 samples (ONT-HQ and HiFi × 5/15/30x × 3 replicates), simulated
  by data-sim (`make_simulation_new/results/riceTElib_lr_benchmark`).
- `real_ont` (truth = false): the 5 real ONT lines A119, A123, EG4, HEG4, NB (array
  33257595, all completed), saved 2026-12-18 as truthless bundle
  `real_ont/relocate3-longread-l8/1fa4314` (no scores). Non-reference calls: A119 486,
  A123 444, EG4 854, HEG4 667, NB 4 (NB is the negative control). They are compared
  by concordance with short-read RelocaTE3 and RelocaTE2 on `real_illumina`, not by truth.

## Notes

- SLURM: arrays 33257513 (ricetelib_lr, tasks 18-35) and 33257595 (real_ont, tasks
  5-9), partition epyc, submitted 2026-12-17 by r3-longread from the main checkout;
  all 23 tasks COMPLETED with exit 0.
- These arrays ran with the pre-leaderboard array script, so no
  `caller_version.json` exists; the version, clean state and caller git rev are passed
  explicitly to `bench save`, from r3-longread's provenance note.
- **HiFi 30x caveat** (`hifi_cov30x_rep1-3`): the generation job hit its 48 h limit
  after pooling reads, before writing its QC files. data-sim verified the reads intact
  (gzip -t; 739,469 / 739,130 / 739,386 reads, about 29.7x of 373.2 Mb; all 8
  components at intended proportions) and finalized them with `.complete`,
  `component_manifest.tsv` and `FINALIZED_NOTE.txt`. `observed_support.tsv` and
  `panel_summary.tsv` are absent, so these three samples have no origin-support QC,
  unlike the other 15. The user accepted them as-is on 2026-12-17. Their reference
  controls are being rebuilt (jobs 33266040, 33266064, 33266042); the benchmark does
  not read reference controls.
- r3-longread's own concordance analysis (its re-implementation of tsd-interval at
  10 bp, 15 non-HiFi-30x samples): pooled precision 0.815 -> 0.982, recall
  0.631 -> 0.630, F1 0.711 -> 0.767. Official numbers in this record come from `bench`.
- Official results (bench, 2026-12-18): all 18 samples precision 0.796 -> 0.983,
  recall 0.671 -> 0.670, F1 0.728 -> 0.797 (ONT-HQ F1 0.738 -> 0.797; HiFi
  0.719 -> 0.797); 15 non-HiFi-30x samples match r3-longread exactly. Pre-L8 values
  come from the pipeline's `reports/longread/datasets/ricetelib_lr` tables (same scorer).
- Runtime: median wall 1112 -> 1270 s/sample (+14%), peak RSS 6.61 -> 6.57 GB.
  Measured but unexplained: r3-longread has no runtime expectation for L8 and has not
  profiled it, and node mix/load could contribute.
- Intermediates: the ~73 GiB under `runs/longread/ricetelib_lr/relocate3-longread-l8`
  (mostly the long-read BAMs) were pruned on 2026-12-19 with `bench prune --dataset
  ricetelib_lr` (user approval relayed by the orchestrator; r3-longread had copied the
  non-BAM tables first). The 5 real_ont run dirs (about 160 GiB) are kept.
