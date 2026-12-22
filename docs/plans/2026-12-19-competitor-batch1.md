# Competitor callers: selection, pixi layout, batch 1 (revised plan)

Date: 2026-12-19 (revised the same day). Branch `feat/competitors-batch1`.

**What the user decided (relayed by the relocate-dev orchestrator):**
- Use standalone TEMP2 v1.0.3.
- Drop McClintock. The goal is a modern benchmark: current, popular TE callers, each
  run from its own current release.
- Keep the callers in pixi, with pinned versions and committed lockfiles.

**Not approved yet:** creating environments, installing tools, running callers, Slurm
jobs, the annotation job, editing the pinned array script.

**Fairness rules stay:** every caller gets the same reads, reference and TE library.
Parameters are fixed from each tool's documentation before any result exists.

## 1. Selection criteria (all checked from each tool's official repository)

| # | Criterion | Why |
|---|---|---|
| C1 | **In scope.** Individual resequencing reads vs a reference, a **user-supplied TE library**, non-reference insertion positions **with a TE family** | Scoring matches the family. Same inputs for every caller (RelocaTE3's task). |
| C2 | **Not organism-locked.** No human-only models, priors or bundled libraries | The benchmark is rice. |
| C3 | **Current.** A release or code commit in the last 3 years (since 2023-12), and it runs on current Python 3 (no py2.7-only) | "Up to date" |
| C4 | **Used.** About 25+ citations (Europe PMC count) or use in an independent published benchmark | "Popular" |
| C5 | **Reproducible.** Installable from conda-forge/bioconda or as a pinned source commit inside pixi; a container only if nothing else works | The user's pixi rule |

**Version rule.** Use the latest tagged release. When development has continued more
than 2 years past the last tag, pin the latest commit on the default branch instead,
and record both.

## 2. Candidates checked (2026-12-19)

Data come from the GitHub API (last push, latest release, stars, license), the
anaconda.org API (bioconda) and Europe PMC (citations).

| Tool | Reads | Last code / release | Cites | bioconda | C1 | C2 | C3 | C4 | C5 | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| **TEMP2** | short PE | 2026-08 / v1.0.3 (2026-06) | 53 | no | ✓ | ✓ | ✓ | ✓ (McClintock 2, TEforest benchmarks) | source + pixi deps | **Batch 1** |
| **TLDR** | long (ONT, PacBio) | 2025-07 code, 2026-03 data / 1.2.2 (2021) | 183 | no | ✓ (`-e` user TE fasta) | ✓ (human libs bundled, any lib accepted) | ✓ | ✓ | pip-from-git + bioconda deps | **Batch 1** |
| **TELR** | long | 2023-07 / v1.1 (2023-04) | 24 | 1.1 | ✓ | ✓ (Drosophila) | ✗ (just over 3 y) | ~ | bioconda | **Batch 1**, kept as instructed: the closest non-human long-read competitor; flagged as unmaintained since 2023 |
| Sniffles2 + TE annotation | long | 2026-10 / v2.8.1 | 574 | 2.8.1 | needs our annotation step | ✓ | ✓ | ✓ | bioconda | Batch 2: general-SV baseline (not a TE caller) |
| GraffiTE | long reads or assemblies | 2026-11 / v1.1.0.0 | 39 | no | ✓ | ✓ (maize, Drosophila) | ✓ | ✓ | Nextflow + official container only | Batch 2 (needs a container; pangenome-relevant) |
| INSurVeyor + TE annotation | short | 2025-08 / 1.1.3 | 36 | 1.1.3 | needs our annotation | ✓ (plants) | ✓ | ✓ | bioconda | Batch 2: short-read SV baseline |
| TrEMOLO | long + assembly | 2026-12 / v3.0.0-beta.1 | 23 | no | ✓ | ✓ | ✓ | ~ | unclear | Later (v3 is in beta) |
| RetroSeq | short | 2022-11 / v1.5 (2016) | 178 | no | ✓ | ✓ | ✗ | ✓ | source (Perl) | Optional "legacy" track |
| TEFLoN | short | 2021-03 / none | 79 | no | ✓ | ✓ | ✗ (py2.7) | ✓ | py2.7 only | Out (C3) |
| Jitterbug | short | 2017 / none | 30 | no | ✓ | ✓ | ✗ (py2.7) | ✓ | py2.7 | Out (C3) |
| ngs_te_mapper2 | short | 2023-02 / 1.0.2 (2021) | 26 | 1.0.2 | ✓ | ✓ | ✗ (just over 3 y) | ~ | bioconda | Optional legacy track |
| TEBreak | short | 2023-05 / 1.1 (2020) | 87 | no | ✓ | human-oriented | ✗ | ✓ | source | Out |
| TEPID | short | 2020 / 0.10 | 182 | 0.10 | ✓ | ✓ (Arabidopsis) | ✗ | ✓ | bioconda | Optional legacy track |
| ITIS | short | 2017 / none | 42 | no | ✓ | ✓ | ✗ | ✓ | source | Out (C3) |
| TEF | short | 2026-04 / v1.4 | 3 | no | ✗ (no TE library: library-free, reports TE ends, not families) | ✓ | ✓ | ✗ | source | Out (C1); fits a future library-free track |
| TEforest | short | 2026-03 / v0.1.0-rc.6 | n/a | no | needs per-organism training | ~ | ✓ | ✗ | source | Deferred (training on our truth would leak) |
| sTELLeR | long | 2024-11 / none | 10 | no | ✓ | human-validated | ✓ | ✗ | source | Watch |
| xTea, MELT, MEGAnE, DeepMEI, MEHunter, PALMER | — | — | — | — | — | ✗ human | — | — | (MELT: license gate) | Out (C2) |

**Finding.** Among short-read, library-based TE callers, **TEMP2 is the only one that
is both maintained and popular**. The other well-cited short-read tools (RetroSeq,
TEFLoN, TEPID, Jitterbug) are from 2016–2021, and two need Python 2.7. A modern
short-read comparison therefore needs the general insertion caller (INSurVeyor) as
a second, modern baseline.

## 3. Proposed batches

- **Batch 1:**
  - TEMP2 v1.0.3 (short read);
  - TLDR at commit 46d9718 (long read). Its last tag, 1.2.2, is from 2021 and 32
    commits behind; per the version rule, the latest commit is pinned and both are
    recorded;
  - TELR v1.1 (long read).
- **Batch 2, baselines (needs a decision):**
  - Sniffles2 + TE annotation (long read);
  - INSurVeyor + TE annotation (short read).
  - Both need one fixed annotation rule written before any run: RepeatMasker with the
    same safe library on the inserted sequence. The family is the one covering the most
    bases, and the insertion is kept if at least half of it is masked.
- **Batch 2/3:** GraffiTE, which needs its official container.
- **Optional legacy track:** RetroSeq, TEPID, ngs_te_mapper2, labelled as
  unmaintained. Only if the user wants historical baselines.

## 4. Pixi layout

```
env/callers/
  README.md              how to rebuild; version rule; update policy
  temp2/pixi.toml        deps from conda-forge/bioconda + task `fetch` (pinned clone)
  temp2/pixi.lock        committed
  temp2/src/             gitignored: TEMP2 at 01c126c (v1.0.3), checked by `fetch`
  tldr/pixi.toml         bioconda deps + pypi git dependency tldr @ 46d9718
  tldr/pixi.lock         committed
  telr/pixi.toml         bioconda telr ==1.1 (its recipe pins the 2021 dependency set)
  telr/pixi.lock         committed
```

- **One manifest and lockfile per tool, not one manifest with many environments:**
  - **Independent solves.** TELR pins a py3.6-era stack; TLDR needs py ≥ 3.8.
  - **Isolated provenance.** A tool's lock hash changes only when that tool changes.
    The bench records `lock_sha256` in each caller-version record (the hook already
    does this for RelocaTE3), so updating TLDR never changes TEMP2's provenance.
  - **Clean updates.** Updating one tool cannot quietly re-solve another.
- **Channels:** conda-forge, then bioconda. Platform: linux-64. Exact versions use
  `==`; the lockfile pins builds and hashes.
- **Source tools** (TEMP2: bash/Perl/R/Python scripts, not packaged):
  - The pixi task `fetch` clones at the pinned commit into `src/` and refuses
    if `git rev-parse HEAD` differs.
  - TEMP2's bundled binaries (bwa, bedtools, ...) are what its README says it uses;
    the pixi env supplies python3, R (r-base), perl, gawk and samtools ≥ 1.9.
- **Python tools from git** (TLDR): `[pypi-dependencies] tldr = { git = "...", rev =
  "46d9718..." }`. Locked to that commit. Other dependencies follow its `tldr.yml`
  (exonerate, mafft, minimap2, samtools/tabix, pysam, scikit-learn, bx-python).
- **Rebuilding from the repo:**
  - `pixi install --frozen --manifest-path env/callers/<tool>/pixi.toml`, plus
    `pixi run --manifest-path ... fetch` for source tools.
  - `--frozen` installs exactly the lock, never re-solving.
  - Each adapter's env.sh activates its environment with
    `pixi shell-hook --frozen`; no module or container is needed.
- **Updates:** only by an explicit `pixi update` (or a new pinned rev) on a branch.
  The new lock is committed, and the next run gets a new run record. That is a new
  caller version.
- **Where things live:** environments go under `env/callers/*/.pixi` on /bigdata
  (gitignored); the package cache goes on /scratch (pixi already redirects it).

## 5. Per-tool fixed parameters (from documentation, before any run)

- **TEMP2 v1.0.3, `TEMP2 insertion`.**
  - All defaults: `-M 2 -m 5 -U 0.8 -N 300`, fragment length estimated, no
    `-A/-T/-L/-S`.
  - `-I` is the reference's bwa index (the same one RelocaTE2 uses).
  - `-t` is a bed6 of reference TE copies, from one RepeatMasker run of the safe
    benchmark library on the reference. That run needs approval.
  - Call filter: support class `1p1` and frequency ≥ 0.1. This is the published default
    of the McClintock 2 benchmark; TEMP2's README asks for filtering without a rule. It
    is applied in normalize, so the raw output is kept.
- **TELR v1.1.**
  - All defaults (NGMLR, wtdbg2 assembly and polishing, 1 polishing round).
  - The documented presets: `-x ont` for ONT/ONT-HQ, `-x pacbio` for HiFi/CLR.
- **TLDR @ 46d9718.**
  - Reads are mapped with minimap2 (the TLDR README requires a minimap2-indexed
    reference and a BAM).
  - The minimap2 preset follows the platform: `map-ont` for ONT, `map-hifi` for HiFi.
  - `-e` is the safe benchmark library; all other options are defaults.
  - The exact command and the BAM step will be written into its adapter, test-first,
    once batch 1 is approved.
- **All tools.**
  - Every tool gets the same renamed TE library (`#`, `:`, `|` and similar → `_`) and a
    name map.
  - Position is the 1-based start of the reported interval.
  - `UNK` where a tool reports no TSD; `unknown` where it reports no genotype.

## 6. Install steps (each needs approval) and estimated cost

| Step | What | CPU / RAM / time | Disk |
|---|---|---|---|
| 1 | Write the 3 manifests; `pixi lock` (a solve only, nothing installed) | 1 / 2 GB / ~5 min each | KBs (lockfiles) |
| 2 | `pixi install --frozen` for temp2 (python, r-base, perl, gawk, samtools) + `fetch` (TEMP2 @ 01c126c) | 2 / 4 GB / 10–20 min | ~1.5 GB |
| 3 | `pixi install --frozen` for tldr (bioconda deps + pip build of tldr and bx-python) | 2 / 4 GB / 10–20 min | ~1.5 GB |
| 4 | `pixi install --frozen` for telr (bioconda telr 1.1: sniffles 1, ngmlr, wtdbg2, flye, RepeatMasker) | 2 / 4 GB / 15–40 min | ~3–4 GB |
| 5 | Smoke test each tool on its own bundled test data (TEMP2 `test/`, TELR `test/`) | 4 / 8 GB / < 30 min | < 1 GB |
| 6 | One RepeatMasker run of the safe library on MSU7 → bed6 for TEMP2 (Slurm) | 16 / 16 GB / 4–12 h | < 1 GB |
| 7 | One-sample runs: TEMP2 `ricetelib` cov15x_rep1; TELR and TLDR `ricetelib_lr` ont-hq_cov15x_rep1 (Slurm) | see below | see below |

**Cost per sample:**
- TEMP2: about 8 CPU, 16–32 GB, 6–12 h at 15x.
- TELR: about 16 CPU, 32–64 GB, 12–48 h at 15x (NGMLR dominates).
- TLDR: about 8–16 CPU, 16–32 GB, 2–8 h including minimap2 mapping.
- Temporary disk: 10–50 GB each, pruned after saving.

Total environment build is about 7 GB and under 1.5 h. Note that /bigdata is about 97%
full.

**Risks:**
- TELR's 2021 dependency stack may not solve on current channels. Fallback: the
  BioContainer, which needs approval.
- TEMP2's Python 3 port dates from 2024.
- TLDR has no recent tag.
- NGMLR runtime at rice scale.

## 7. Reporting

- Each bundle gets primary 10 bp scores (the headline and the ranking) and 100 bp locus
  scores beside them.
- Status accuracy is shown only for tools that genotype (TELR); TSD-exact only for
  tools that report TSDs (TEMP2, TELR, TLDR).
- One run record per run, with the tool version, lock hash, parameters and reason.

## 8. Done on this branch / not done

**Done:**
- The TEMP2 and TELR adapters, test-first.
- Shared parsers and TE renaming (`lib/competitor_calls.py`).
- McClintock removed.

**Not done (needs approval):**
- The TLDR adapter.
- The pixi manifests and lockfiles.
- The GFF/RepeatMasker → bed6 converter for TEMP2.
- Pipeline wiring: ADAPTER_ENV_MAP, plus `CALLER_VARIABLES` in the hash-pinned
  `pipeline/run_benchmark_array.sh` and its pin.
- Any install or run.

## 9. Environments built (2026-12-19, install steps 1–5, user approval relayed)

The environments were built locally inside the existing Slurm allocation; no new jobs.
Disk before the build: /bigdata had 11 TB free (97% used).

| Tool | Lock sha256 | Env size | Key versions resolved | Smoke test (its own bundled data) |
|---|---|---|---|---|
| TEMP2 | 2c88753f…ab8d5 | 11 GB (+323 MB src) | python 3.12.3, r-base 4.4.0, perl 5.32.1, BioPerl 1.7.8, gawk 5.4.2, bwa 0.7.18, samtools 1.21, bedtools 2.31.1 | pass: `test/` chr2L, 75 insertions, 73 s |
| TLDR | 2c028cbc… | 3.3 GB | python 3.11.18, minimap2 2.31, samtools 1.21, pysam 0.24.1, numpy 2.4.6, scikit-learn 1.9.1, exonerate 2.4.0, mafft 7.526, tqdm 4.70.2 | pass: `test/run_test.sh`, 1 L1 insertion with TSD, 80 s |
| TELR | 3530a8fd…30d6 | 8.1 GB | telr 1.1, python 3.6.10, sniffles 1.0.12, ngmlr 0.2.7, wtdbg 2.5, flye 2.9.2, minimap2 2.28, RepeatMasker 4.0.7, samtools 1.9, bcftools 1.9 | pass: `test/`, 1 jockey insertion (TSD GTATGG, 0/1), 52 s |

The environments are about 22 GB in total, against the plan's estimate of about 7 GB
(r-base, BioPerl and RepeatMasker's libraries are large).

**Surprises and fixes:**
- **TELR exits 1 after writing its results.** Its last step runs `conda env export --name
  TELR`, and pixi has no conda. Fix, without changing TELR: a `conda` shim
  (`callers/telr/bin/conda`, tested) that answers only that call, with the pixi env's
  package list. With it, TELR exits 0.
- **TELR's recipe resolves old tools:** RepeatMasker 4.0.7 (2017), samtools 1.9 and
  Python 3.6. That is the dependency set bioconda's telr 1.1 allows, and it is
  recorded in the lock.
- **TLDR at 46d9718 imports `tqdm`,** which its `tldr.yml` and `setup.py` omit. It was
  added to the manifest.
- **TLDR requires library headers `>Superfamily:Subfamily`** (README `-e`; the code
  splits on `:` into exactly two parts). The TLDR adapter must write
  `>{superfamily}:{safe_name}` (e.g. `Tourist:Os0004_Gaijin`) and score on the
  Subfamily column. The adapter is not built yet.
- **TEMP2 puts its bundled `bin/` last on PATH,** so the env's bwa, samtools and bedtools
  are the ones it runs. The real `insertion.bed` header has 15 columns (names differ
  from the README), which the parser handles. Column 4 can list several
  `name:start:end:strand` entries separated by commas; the first family is taken.

## 10. TLDR size window (decided 2026-12-19, before any TLDR run)

TLDR keeps insertions between `--min_te_len` 200 and `--max_te_len` 10000 bp by default.
In the riceTElib library, 38 of 500 elements are shorter than 200 bp (minimum 80) and 16
are longer than 10 kb (maximum 16547). The user chose Option A (relayed by the
orchestrator): set the window to the library's length range, `min_te_len = 80` and
`max_te_len = 16547`. This was decided from the library alone, before any TLDR result. It
is in `config/benchmark.longread.toml` [callers.tldr], and
`tests/test_longread_profile.py` checks it against the library file.

## 11. Failed samples: the pre-declared rule (user decision 2026-12-21)

This rule was fixed before any further results and applies to TELR, TLDR, TEMP2 and later
callers alike.
1. Setup failures (environment, inputs, scratch, adapter bugs) are fixed and rerun, and
   are not counted against the tool.
2. Failures within the tool's documented limits (crash on valid input, or no result within
   the stated time limit) count as zero calls (recall 0) and are scored, not dropped.
3. Every failed sample is listed with its cause and log tail.
4. Summaries show both the all-sample and the completed-samples-only result.

`bench save --failed-samples` implements it (incomplete bundles); see
`docs/leaderboard.md` "Failed samples". So far no sample has failed within a tool's limits:
TELR's two earlier failures were adapter bugs, fixed and rerun under rule 1.
