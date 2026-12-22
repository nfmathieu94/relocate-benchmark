#!/usr/bin/bash -l
#SBATCH --job-name=tldr_control
#SBATCH -p highclock
#SBATCH --cpus-per-task=8
#SBATCH --mem=32g
#SBATCH --time=12:00:00
#SBATCH -o logs/tldr_control.%j.log
# TLDR control rerun, ONE sample (user approval relayed by the orchestrator, 2026-12-21).
#
# Same TLDR commit (46d9718), same adapter (callers/tldr/run.sh), same inputs and the same
# parameters as the benchmark run of ricetelib_lr ont-hq_cov15x_rep1 (job 33355500), but in
# the environment pinned to TLDR's own tldr.yml (env/callers/tldr-authorpins: MAFFT 7.490,
# minimap2 2.24, numpy 1.22.3, pysam 0.18.0, scikit-learn 1.0.2, ...). minimap2 2.24 remaps
# the reads, so the BAM is regenerated in this environment. Purpose: separate TLDR's design
# from our dependency versions (docs/2026-12-21-fairness-check-tldr-telr.md).
#
# Writes its own run dir and reports, never the benchmark tldr run or bundle:
#   <bench>/runs/longread/ricetelib_lr/tldr-authorpins/<sample>/
#   <bench>/reports/longread/datasets/ricetelib_lr/{resources,per_sample}/tldr-authorpins/
#
# Usage: run from THIS checkout (it holds the adapter with TLDR_ENV_NAME and the env):
#   sbatch -o <bench>/logs/tldr_control.%j.log scripts/run_tldr_control.slurm <bench main checkout>
set -euo pipefail
echo "[$(date)] tldr control start (job ${SLURM_JOB_ID:-none} on $(hostname))"
BENCH="$(cd "${1:?main checkout path}" && pwd)"
SAMPLE="ont-hq_cov15x_rep1"
DATASET="ricetelib_lr"
CALLER="tldr-authorpins"

export SAMPLE READ_TYPE="ont-hq"
export READS="/bigdata/wesslerlab/shared/Rice/Nathan/rice/make_simulated_genome/make_simulation_new/results/riceTElib_lr_benchmark/reads/ont-hq/cov15x_rep1/reads.fastq.gz"
export REFERENCE="/bigdata/wesslerlab/shared/Rice/Nathan/rice/make_simulated_genome/make_simulation_new/input/ref_genome/MSU_r7.fa"
export TE_LIBRARY="$BENCH/cache/te_libraries/ricetelib_lr/library.fa"
export OUTDIR="$BENCH/runs/longread/$DATASET/$CALLER/$SAMPLE"
export THREADS="${SLURM_CPUS_PER_TASK:-8}"
export TLDR_MIN_TE_LEN=80 TLDR_MAX_TE_LEN=16547
export TLDR_ENV_NAME="tldr-authorpins"
export ADAPTER_DIR="callers/tldr"
unset COMPETITOR_ENV_ROOT   # use this checkout's env/callers/tldr-authorpins

RES="$BENCH/reports/longread/datasets/$DATASET/resources/$CALLER"
REP="$BENCH/reports/longread/datasets/$DATASET/per_sample/$CALLER/$SAMPLE"
TRUTH="$BENCH/truth/longread/$DATASET/per_sample/$SAMPLE.tsv"
for f in "$READS" "$REFERENCE" "$TE_LIBRARY" "$TRUTH" "env/callers/$TLDR_ENV_NAME/pixi.lock"; do
  [[ -s "$f" ]] || { echo "ERROR: missing input: $f" >&2; exit 1; }
done
mkdir -p "$RES" "$REP"
echo "  checkout    : $(pwd) ($(git rev-parse --short HEAD))"
echo "  environment : env/callers/$TLDR_ENV_NAME (lock $(sha256sum "env/callers/$TLDR_ENV_NAME/pixi.lock" | cut -c1-16))"
echo "  outdir      : $OUTDIR"

/usr/bin/time -v -o "$RES/$SAMPLE.time-v.txt" bash callers/tldr/run.sh

PY=python3.12
"$PY" callers/tldr/normalize.py --outdir "$OUTDIR" --sample "$SAMPLE" --caller "$CALLER"
"$PY" scoring/score_calls.py --truth "$TRUTH" --calls "$OUTDIR/calls.normalized.tsv" \
  --sample "$SAMPLE" --caller "$CALLER" --window 10 --coordinate-policy tsd-interval \
  --outdir "$REP"
printf 'caller\t%s\nenv_lock_sha256\t%s\ncheckout\t%s\njob\t%s\n' "$CALLER" \
  "$(sha256sum "env/callers/$TLDR_ENV_NAME/pixi.lock" | cut -d' ' -f1)" \
  "$(git rev-parse HEAD)" "${SLURM_JOB_ID:-none}" > "$RES/$SAMPLE.provenance.tsv"
echo "[$(date)] tldr control done"
