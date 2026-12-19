# Competitor batch 1: McClintock 2 harness, TEMP2, TELR (plan)

Date: 2026-12-19. Branch `feat/competitors-batch1`.

- **Scope.** The user approved, relayed by the relocate-dev orchestrator, planning and
  preparing exactly these three tools. That covers reading the documentation, adapters
  with tests, fixed parameters and this plan.
- **Not approved yet:** installing anything, running any caller, and any Slurm job.
- **Fairness.** Every caller gets the same reads, reference and benchmark TE library.
  Parameters are fixed here, before any result exists.

Documentation read (official only): the README of McClintock (bergmanlab/mcclintock at
1e1d993, plus its `config/temp2/*`, `internal/install.py` and `scripts/temp2/*`); the
TEMP2 README (weng-lab/TEMP2); TELR's README and `docs/01–03` (bergmanlab/TELR v1.1),
plus `src/telr/TELR_output.py` and `telr.py` for the output format and sample naming.

## Conventions for all three (fixed now, `lib/competitor_calls.py`)

- **Position.** The 1-based first base of the insertion interval the tool reports
  (BED/JSON start + 1). This is the same rule as RelocaTE2/3 (`chrom:start..end` →
  start). Scoring then applies the dataset's tsd-interval policy.
- **TE names.** McClintock forbids `# / - +` and similar characters. All benchmark
  names are `Name#Class/Family`. Every adapter writes the same safe library
  (`inputs/te_library.safe.fa`: the `#...` suffix dropped, other invalid characters
  replaced by `_`, collisions refused) and `inputs/te_name_map.tsv`. normalize.py maps
  names back, and scoring compares families as before.
- **TSD.** The tool's TSD when it reports one, else `UNK`.
- **Status.**
  - Only TELR reports a diploid genotype (Sniffles 1/1 → homozygous, 0/1 →
    heterozygous); everything else is `unknown`.
  - So status accuracy is not comparable across tools; detection metrics are.
- **TELR nested families** (`a|b`): the first listed family.

## Per tool

### 1. McClintock 2 (harness), tested first on ONE sample

- **Install.** `module avail` shows `mcclintock/2.0.0`. Its 12 component methods and
  their conda envs are pre-installed (read-only, `$MCCLINTOCKHOME`), so this needs
  no install if it runs. If its envs fail on the read-only prefix, the fallback is our
  own clone at 1e1d993 with `--install -m relocate2,temp2`. That fallback is an
  install and would need approval.
- **Version.** McClintock 2.0.0 (release 2021-09).
  - Caveat: its TEMP2 is pinned to 4d25d05 (2021-01-26), 30 commits before TEMP2's
    current v1.0.3. That leaves out the strand-assignment fixes (2021-10, 2025-04) and
    the `-U` fix (2026-06).
- **License.** A BSD-style license in the README; no download gate.
- **Fixed parameters.**
  - Untrimmed reads, no trimgalore, like every other caller.
  - `-k minimal`; McClintock's default post-processing filters.
  - Methods for the test: `relocate2,temp2`.
- **Reference TE annotation.** The benchmark library's names do not match our
  RepeatMasker `.out` (0 of 500 families shared). So run McClintock once with
  `--make_annotations` on the safe benchmark library, which is the documented default:
  RepeatMasker with the consensus library. The same annotation, converted to bed6,
  feeds TEMP2's `-t`.
- **Sample.** `ricetelib` `cov15x_rep1`. Reasons:
  - It is the main short-read leaderboard dataset.
  - Its 500-family library exercises the name mapping.
  - It is at middle coverage.
  - RelocaTE2 and RelocaTE3 (blat/bwa aln) results already exist for exactly this
    sample, so McClintock's `relocate2` output can be checked against our own
    RelocaTE2 adapter.
  - This one run is a feasibility and harness check. It is not a leaderboard bundle.
- **Expected cost (estimates).**
  - Annotation step: about 16 CPU, 16 GB, 4–12 h (RepeatMasker on 373 Mb).
  - Sample: about 8 CPU, 32 GB, 12–24 h. Our own RelocaTE2 took 6 h and 6.8 GB at
    15x, and McClintock adds its own bwa mapping.
  - Disk: 30–60 GB transient (BAM, McClintock's copies of the reads). Prune after saving.
- **Adapter.** `callers/mcclintock/{run.sh, env.sh, normalize.py, keep.txt}`.
  - It writes `calls.mcc-<method>.normalized.tsv` per method.
  - With one method it also writes `calls.normalized.tsv` (caller `mcc-<method>`).
- **Risks.**
  - Built for yeast, so scaling to rice is untested (RepeatMasker time, disk, snakemake
    5.32).
  - The module is a 2021 snapshot.
  - The temp2 component is an old TEMP2.

### 2. TEMP2 (short read), standalone

- **Install.** No module. Plan: a clone of weng-lab/TEMP2 at tag v1.0.3 (01c126c)
  into a tools dir. TEMP2 ships precompiled helpers, plus a small pixi env with its
  documented dependencies: python 3, samtools ≥ 1.9, bedtools, gawk. Needs approval.
- **Version.** v1.0.3 (2026-06-26).
- **License.** GPL-3.0; no gate.
- **Fixed parameters.** `TEMP2 insertion` with all defaults: `-M 2 -m 5 -U 0.8 -N 300`,
  fragment length estimated, no `-A/-T/-L/-S`. `-I` is the reference's bwa index, the
  one RelocaTE2 also uses. TEMP2 maps the reads itself.
- **Call filter.** McClintock 2's published default: support class `1p1` and
  frequency ≥ 0.1. It is applied in normalize.py; the native output stays unfiltered.
  - Why: the TEMP2 README asks users to filter low-support calls but gives no rule,
    and singletons are its de-novo/somatic class.
  - Consequence: low-frequency somatic truth events will mostly be missed by design.
    This will be reported per biological class.
- **Recommendation: standalone v1.0.3 rather than TEMP2 via McClintock**, because the
  McClintock pin is a 2021 pre-release with known strand bugs. Running the old one
  would be unfair to TEMP2. The McClintock test still runs its temp2 component on the
  one sample, for information only.
- **Dataset.** After a 1-sample check: `ricetelib` (9 samples), then `mping` (9). Both
  are short-read truth datasets, the same ones RelocaTE2/3 ran on.
- **Expected cost.** About 8 CPU and 16–32 GB. 2–6 h at 5x, 6–12 h at 15x, 12–24 h at
  30x (bwa mapping dominates). 10–40 GB transient per sample.
- **Adapter.** `callers/temp2/{run.sh, env.sh, normalize.py, keep.txt}`.
- **Risks.**
  - The Python 2 → 3 change in 2024.
  - The `-S` length-check default is described inconsistently (the TEMP2 help text
    differs from McClintock's comment); we use the default either way.
  - MITE families (short elements) are untested in TEMP2's paper.

### 3. TELR (long read)

- **Install.**
  - No module for telr or sniffles; ngmlr 0.2.7 and wtdbg2 2.5 modules exist.
  - Plan: the BioContainer for bioconda `telr` 1.1, pulled as a pinned apptainer image
    to `callers/telr/images/telr.sif`. This is the same pattern as the RelocaTE2
    containers, and it fixes the 2021 py3.6 dependency set (Sniffles 1.0.12,
    RepeatMasker, wtdbg2, flye).
  - The pull needs approval.
- **Version.** v1.1 (406a704, 2023-04).
- **License.** BSD-2-Clause; no gate.
- **Fixed parameters.**
  - All documented defaults: `--aligner ngmlr`, wtdbg2 assembly and polishing,
    `-p 1`, RepeatMasker family annotation.
  - The documented platform preset: `-x ont` for ONT/ONT-HQ, `-x pacbio` for HiFi and
    CLR.
  - minimap2 is offered but is not the default. I keep the default so nothing is tuned.
- **Dataset.** After a 1-sample check (`ricetelib_lr` `ont-hq_cov15x_rep1`):
  - `ricetelib_lr`: all 18 samples, the same as RelocaTE3 long-read L8;
  - `real_ont`: 5 lines, truthless, for concordance with short-read callers.
- **Expected cost.** About 16 CPU and 32–64 GB. 12–48 h at 15x; 30x is longer.
  NGMLR on a 373 Mb genome is the main cost. 20–50 GB transient. For comparison,
  RelocaTE3 L8 took a median of 21 min per sample.
- **Adapter.** `callers/telr/{run.sh, env.sh, normalize.py, keep.txt}`. Reads are
  staged as `inputs/<sample>.<ext>`, because TELR names its outputs after the reads
  file.
- **Risks.**
  - NGMLR runtime at rice scale.
  - The `pacbio` preset was designed for CLR, so HiFi may behave differently.
  - The 2021 container.
  - TELR was validated in Drosophila only.

## Reporting (10 bp and 100 bp)

- Each bundle gets both windows automatically:
  - `scores/` holds the primary 10 bp tsd-interval window, the headline and ranking;
  - `scores/locus/` holds the 100 bp locus window, shown beside it.
- The leaderboard ranks by 10 bp F1 per dataset; locus F1 is a second column.
- Status accuracy is shown only for tools that genotype; TSD-exact only for tools that
  report TSDs.
- Each run gets its own run record (`results/runs/<date>-<slug>/run.md`) with the
  version, install pin, parameters and the reason for the run.

## Not done yet (next, after approval)

- **Pipeline wiring.** Add `MCC_METHODS MCC_GFF MCC_TAXONOMY TEMP2_TE_BED` to
  `pipeline/config_env.py` ADAPTER_ENV_MAP and to `CALLER_VARIABLES`. The latter lives
  in `pipeline/run_benchmark_array.sh`, which is hash-pinned in
  `config/checkpoint-213a0df.source.json`, so the pin must be updated too. Also add
  disabled caller blocks to the configs.
- **A GFF→bed6 converter** for TEMP2's `-t`, written test-first.
- **Install** (module check, TEMP2 clone + pixi env, TELR image pull), the
  annotation job, then the 1-sample runs. Each needs its own approval.
