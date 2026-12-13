# Long-read RelocaTE3 benchmark: results

**Recorded:** 2026-12-13 (America/Los_Angeles)
**Branch:** `feat/longread-benchmark` (worktree `relocate-benchmark-longread`)
**Design / plan:** `docs/plans/2026-12-05-longread-benchmark-design.md`, `docs/plans/2026-12-05-longread-benchmark.md`
**Profile:** `config/benchmark.longread.toml` (own `runs/longread`, `reports/longread`; no existing short-read job re-run)

## What ran

| Dataset | Caller (RelocaTE3) | Samples | Status |
|---|---|---|---|
| `ricetelib_lr` (simulated, 500-event riceTElib truth) | long-read, `2dcbaac` | 18: ONT-HQ + HiFi, 5/15/30x x 3 | done |
| `real_ont` (mPing) | long-read, `fad14a5` | HEG4, A119, A123, EG4, NB | done |
| `real_illumina` (mPing) | short-read BLAT/bwa-aln, `2dcbaac` | 22 libraries of the same lines | done |
| short-read riceTElib baseline | checkpoint `213a0df` (read-only) | 9 | reused |

Versions: the real ONT runs needed RelocaTE3 PR #79 (`fad14a5`, long-read
L7: duplicate-signature fix; skip placement/genotyping of calls lr-call
filtered). On 2dcbaac NB failed (duplicate signature id) and then needed
>100 GB and >24 h. `fad14a5` reproduces the 2dcbaac simulated results byte
for byte (checked on ont-hq and hifi cov5x_rep1, 11/11 results files each;
`/bigdata/stajichlab/nmath020/relocate3_fad14a5_sim_identity`).

## Simulated riceTElib (same truth as short-read)

| Technology | Cov | Recall | Precision | Wall h | Peak GiB |
|---|---|---|---|---|---|
| Short-read R3 (213a0df) | 5 | 0.367 | 0.995 | 1.97 | 5.3 |
| | 15 | 0.591 | 0.991 | 6.26 | 9.8 |
| | 30 | 0.718 | 0.988 | 12.37 | 19.2 |
| Long-read ONT-HQ | 5 | 0.441 | 0.832 | 0.11 | 5.5 |
| | 15 | 0.715 | 0.824 | 0.29 | 6.1 |
| | 30 | 0.865 | 0.803 | 0.61 | 6.1 |
| Long-read HiFi | 5 | 0.435 | 0.847 | 0.12 | 5.6 |
| | 15 | 0.699 | 0.794 | 0.32 | 6.1 |
| | 30 | 0.873 | 0.734 | 0.60 | 6.0 |

(means of 3 replicates; short-read memory is from 213a0df, before the
2026-10-29 trim-step fix that cut 30x peak to ~3.4 GB)

- Long reads find more at every coverage; hom/het are essentially complete
  from 15x (hom 0.997-1.000, het 0.98-0.99 vs short 0.86-0.89 at 30x).
  Somatic (CF 0.1/0.2/0.4 pooled) 0.78-0.79 at 30x vs 0.60.
- Precision is the weak point and falls with coverage. HiFi 30x rep1: all
  147 false calls are >1 kb from any truth event (none near-misses or
  duplicates); 104 `somatic_insertion`, 31 `other`, 12 heterozygous, many
  families. Likely mechanism: the fixed minimum support (2 reads) lets more
  low-fraction noise through as depth grows. RelocaTE3 follow-up:
  coverage-aware support / somatic threshold; the panel's reference-only
  control reads would measure it directly.
- 20x faster than short-read at 30x (0.6 h vs 12.4 h); memory flat ~6 GiB.

## Real rice lines (mPing; no truth)

Long-read (ONT) vs the union of each line's short-read libraries, 10 bp
window (100 bp gives the same within 1-2 calls):

| Line | Long | Short union (libs) | Shared | Long only | Short only | Jaccard | Same status (shared) |
|---|---|---|---|---|---|---|---|
| HEG4 | 724 | 707 (4) | 544 | 180 | 163 | 0.61 | 97% |
| A119 | 534 | 635 (6) | 395 | 139 | 240 | 0.51 | 93% |
| A123 | 455 | 501 (4) | 269 | 186 | 232 | 0.39 | 93% |
| EG4 | 917 | 750 (4) | 493 | 424 | 257 | 0.42 | 94% |
| NB (control) | 4 | 2 (4) | 2 | 2 | 0 | 0.50 | 1 of 2 |

- Short-read R3 vs RelocaTE2 on the same library: Jaccard median 1.00
  (min 0.97-1.00) on all 22 libraries: R3/R2 parity holds on real data.
- Short-read library vs library within a line: median Jaccard 0.69-0.90
  (min 0.49), so the libraries themselves differ substantially (different
  plants / depth); long vs one library is 0.48-0.66.
- NB: every caller finds the same 2 non-reference mPing calls (likely real
  in this NB stock vs the MSU7 reference); long reads add 2 low-support
  `other` calls (2 alt reads each).
- Long-only calls (139-424 per line) are unvalidated: real novel
  insertions short reads miss, or long-read false positives like the
  simulated ones. Next step: inspect a sample of long-only sites (read
  support, status, distance to reference mPing copies).

Resources (8 CPUs): ONT per line 2.1-6.5 h, 7.4-19.3 GiB (EG4 and NB are
37-45 GB FASTQs); Illumina per library 0.5-2.4 h, ~6.9 GiB. On real data
alignment + signature extraction dominate long-read time (~5 h of NB's
5.7 h; lr-signatures is single-threaded).

## Commands

```bash
SLURM_SUBMIT_DIR=$PWD CONFIG=config/benchmark.longread.toml bash pipeline/submit_benchmark.sh --dataset real_ont --no-aggregate
sbatch --export=ALL,CONFIG=config/benchmark.longread.toml,DATASET_SELECTION=full pipeline/aggregate.sh
bash pipeline/run_dashboard.sh   # page "Long vs short reads" (binds 127.0.0.1; use an SSH tunnel)
```

## Failures / issues

- RelocaTE3 2dcbaac could not run whole-genome ONT (fixed in PR #79);
  the failed NB run is kept at `runs/longread/real_ont/relocate3-longread/NB.failed-dupsig-20261206`.
- Inside an interactive SLURM job, `submit_benchmark.sh` needs
  `SLURM_SUBMIT_DIR=$PWD` (it cd's there).

## Next steps

- RelocaTE3: long-read precision at high coverage (support/somatic
  thresholds; reference-only control reads); faster lr-signatures.
- Inspect long-only real calls; add RILs as rows when wanted.
- Final R2 / R3 / other-tools dashboard for the release.
