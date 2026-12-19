#!/usr/bin/bash -l
#SBATCH -p epyc
#SBATCH --mem=64gb
#SBATCH --cpus-per-task=8
#SBATCH --time=96:00:00
# 96h is headroom, not the expected runtime. Re-measured 2026-08-14 across the
# full riceTElib and divergence panels (arrays 27443131/27443164, 126 tasks):
# slowest task 2h01m, and mPing tops out at 55m. Most tasks finish in 10-20 min.
#
# The older note here claimed riceTElib 5x = 8h44m, extrapolating to 15x ~= 26h
# and 30x ~= 52h (array 27262453, 2026-08-06, before the BLAT backend fix).
# Those figures are obsolete and were actively harmful: they are ~35x the
# measured time and led to a panel being scoped down to 6 tasks on the belief
# that a full sweep could not finish overnight. Trust the measurement above.
#SBATCH -o logs/benchmark.%A_%a.log
#
# One array task = one (dataset, caller, sample) tuple. Submit only through
# pipeline/submit_benchmark.sh so DATASET_SELECTION and CONFIG are consistent.
set -euo pipefail

BASE_DIR="${SLURM_SUBMIT_DIR:-$(pwd)}"
cd "$BASE_DIR"
CONFIG="${CONFIG:-config/benchmark.toml}"
DATASET_SELECTION="${DATASET_SELECTION:?submit via pipeline/submit_benchmark.sh}"
PY=python3.12
if [[ "$CONFIG" == "config/benchmark.checkpoint-213a0df.toml" ]]; then
  python3.12 "callers/relocate3-checkpoint-213a0df/verify_source.py" "config/checkpoint-213a0df.source.json"
fi

echo "[$(date)] benchmark array task starting"
echo "  host      : $(hostname)"
echo "  config    : $CONFIG"
echo "  selection : $DATASET_SELECTION"

eval "$("$PY" pipeline/config_env.py --config "$CONFIG" globals)"

TASK_ID="${SLURM_ARRAY_TASK_ID:?SLURM_ARRAY_TASK_ID required}"
LINE="$(
  "$PY" pipeline/config_env.py --config "$CONFIG" \
    --dataset "$DATASET_SELECTION" tasks |
    sed -n "$((TASK_ID + 1))p"
)"
if [[ -z "$LINE" ]]; then
  echo "ERROR: no task for array index $TASK_ID" >&2
  exit 1
fi
# Task line format (see LONG_READ_R2 in pipeline/config_env.py):
#   short: dataset caller sample coverage replicate r1 r2
#   long : dataset caller sample coverage replicate reads - read_type
# TASK_READ_TYPE is empty for short tasks and the per-row long read type
# (ont/ont-hq/hifi/clr) otherwise; in that case R1 holds the single FASTQ.
parse_task_line() {
  IFS=$'\t' read -r DATASET CALLER SAMPLE COVERAGE REPLICATE R1 R2 TASK_READ_TYPE <<< "$1"
}

# Short tasks export R1/R2. Long tasks export READS/READ_TYPE and leave R1/R2
# unset, so an adapter cannot mistake one file for a pair. Called after the
# CALLER_VARIABLES clearing below, which also clears READS/READ_TYPE.
export_task_reads() {
  if [[ -n "$TASK_READ_TYPE" ]]; then
    READS="$R1"
    READ_TYPE="$TASK_READ_TYPE"
    unset R1 R2
    export READS READ_TYPE
  else
    unset READS READ_TYPE
    export R1 R2
  fi
}

# Sets SAMPLE_TRUTH. A truth dataset needs its exported per-sample truth; a
# truth = false dataset (DATASET_TRUTH=0, from dataset-env) has none.
require_sample_truth() {
  if [[ "$DATASET_TRUTH" != 1 ]]; then
    SAMPLE_TRUTH=""
    echo "  truth     : none (truth = false; calls are not scored)"
    return 0
  fi
  SAMPLE_TRUTH="$DATASET_TRUTH_ROOT/per_sample/${SAMPLE}.tsv"
  if [[ ! -s "$SAMPLE_TRUTH" ]]; then
    echo "ERROR: exported sample truth missing or empty: $SAMPLE_TRUTH" >&2
    exit 1
  fi
  echo "  truth     : $SAMPLE_TRUTH"
}

# Truth dataset: score the normalized calls into REPORT_DIR, as always.
# Truthless dataset: no scoring; publish the normalized calls into REPORT_DIR
# with the caller column set to the caller key (adapters write their own
# name, e.g. "relocate3"), so the report root alone holds what
# combine_reports.py --no-truth reads.
score_or_publish_calls() {
  if [[ "$DATASET_TRUTH" == 1 ]]; then
    echo "[$(date)] scoring calls"
    "$PY" scoring/score_calls.py \
      --truth "$SAMPLE_TRUTH" \
      --calls "$OUTDIR/calls.normalized.tsv" \
      --sample "$SAMPLE" \
      --caller "$CALLER" \
      --window "$MATCH_WINDOW" \
      --coordinate-policy "${SCORING_COORDINATE_POLICY:-legacy}" \
      --outdir "$REPORT_DIR"
  else
    echo "[$(date)] truth = false: not scoring; publishing normalized calls"
    "$PY" scoring/publish_calls.py \
      --calls "$OUTDIR/calls.normalized.tsv" \
      --caller "$CALLER" \
      --out "$REPORT_DIR/calls.normalized.tsv"
    echo "  calls     : $REPORT_DIR/calls.normalized.tsv"
  fi
}

parse_task_line "$LINE"
eval "$("$PY" pipeline/config_env.py --config "$CONFIG" dataset-env "$DATASET")"
THREADS="${SLURM_CPUS_PER_TASK:-$THREADS}"

echo "  task_id   : $TASK_ID"
echo "  dataset   : $DATASET ($DATASET_LABEL)"
echo "  caller    : $CALLER"
echo "  sample    : $SAMPLE (cov=$COVERAGE rep=$REPLICATE)"
if [[ -n "$TASK_READ_TYPE" ]]; then
  echo "  reads     : $R1"
  echo "  read_type : $TASK_READ_TYPE"
else
  echo "  R1        : $R1"
  echo "  R2        : $R2"
fi
echo "  threads   : $THREADS"

require_sample_truth

OUTDIR="$DATASET_WORK_ROOT/$CALLER/$SAMPLE"
REPORT_DIR="$DATASET_REPORT_ROOT/per_sample/$CALLER/$SAMPLE"
RES_DIR="$DATASET_REPORT_ROOT/resources/$CALLER"
mkdir -p "$RES_DIR" logs

export DATASET SAMPLE OUTDIR THREADS
export REFERENCE TE_LIBRARY REPEATMASKER TE_NAME

# Allowlist of caller-env variables. A caller key added to ADAPTER_ENV_MAP in
# config_env.py must ALSO be listed here, or it is silently dropped and the
# adapter falls back to its default -- which is how the `-strict` variant first
# ran without its own flag. The variables in this list (and only these) are
# cleared before caller-env runs: submit_benchmark.sh uses --export=ALL, so a
# value left in the submitting shell (e.g. a stray RT3_REPLAY_MANIFEST, which
# turns a full run into a replay) would otherwise reach callers whose config
# does not set it. Adapter-internal knobs not set through config (RT3_MIN_MATCH,
# RT3_MIN_TRIMMED, RT3_MISMATCH, RT3_MIN_MAPQ, ...) are NOT cleared and still
# pass through from the submitting shell. RT3_REPO_OVERRIDE is deliberately NOT
# listed: config_env.py reads it. READS and READ_TYPE are not caller-env
# variables; they are listed so a stray value from the submitting shell never
# reaches a short-read task. export_task_reads sets them afterwards.
CALLER_VARIABLES=(RT3_REPO TSD_PATTERN RT3_TE_ALIGNER RT3_GENOME_ALIGNER
                  RT3_REQUIRE_BOTH_JUNCTIONS RT3_REPLAY_MANIFEST
                  RT3_CONSENSUS_ENGINE RT3_MIN_DEPTH RT3_FAMILY_MAP
                  RT2_ALIGNER RT2_SIZE RT2_MISMATCH
                  FROZEN_SOURCE_ROOT FROZEN_SOURCE_CALLER
                  TEMP2_TE_BED TLDR_MIN_TE_LEN TLDR_MAX_TE_LEN
                  READS READ_TYPE)
unset "${CALLER_VARIABLES[@]}"
eval "$("$PY" pipeline/config_env.py --config "$CONFIG" caller-env "$CALLER")"
for variable in "${CALLER_VARIABLES[@]}"; do
  if [[ -n "${!variable+x}" ]]; then
    export "${variable?}"
  fi
done
export_task_reads
ADAPTER="$("$PY" pipeline/config_env.py --config "$CONFIG" adapter "$CALLER")"
export ADAPTER_DIR="$ADAPTER"

TIME_FILE="$RES_DIR/${SAMPLE}.time-v.txt"
VERSION_FILE="$RES_DIR/${SAMPLE}.caller_version.json"
# >>> caller version hook (tests/test_write_caller_version.py runs this block)
# A completed sample is skipped by its adapter, so the caller is not rerun:
# keep its existing record (or none), never relabel it with today's version.
# SAMPLE_COMPLETE is decided once, here, before the adapter can create the
# marker; the adapter/resource block below reuses it.
SAMPLE_COMPLETE=0
if [[ -e "$OUTDIR/.run_complete" ]]; then
  SAMPLE_COMPLETE=1
fi
if [[ "$SAMPLE_COMPLETE" == 1 ]]; then
  echo "[$(date)] sample already complete: keeping its caller version record (if any)"
else
  rm -f "$VERSION_FILE"   # never let a previous run's record describe this run
  echo "[$(date)] recording caller version"
  if ! "$PY" pipeline/write_caller_version.py \
    --config "$CONFIG" \
    --caller "$CALLER" \
    --repo "${RT3_REPO:-}" \
    --adapter-dir "$ADAPTER" \
    --out "$VERSION_FILE"; then
    echo "WARNING: could not record caller version; bench save will need --version and --clean/--dirty" >&2
  fi
fi
# <<< caller version hook
# >>> adapter and resource hook (tests/test_write_caller_version.py runs this block)
# A completed sample's adapter skips its work, so timing it would replace the
# real time-v file and resource row with near-zero numbers. Run it untimed and
# keep the existing resource files; normalize and score run as always.
echo "[$(date)] running caller adapter: $ADAPTER/run.sh"
if [[ "$SAMPLE_COMPLETE" == 1 ]]; then
  echo "[$(date)] sample already complete; keeping existing resource rows ($TIME_FILE, $RES_DIR/${SAMPLE}.tsv)"
  bash "$ADAPTER/run.sh"
else
  /usr/bin/time -v -o "$TIME_FILE" bash "$ADAPTER/run.sh"
fi

echo "[$(date)] normalizing calls"
"$PY" "$ADAPTER/normalize.py" \
  --outdir "$OUTDIR" \
  --sample "$SAMPLE" \
  --te-name "$TE_NAME" \
  --target ALL

score_or_publish_calls

if [[ "$SAMPLE_COMPLETE" == 1 ]]; then
  echo "[$(date)] sample already complete; not re-parsing resource usage"
else
  echo "[$(date)] parsing resource usage"
  "$PY" scoring/parse_time_v.py \
    --time-v "$TIME_FILE" \
    --sample "$SAMPLE" \
    --caller "$CALLER" \
    --coverage "$COVERAGE" \
    --replicate "$REPLICATE" \
    --out "$RES_DIR/${SAMPLE}.tsv"
fi
# <<< adapter and resource hook

echo "[$(date)] task $TASK_ID complete: $DATASET / $CALLER / $SAMPLE"
