# Runtime reporting: CPU-hours with node type (2026-12-21)

User decision (relayed by the orchestrator, 2026-12-21): report runtime as **CPU-hours**,
with a node-type note per tool, not as wall time alone.

## Rule

- **CPU-hours per sample** = allocated CPUs × wall time. Every caller in this benchmark
  ran with **8 CPUs per sample** (the `#SBATCH --cpus-per-task=8` of
  `pipeline/run_benchmark_array.sh`), so CPU-hours = 8 × wall hours. Wall time comes
  from the `time -v` rows in each bundle's `resources.tsv`.
- **Node type, stated with every runtime:**
  - **epyc** (AMD EPYC, 256-core nodes): RelocaTE2 and all RelocaTE3 runs (short and long
    read, checkpoint-213a0df, real data).
  - **highclock** (faster single cores): TEMP2, TLDR, TELR. They were placed there
    because epyc's queue was weeks long.
  - Because highclock cores are faster, CPU-hours on highclock are not directly
    comparable with epyc CPU-hours. Comparisons across that line favour the competitors
    and are labelled as such.
- **Memory** is shown as the peak RSS used. The ceilings differed (64 GB for RelocaTE2/3
  and TELR, 32 GB for TEMP2 and TLDR), but no run came near its ceiling.
- Accuracy metrics are not affected by any of this.

## Table (from stored bundles; TLDR from its one-sample report until its bundle exists)

| Dataset | Caller (bundle) | Node | Samples | CPU-h per sample, median (8 CPU x wall) | CPU-h total | Peak RSS max |
|---|---|---|---|---|---|---|
| mping | relocate2/2.0.1 | epyc | 7 | 8.62 | 59.2 | 6.5 GB |
| mping | relocate3-blat-bwa/213a0df | epyc | 9 | 4.58 | 42.5 | 6.7 GB |
| mping | relocate3-blat-bwaaln/213a0df | epyc | 9 | 4.12 | 37.9 | 6.7 GB |
| mping | relocate3-bowtie2-bwa/213a0df | epyc | 9 | 3.55 | 38.9 | 6.7 GB |
| mping | relocate3-bwa-bwa/213a0df | epyc | 9 | 4.14 | 41.3 | 6.7 GB |
| mping | relocate3-minimap2-minimap2/213a0df | epyc | 9 | 5.63 | 54.6 | 6.7 GB |
| real_illumina | relocate3-blat-bwaaln/2dcbaac | epyc | 22 | 8.39 | 209.4 | 7.0 GB |
| real_ont | relocate3-longread-l8/1fa4314 | epyc | 5 | 25.33 | 182.3 | 19.3 GB |
| ricetelib | relocate2/2.0.1 | epyc | 7 | 47.70 | 398.6 | 6.5 GB |
| ricetelib | relocate3-blat-bwa/213a0df | epyc | 9 | 50.68 | 485.1 | 19.2 GB |
| ricetelib | relocate3-blat-bwaaln/213a0df | epyc | 9 | 51.21 | 494.3 | 19.2 GB |
| ricetelib | relocate3-bowtie2-bwa/213a0df | epyc | 9 | 5.01 | 47.3 | 6.7 GB |
| ricetelib | relocate3-bwa-bwa/213a0df | epyc | 9 | 4.88 | 53.7 | 6.7 GB |
| ricetelib | relocate3-minimap2-minimap2/213a0df | epyc | 9 | 6.85 | 69.0 | 6.7 GB |
| ricetelib | temp2/1.0.3 | highclock | 9 | 3.36 | 33.7 | 6.7 GB |
| ricetelib_divergence | relocate2/2.0.1 | epyc | 52 | 50.15 | 2907.9 | 6.5 GB |
| ricetelib_divergence | relocate3-blat-bwa/213a0df | epyc | 54 | 48.12 | 2939.3 | 19.8 GB |
| ricetelib_divergence | relocate3-blat-bwaaln/213a0df | epyc | 54 | 47.87 | 2886.5 | 19.8 GB |
| ricetelib_divergence | relocate3-bowtie2-bwa/213a0df | epyc | 54 | 4.97 | 294.2 | 6.7 GB |
| ricetelib_divergence | relocate3-bwa-bwa/213a0df | epyc | 54 | 5.40 | 320.4 | 6.7 GB |
| ricetelib_divergence | relocate3-minimap2-minimap2/213a0df | epyc | 54 | 6.78 | 425.7 | 6.7 GB |
| ricetelib_lr | relocate3-longread-l8/1fa4314 | epyc | 18 | 2.82 | 53.1 | 6.3 GB |
| ricetelib_lr | relocate3-longread/2dcbaac | epyc | 18 | 2.47 | 49.4 | 6.3 GB |
| ricetelib_lr | tldr/46d9718 (one sample, no bundle yet) | highclock | 1 | 2.37 | 2.37 | 6.6 GB |

The table was generated from `results/bundles/*/*/*/resources.tsv` on 2026-12-21. The
RelocaTE2 bundles have 7 of 9 (ricetelib, mping) and 52 of 54 (ricetelib_divergence)
resource rows, the recorded recovery exceptions. TELR will be added when its run
(job 33426165) completes.
