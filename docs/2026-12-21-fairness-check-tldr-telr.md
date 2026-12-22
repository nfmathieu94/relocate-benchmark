# Fairness check: TLDR and TELR on ricetelib_lr (2026-12-21)

User request (relayed by the orchestrator, 2026-12-21): a read-only check of why the
competitor long-read callers have low recall, from saved files only (the 18-sample TLDR
bundle `ricetelib_lr/tldr/46d9718`, its run dirs, TLDR's tables and logs; TELR's
one-sample run). No Slurm, reruns, tuning, or changes to bundles, datasets, truth or scoring.
The script is `scripts/fairness_check_tldr.py`, run from the main checkout with the
benchmark env.

## Conclusion

- **TLDR's low recall is largely by design, but a setup factor cannot be ruled out.**
  - **By design:** TLDR misses most low-allele-fraction (somatic) and 5x insertions. Its
    documented `-m/--minreads` default is 3 supporting reads.
  - **Unexpected:** it also misses 32% of HOMOZYGOUS insertions (recall 0.675 vs L8 0.992)
    and 69% of 1-5 kb insertions. 4,278 of the 5,895 missed insertions never became a
    TLDR candidate, and 1,519 were candidates whose consensus build failed
    (`LengthIns` 0).
  - **Setup divergence:** our TLDR environment does not follow TLDR's own `tldr.yml` pins
    (MAFFT 7.526 vs 7.490; numpy 2.4.6 vs 1.22.3; minimap2 2.31 vs 2.24; pysam 0.24 vs
    0.18; scikit-learn 1.9 vs 1.0.2). TLDR's README warns that "different versions of
    MAFFT may yield different results".
  - **Warranted:** a control rerun of ONE sample with TLDR's own pinned environment (same
    parameters, so not tuning) to separate design from setup. Not done here; it needs
    approval.
- **TELR's low recall (0.054 on one sample) is by design.** TELR calls Sniffles 1.0.12 with
  no `-s` (`TELR_sv.py`: `sniffles -n -1 --threads N -m BAM -v VCF`), so Sniffles' default
  `--min_support 10` reads applies. At 15x most heterozygous and somatic insertions have
  fewer than 10 supporting reads. Our TELR environment matches TELR's own `envs/telr.yml`
  for every core tool (Sniffles 1.0.12, NGMLR 0.2.7, RepeatMasker 4.0.7, samtools 1.9,
  Python 3.6.10, wtdbg 2.5; only Flye 2.9.2 vs 2.8.3 and minimap2 2.28 vs 2.22 differ).
  No rerun is warranted for setup reasons.

## 1. Our settings vs the documentation

| Setting | Ours | TLDR documentation (README @46d9718) |
|---|---|---|
| Input | minimap2 BAM (`map-ont` / `map-hifi`), sorted and indexed | "assuming reads aligned to hg38 using minimap2"; no extra minimap2 flags documented |
| `-e` library | benchmark library as `>Superfamily:Subfamily` | header "formatted as `>Superfamily:Subfamily`" |
| `-r` | MSU_r7 with `.fai` | "expects a samtools index" |
| `-m/--minreads` | default 3 | default 3 |
| `--min_te_len` / `--max_te_len` | 80 / 16547 (library length range; user decision before any run) | defaults 200 / 10000 |
| other options | defaults | — |
| version | commit 46d9718 (last tag 1.2.2 is 32 commits older) | — |
| environment | pixi lock: MAFFT 7.526, minimap2 2.31, numpy 2.4.6, pysam 0.24.1, scikit-learn 1.9.1, bx-python 0.16, exonerate 2.4.0 | `tldr.yml`: MAFFT 7.490 (README recommends 7.480), minimap2 2.24, numpy 1.22.3, pysam 0.18.0, scikit-learn 1.0.2, bx-python 0.8.13, exonerate 2.4.0 |

TLDR's filters (source `assign_filter`, 46d9718):
- `ShortIns` = consensus insertion length < `--min_te_len`;
- `NoFamily` / `NoTEAlignment` = no match to the library;
- `UnmapCoverNA` = no unmapped consensus;
- `LeftFlankSize` / `RightFlankSize` = flank length outside 0.5-2 × `--flanksize`;
- `NonRemappable` = the consensus does not remap.

## 2. Where TLDR's missed insertions went (18 samples, 9,000 truth events, 10 bp window)

- never a TLDR candidate (no table row within 100 bp): 4278
- (of missed) also missed by L8: 2955
- filtered candidate: consensus failed (LengthIns 0): 1519
- filtered candidate: filtered with an insertion: 65
- PASS row nearby but not matched (family or >10 bp): 33

Most of the "consensus failed" rows carry the same 6 filters together (LeftFlankSize,
ShortIns, NonRemappable, UnmapCoverNA, NoFamily, NoTEAlignment): TLDR clustered reads at
the site but built no insertion consensus (`LengthIns` 0).

## 3. Recall breakdowns (TLDR vs RelocaTE3 L8, same truth, 10 bp)


### Recall by biological_class: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| heterozygous | 1800 | 0.477 | 0.911 |
| homozygous | 1800 | 0.675 | 0.992 |
| somatic_insertion | 5400 | 0.191 | 0.483 |


### Recall by inserted_length: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| 1-5kb | 2934 | 0.186 | 0.691 |
| 200-499 | 2250 | 0.492 | 0.628 |
| 500-999 | 1224 | 0.237 | 0.632 |
| <200 | 684 | 0.582 | 0.687 |
| >=5kb | 1908 | 0.400 | 0.706 |


### Recall by library_classification: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| DNAauto/CACTA | 180 | 0.122 | 0.628 |
| DNAauto/Helitron | 72 | 0.236 | 0.569 |
| DNAauto/MLE | 126 | 0.341 | 0.659 |
| DNAauto/MULE | 180 | 0.339 | 0.583 |
| DNAauto/PILE | 72 | 0.569 | 0.722 |
| DNAauto/POLE | 72 | 0.472 | 0.792 |
| DNAauto/hAT | 144 | 0.271 | 0.681 |
| DNAnona/CACTA | 630 | 0.332 | 0.725 |
| DNAnona/CACTG | 90 | 0.300 | 0.522 |
| DNAnona/Helitron | 828 | 0.207 | 0.705 |
| DNAnona/MLE | 144 | 0.139 | 0.715 |
| DNAnona/MULE | 594 | 0.249 | 0.643 |
| DNAnona/MULEtir | 126 | 0.563 | 0.667 |
| DNAnona/PILE | 162 | 0.302 | 0.735 |
| DNAnona/POLE | 54 | 0.185 | 0.407 |
| DNAnona/Tourist | 72 | 0.292 | 0.597 |
| DNAnona/hAT | 756 | 0.319 | 0.640 |
| LINE/unknown | 900 | 0.163 | 0.666 |
| LTR/Copia | 900 | 0.373 | 0.700 |
| LTR/Gypsy | 900 | 0.401 | 0.716 |
| MITE/Stow | 630 | 0.470 | 0.638 |
| MITE/Tourist | 468 | 0.556 | 0.652 |
| SINE/unknown | 900 | 0.534 | 0.642 |


### Recall by coverage: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| cov15x | 3000 | 0.364 | 0.706 |
| cov30x | 3000 | 0.490 | 0.868 |
| cov5x | 3000 | 0.182 | 0.437 |


### Recall by platform: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| hifi | 4500 | 0.334 | 0.668 |
| ont-hq | 4500 | 0.356 | 0.673 |


### Recall by expected_vaf: TLDR vs RelocaTE3 L8

| Group | n | TLDR recall | L8 recall |
|---|---|---|---|
| 0.05 | 1800 | 0.059 | 0.248 |
| 0.1 | 1800 | 0.163 | 0.482 |
| 0.2 | 1800 | 0.351 | 0.718 |
| 0.5 | 1800 | 0.477 | 0.911 |
| 1.0 | 1800 | 0.675 | 0.992 |

## 4. TELR (one sample, ont-hq_cov15x_rep1)

- 27 calls, all true: precision 1.000, recall 0.054, F1 0.102.
- TELR's JSON has exactly 27 non-reference records, so nothing was lost in normalization.
- TELR's intermediates (the Sniffles VCF) were removed by TELR itself (no `-k`), so the
  candidate funnel cannot be reconstructed from saved files.
- The cause above (Sniffles' default `--min_support 10`) comes from TELR's source and
  `sniffles --help` in the pinned environment.

## 5. Recommendations (for the user; nothing done)

1. **TLDR control (recommended):** build a second pixi env pinned to TLDR's own
   `tldr.yml` versions (MAFFT 7.490, minimap2 2.24, numpy 1.22.3, pysam 0.18.0,
   scikit-learn 1.0.2, bx-python 0.8.13) and rerun ONE sample (ont-hq_cov15x_rep1) with
   identical parameters.
   - If recall rises clearly, rerun all 18 in that environment and replace the bundle
     (a new version label).
   - If not, the current result stands as TLDR's design.
   - This matches the author's documented environment; it is not tuning.
2. **TELR:** no setup rerun. Decide the full-set question on cost and value (Sniffles'
   default limits recall at low coverage by design).
3. **Reports:** state per-class recall (somatic and heterozygous vs homozygous) beside the
   headline F1, so readers see why each caller loses recall.

## 6. Result of the TLDR control rerun (2026-12-22)

One-sample control (user approval relayed by the orchestrator):
- **What ran:** ricetelib_lr ont-hq_cov15x_rep1, rerun in `env/callers/tldr-authorpins`.
  That environment pins TLDR's own `tldr.yml`: MAFFT 7.490, minimap2 2.24, numpy 1.22.3,
  pysam 0.18.0, scikit-learn 1.0.2, scipy 1.8.0, bx-python 0.8.13; lock `87f8f3cb…`.
- **Same as the benchmark run:** TLDR commit 46d9718, inputs and parameters (80-16547 bp,
  `-m 3`). The reads were remapped with minimap2 2.24.
- **Job:** 33443377, 18 min, 13.3 GB peak; checkout 7790c64.
- **Output:** its own run dir `runs/longread/ricetelib_lr/tldr-authorpins/ont-hq_cov15x_rep1`.

| Environment | Calls | 10 bp P / R / F1 | 100 bp F1 | TLDR table rows / PASS / consensus failed |
|---|---|---|---|---|
| benchmark (`env/callers/tldr`) | 198 | 0.975 / 0.386 / 0.553 | 0.562 | 290 / 198 / 87 |
| author-pinned (`tldr-authorpins`) | 198 | 0.975 / 0.386 / 0.553 | 0.562 | 290 / 198 / 87 |

The normalized calls are identical line for line.

**Conclusion:** the dependency drift has no effect on TLDR's output for this sample. TLDR's
low recall is by design (read-support threshold, consensus building, defaults made for
long human retrotransposons), not a setup problem. No rerun of the 18 samples is
warranted for setup reasons; the benchmark TLDR bundle stands.
