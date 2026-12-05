# panels/

Real-data panels for the long-read profile (`config/benchmark.longread.toml`).
Generated; only this README is tracked.

| Panel | Rows | Contents |
|---|---|---|
| `real_ont/` | 5 lines (HEG4, A119, A123, EG4, NB) | `panel_manifest.tsv` (sample coverage replicate reads), `reads/<line>.ont.fq.gz` |
| `real_illumina/` | 22 trimmed libraries of the same lines | `panel_manifest.tsv` (sample coverage replicate r1 r2), `reads/<lib>/R{1,2}.fastq.gz` |

- Reads are symlinks to the original files, never copies.
- `coverage` is 0 on every row (real-data depth unknown; the dashboard needs an
  integer). `replicate` is 1 for ONT and 1..n per line for Illumina (CSV order).
- Illumina libraries come from `find_TE/samp_files/all_trimmed_samples.csv`;
  a library's line is its name up to the first `_`.
- The simulated panel (`ricetelib_lr`) is read in place from
  `make_simulation_new/results/riceTElib_lr_benchmark`; nothing is built here.

Rebuild (from the repo root; safe to rerun, refuses to replace a symlink that
points elsewhere):

```bash
pixi run --manifest-path env/benchmark/pixi.toml python scripts/build_longread_panels.py
```

Source folders and lines are CLI options (`--help`).
