#!/usr/bin/bash -l
#SBATCH --job-name=l8_annot_ablation
#SBATCH -p epyc
#SBATCH --cpus-per-task=8
#SBATCH --mem=16g
#SBATCH --time=04:00:00
#SBATCH -o logs/l8_annot_ablation.%j.log
# Annotation ablation, ONE sample (user approval relayed by the orchestrator, 2026-12-22).
#
# RelocaTE3 long-read L8 (1fa4314) on ricetelib_lr ont-hq_cov15x_rep1, identical to the
# benchmark run (job of 2026-12-17: same reads, reference, library, te_name, abpoa, 8 CPU,
# partition epyc) EXCEPT the reference TE annotation:
#   benchmark : cache/reference_annotations/MSU_r7.full.repeatmasker.out (full MSU7 RM .out)
#   ablation  : the library-derived copies TEMP2 gets (RepeatMasker of the riceTElib safe
#               library on MSU_r7, job 33342481, then rmout-bed6), linked as a `.bed` because
#               RelocaTE3's long-read reader picks the format from the extension.
# Purpose: measure how much the annotation input changes L8 (annotation parity question).
# No bundle is saved; scores go to an ablation report dir only.
#
# Also scores the existing benchmark L8 calls for this sample with the same scorer at both
# windows, so the comparison is like for like.
#
# Outputs (new paths only; never the benchmark run, reports or bundles):
#   <bench>/runs/longread/ricetelib_lr/relocate3-longread-l8-libannot/<sample>/
#   <bench>/reports/ablations/l8-libannot/{ablation,baseline}/{w10,w100}/  + resources/
# Path names avoid "rm" (RelocaTE3's short-read loader treats such paths as RepeatMasker).
#
# Usage: run from THIS checkout:
#   sbatch -o <bench>/logs/l8_annot_ablation.%j.log scripts/run_l8_annotation_ablation.slurm <bench main checkout>
set -euo pipefail
echo "[$(date)] L8 annotation ablation start (job ${SLURM_JOB_ID:-none} on $(hostname))"
BENCH="$(cd "${1:?main checkout path}" && pwd)"
SAMPLE="ont-hq_cov15x_rep1"
DATASET="ricetelib_lr"
CALLER="relocate3-longread-l8-libannot"
BASE_CALLER="relocate3-longread-l8"
LIB_BED6="$BENCH/cache/competitor_annotations/MSU_r7.fa.ac28471510ba7bcb/MSU_r7.fa.te.bed6"

export SAMPLE READ_TYPE="ont-hq"
export READS="/bigdata/wesslerlab/shared/Rice/Nathan/rice/make_simulated_genome/make_simulation_new/results/riceTElib_lr_benchmark/reads/ont-hq/cov15x_rep1/reads.fastq.gz"
export REFERENCE="/bigdata/wesslerlab/shared/Rice/Nathan/rice/make_simulated_genome/make_simulation_new/input/ref_genome/MSU_r7.fa"
export TE_LIBRARY="$BENCH/cache/te_libraries/$DATASET/library.fa"
export RT3_REPO="/bigdata/stajichlab/nmath020/github/github_tools/RelocaTE/RelocaTE3_jason/RelocaTE3-bench-1fa4314"
export RT3_CONSENSUS_ENGINE="abpoa" TE_NAME="riceTElib"
export THREADS="${SLURM_CPUS_PER_TASK:-8}"
CALLER_ROOT="$BENCH/runs/longread/$DATASET/$CALLER"
export OUTDIR="$CALLER_ROOT/$SAMPLE"
export REPEATMASKER="$CALLER_ROOT/inputs/library_te_copies.bed"

BASE_CALLS="$BENCH/runs/longread/$DATASET/$BASE_CALLER/$SAMPLE/calls.normalized.tsv"
TRUTH="$BENCH/truth/longread/$DATASET/per_sample/$SAMPLE.tsv"
REP="$BENCH/reports/ablations/l8-libannot"

for f in "$READS" "$REFERENCE" "$TE_LIBRARY" "$TRUTH" "$LIB_BED6" "$BASE_CALLS"; do
  [[ -s "$f" ]] || { echo "ERROR: missing input: $f" >&2; exit 1; }
done
[[ "$(git -C "$RT3_REPO" rev-parse --short=7 HEAD)" == "1fa4314" ]] \
  || { echo "ERROR: $RT3_REPO is not at 1fa4314" >&2; exit 1; }
if [[ "$OUTDIR" == *rm* ]]; then echo "ERROR: run dir contains 'rm': $OUTDIR" >&2; exit 1; fi

mkdir -p "$CALLER_ROOT/inputs" "$REP/resources"
ln -sfn "$LIB_BED6" "$REPEATMASKER"
echo "  checkout    : $(pwd) ($(git rev-parse --short HEAD))"
echo "  annotation  : $REPEATMASKER -> $LIB_BED6"
echo "  bed6 sha256 : $(sha256sum "$LIB_BED6" | cut -d' ' -f1)"
echo "  outdir      : $OUTDIR"

/usr/bin/time -v -o "$REP/resources/$SAMPLE.time-v.txt" bash callers/relocate3-longread/run.sh

PY=python3.12
"$PY" callers/relocate3-longread/normalize.py --outdir "$OUTDIR" --sample "$SAMPLE" \
  --te-name "$TE_NAME" --target ALL --caller "$CALLER"

score() {  # $1 calls, $2 caller label, $3 window, $4 outdir
  mkdir -p "$4"
  "$PY" scoring/score_calls.py --truth "$TRUTH" --calls "$1" --sample "$SAMPLE" \
    --caller "$2" --window "$3" --coordinate-policy tsd-interval --outdir "$4"
}
for w in 10 100; do
  score "$OUTDIR/calls.normalized.tsv" "$CALLER" "$w" "$REP/ablation/w$w"
  score "$BASE_CALLS" "$BASE_CALLER" "$w" "$REP/baseline/w$w"
done
printf 'caller\t%s\nannotation\t%s\nannotation_sha256\t%s\nrt3_commit\t%s\ncheckout\t%s\njob\t%s\n' \
  "$CALLER" "$LIB_BED6" "$(sha256sum "$LIB_BED6" | cut -d' ' -f1)" \
  "$(git -C "$RT3_REPO" rev-parse HEAD)" "$(git rev-parse HEAD)" "${SLURM_JOB_ID:-none}" \
  > "$REP/resources/$SAMPLE.provenance.tsv"
echo "[$(date)] L8 annotation ablation done"
