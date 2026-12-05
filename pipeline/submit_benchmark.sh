#!/usr/bin/bash -l
#
# Export selected truth, prepare shared inputs, submit the canonical task array,
# and optionally submit per-dataset aggregation with an afterok dependency.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${SLURM_SUBMIT_DIR:-$SCRIPT_DIR/..}"

if command -v pixi >/dev/null 2>&1 && [[ -f env/benchmark/pixi.toml ]]; then
  PY=(pixi run --manifest-path env/benchmark/pixi.toml python3)
else
  PY=(python3.12)
fi
CONFIG="${CONFIG:-config/benchmark.toml}"

DATASET_SELECTION=""
FILTER_CALLER=""
FILTER_COVERAGE=""
FILTER_DIVERGENCE=""
FILTER_SAMPLE=""
FILTER_REPLICATE=""
NO_AGGREGATE=0
SHOW_HELP=0
RT3_REPO_OVERRIDE=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dataset)    DATASET_SELECTION="$2"; shift 2 ;;
    --caller)     FILTER_CALLER="$2";     shift 2 ;;
    --coverage)   FILTER_COVERAGE="$2";   shift 2 ;;
    --divergence) FILTER_DIVERGENCE="$2"; shift 2 ;;
    --sample)     FILTER_SAMPLE="$2";     shift 2 ;;
    --replicate)  FILTER_REPLICATE="$2";  shift 2 ;;
    --rt3-repo)   RT3_REPO_OVERRIDE="$2"; shift 2 ;;
    --no-aggregate) NO_AGGREGATE=1; shift ;;
    -h|--help) SHOW_HELP=1; shift ;;
    *) echo "ERROR: unknown argument: $1" >&2; exit 1 ;;
  esac
done

print_help() {
  cat <<'EOF'
Usage: bash pipeline/submit_benchmark.sh [options]

Options:
  --dataset <name>     A dataset key from the config, or full
  --caller <list>      Caller key(s), comma-separated
  --coverage <list>    Coverage value(s), comma-separated
  --divergence <list>  TE divergence percentage(s), comma-separated
  --sample <list>      Sample name(s), comma-separated
  --replicate <list>   Replicate value(s), comma-separated
  --rt3-repo <path>    Run RelocaTE3 callers from this checkout (e.g. a worktree)
  --no-aggregate       Do not submit the dependent aggregation job
  -h, --help           Show this help

Examples:
  bash pipeline/submit_benchmark.sh --dataset ricetelib
  bash pipeline/submit_benchmark.sh --dataset ricetelib_divergence --divergence 0,5,20
  bash pipeline/submit_benchmark.sh --dataset full --coverage 15,30
EOF
}
# Command to aggregate later after --no-aggregate; CONFIG keeps the profile
# (aggregate.sh otherwise falls back to config/benchmark.toml).
print_aggregate_hint() {
  echo "  sbatch --export=ALL,CONFIG=$CONFIG,DATASET_SELECTION=$DATASET_SELECTION pipeline/aggregate.sh"
}
if (( SHOW_HELP == 1 )); then
  print_help
  exit 0
fi

if [[ -n "$RT3_REPO_OVERRIDE" ]]; then
  # A checkpoint profile reproduces a pinned RelocaTE3 revision (verified by
  # its verify_source.py); pointing it at another checkout would defeat that.
  if [[ "$(basename "$CONFIG")" == benchmark.checkpoint-*.toml ]]; then
    echo "ERROR: --rt3-repo is not allowed with $CONFIG: the checkpoint profile is pinned to its recorded RelocaTE3 revision" >&2
    exit 1
  fi
  if [[ ! -d "$RT3_REPO_OVERRIDE/src/RelocaTE3" || ! -f "$RT3_REPO_OVERRIDE/pixi.toml" ]]; then
    echo "ERROR: --rt3-repo must be a RelocaTE3 checkout (src/RelocaTE3 and pixi.toml): $RT3_REPO_OVERRIDE" >&2
    exit 1
  fi
  # Every array task activates this env; concurrent tasks must not build it.
  if [[ ! -x "$RT3_REPO_OVERRIDE/.pixi/envs/default/bin/relocaTE3" ]]; then
    echo "ERROR: --rt3-repo has no installed pixi environment ($RT3_REPO_OVERRIDE/.pixi/envs/default/bin/relocaTE3); run \`pixi install\` in $RT3_REPO_OVERRIDE first (on a compute node)" >&2
    exit 1
  fi
  RT3_REPO_OVERRIDE="$(cd "$RT3_REPO_OVERRIDE" && pwd)"
  # --export=ALL carries this to the array; config_env.py applies it.
  export RT3_REPO_OVERRIDE
  echo "[$(date)] RelocaTE3 callers will use: $RT3_REPO_OVERRIDE"
fi

# Resolve an omitted selection to its concrete configured default so array and
# aggregation jobs receive an explicit, immutable value.
if [[ -z "$DATASET_SELECTION" ]]; then
  DATASET_SELECTION="$(
    "${PY[@]}" pipeline/config_env.py --config "$CONFIG" datasets |
      awk -F '\t' 'NR == 1 {print $1}'
  )"
fi
DATASET_ROWS="$(
  "${PY[@]}" pipeline/config_env.py --config "$CONFIG" \
    --dataset "$DATASET_SELECTION" datasets
)"
if [[ -z "$DATASET_ROWS" ]]; then
  echo "ERROR: no selected datasets" >&2
  exit 1
fi

eval "$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" globals)"
echo "[$(date)] submit_benchmark: config=$CONFIG datasets=$DATASET_SELECTION"

# Prebuilt reference indexes a dataset of read type $2 needs, one path per
# line. Short reads: samtools faidx, minimap2 and bwa. Long reads align with
# minimap2 only, so they need no bwa index.
required_reference_indexes() {
  local reference="$1" read_type="$2" suffix
  local -a suffixes=(.fai .mmi)
  if [[ "$read_type" == short ]]; then
    suffixes+=(.amb .ann .bwt .pac .sa)
  fi
  for suffix in "${suffixes[@]}"; do
    printf '%s%s\n' "$reference" "$suffix"
  done
}

# Export the current dataset's truth (globals from dataset-env) unless it is
# already complete. A truth = false dataset has no truth to export: its tasks
# run, normalize and measure resources but are never scored.
export_dataset_truth() {
  if [[ "$DATASET_TRUTH" != 1 ]]; then
    echo "[$(date)] truth = false: no truth export: $dataset"
    return 0
  fi
  if [[ -f "$DATASET_TRUTH_ROOT/.complete" &&
        -d "$DATASET_TRUTH_ROOT/per_sample" ]]; then
    echo "[$(date)] truth already exported: $dataset"
  else
    echo "[$(date)] exporting truth: $dataset ($label)"
    local -a truth_args=()
    [[ ! -e "$DATASET_TRUTH_ROOT" ]] || truth_args+=(--force)
    "${PY[@]}" scoring/export_truth.py \
      --panel-root "$PANEL_ROOT" \
      --outdir "$DATASET_TRUTH_ROOT" \
      --read-type "$DATASET_READ_TYPE" \
      "${truth_args[@]}"
  fi
}

# Export truth independently and prepare deterministic cached caller inputs.
while IFS=$'\t' read -r dataset label panel_root; do
  [[ -n "$dataset" ]] || continue
  eval "$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" dataset-env "$dataset")"
  for input in "$PANEL_ROOT/panel_manifest.tsv" "$REFERENCE" "$TE_LIBRARY_SOURCE"; do
    [[ -s "$input" ]] || { echo "ERROR: required input missing or empty: $input" >&2; exit 1; }
  done
  while IFS= read -r reference_index; do
    [[ -s "$reference_index" ]] || {
      echo "ERROR: required prebuilt reference index missing: $reference_index" >&2
      echo "       Build reference indexes through an HPC job before submission." >&2
      exit 1
    }
  done < <(required_reference_indexes "$REFERENCE" "$DATASET_READ_TYPE")
  mkdir -p "$(dirname "$TE_LIBRARY")"
  if [[ -s "$TE_LIBRARY" ]] && cmp -s "$TE_LIBRARY_SOURCE" "$TE_LIBRARY"; then
    echo "[$(date)] staged TE library is current: $dataset"
  else
    # Invalidate only derived sidecars beside this cache-owned library. Keeping
    # an old non-empty index after replacing the FASTA would silently corrupt
    # caller results.
    for suffix in \
      .1.bt2 .2.bt2 .3.bt2 .4.bt2 .rev.1.bt2 .rev.2.bt2 \
      .1.bt2l .2.bt2l .3.bt2l .4.bt2l .rev.1.bt2l .rev.2.bt2l \
      .amb .ann .bwt .pac .sa .mmi; do
      index_path="${TE_LIBRARY}${suffix}"
      [[ ! -e "$index_path" ]] || rm -f "$index_path"
    done
    staged_tmp="${TE_LIBRARY}.tmp.$$"
    cp "$TE_LIBRARY_SOURCE" "$staged_tmp"
    mv -f "$staged_tmp" "$TE_LIBRARY"
    echo "[$(date)] staged TE library: $TE_LIBRARY_SOURCE -> $TE_LIBRARY"
  fi
  if [[ -n "$REPEATMASKER_GFF" ]]; then
    "${PY[@]}" pipeline/gff_to_repeatmasker_out.py \
      --input "$REPEATMASKER_GFF" \
      --output "$REPEATMASKER" \
      --force
  fi
  [[ -s "$REPEATMASKER" ]] || {
    echo "ERROR: reference-TE annotation missing or empty: $REPEATMASKER" >&2
    exit 1
  }
  export_dataset_truth
done <<< "$DATASET_ROWS"

IDX_ARGS=()
[[ -n "$FILTER_CALLER" ]]    && IDX_ARGS+=(--caller "$FILTER_CALLER")
[[ -n "$FILTER_COVERAGE" ]]  && IDX_ARGS+=(--coverage "$FILTER_COVERAGE")
[[ -n "$FILTER_DIVERGENCE" ]] && IDX_ARGS+=(--divergence "$FILTER_DIVERGENCE")
[[ -n "$FILTER_SAMPLE" ]]    && IDX_ARGS+=(--sample "$FILTER_SAMPLE")
[[ -n "$FILTER_REPLICATE" ]] && IDX_ARGS+=(--replicate "$FILTER_REPLICATE")

if ((${#IDX_ARGS[@]})); then
  ARRAY="$(
    "${PY[@]}" pipeline/config_env.py --config "$CONFIG" \
      --dataset "$DATASET_SELECTION" indices "${IDX_ARGS[@]}"
  )"
  [[ -n "$ARRAY" ]] || { echo "ERROR: no tasks match the filters" >&2; exit 1; }
else
  count="$(
    "${PY[@]}" pipeline/config_env.py --config "$CONFIG" \
      --dataset "$DATASET_SELECTION" count
  )"
  (( count > 0 )) || { echo "ERROR: no benchmark tasks" >&2; exit 1; }
  ARRAY="0-$((count - 1))"
fi
echo "[$(date)] task array: $ARRAY"
mkdir -p logs

# Fail before sbatch if a manifest points to absent inputs or a .gz path is not
# actually gzip data. This reads only the two-byte magic, not each large FASTQ.
# Task lines (format: LONG_READ_R2 in pipeline/config_env.py) on stdin; a long
# line has an 8th read-type field and one FASTQ in the r1 slot (r2 is "-").
# Records each checked path in the caller-declared VALIDATED_READS.
validate_task_reads() {
  local _dataset _caller _sample _coverage _replicate r1 r2 read_type read_path magic
  local -a read_paths
  while IFS=$'\t' read -r _dataset _caller _sample _coverage _replicate r1 r2 read_type; do
    read_paths=("$r1")
    [[ -n "$read_type" ]] || read_paths+=("$r2")
    for read_path in "${read_paths[@]}"; do
      [[ -z "${VALIDATED_READS[$read_path]+x}" ]] || continue
      [[ -s "$read_path" ]] || {
        echo "ERROR: FASTQ input missing or empty: $read_path" >&2
        exit 1
      }
      if [[ "$read_path" == *.gz ]]; then
        magic="$(od -An -tx1 -N2 "$read_path" | tr -d '[:space:]')"
        [[ "$magic" == "1f8b" ]] || {
          echo "ERROR: .gz FASTQ does not have gzip magic bytes: $read_path" >&2
          exit 1
        }
      fi
      VALIDATED_READS["$read_path"]=1
    done
  done
}

declare -A VALIDATED_READS=()
validate_task_reads < <(
  "${PY[@]}" pipeline/config_env.py --config "$CONFIG" \
    --dataset "$DATASET_SELECTION" tasks
)
echo "[$(date)] validated ${#VALIDATED_READS[@]} distinct FASTQ inputs"

_csv_has() {
  local needle="$1" csv="$2" item
  [[ -z "$csv" ]] && return 0
  local IFS=,
  for item in $csv; do
    [[ "$item" == "$needle" ]] && return 0
  done
  return 1
}

# TE aligners (one per line on stdin) that need a TE-library index built here,
# unique and sorted. BLAT needs none, so a blat-only selection activates no env.
te_aligners_needing_index() {
  local aligner
  while IFS= read -r aligner; do
    if [[ -n "$aligner" && "$aligner" != blat ]]; then
      printf '%s\n' "$aligner"
    fi
  done | sort -u
}

# TE aligners that <dataset>'s paired callers (its `callers` list, narrowed by
# --caller) need an index for, one per line, unique and sorted.
dataset_te_aligners() {
  local dataset="$1" caller caller_env
  local -a callers=()
  mapfile -t callers < <(
    "${PY[@]}" pipeline/config_env.py --config "$CONFIG" --dataset "$dataset" callers
  )
  for caller in "${callers[@]}"; do
    [[ -n "$caller" ]] || continue
    _csv_has "$caller" "$FILTER_CALLER" || continue
    caller_env="$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" caller-env "$caller")"
    sed -n 's/^RT3_TE_ALIGNER=//p' <<< "$caller_env" | tr -d "'"
  done | te_aligners_needing_index
}

# Build TE-library indexes per dataset, only for the aligners its own callers
# use. RelocaTE3's env is sourced once, and only when some index is needed.
RT3_ENV_SOURCED=0
while IFS=$'\t' read -r dataset label panel_root; do
  [[ -n "$dataset" ]] || continue
  INDEX_ALIGNERS=()
  mapfile -t INDEX_ALIGNERS < <(dataset_te_aligners "$dataset")
  ((${#INDEX_ALIGNERS[@]})) || continue
  if (( RT3_ENV_SOURCED == 0 )); then
    ADAPTER_DIR="callers/relocate3"
    source callers/relocate3/env.sh
    RT3_ENV_SOURCED=1
  fi
  dataset_env="$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" dataset-env "$dataset")" || exit 1
  eval "$dataset_env"
  for aligner in "${INDEX_ALIGNERS[@]}"; do
    case "$aligner" in
      bowtie2)
        [[ -s "${TE_LIBRARY}.1.bt2" ]] ||
          bowtie2-build --quiet "$TE_LIBRARY" "$TE_LIBRARY" ;;
      bwa)
        [[ -s "${TE_LIBRARY}.bwt" ]] || bwa index "$TE_LIBRARY" ;;
      minimap2)
        [[ -s "${TE_LIBRARY}.mmi" ]] ||
          minimap2 -d "${TE_LIBRARY}.mmi" "$TE_LIBRARY" ;;
      *) echo "WARN: unknown TE aligner '$aligner'; task will prepare it" >&2 ;;
    esac
  done
done <<< "$DATASET_ROWS"

ARRAY_JOB="$(
  sbatch --parsable \
    --array="$ARRAY" \
    --export=ALL,CONFIG="$CONFIG",DATASET_SELECTION="$DATASET_SELECTION" \
    pipeline/run_benchmark_array.sh
)"
echo "[$(date)] submitted array job: $ARRAY_JOB"

if (( NO_AGGREGATE == 0 )); then
  AGG_JOB="$(
    sbatch --parsable \
      --dependency=afterok:"$ARRAY_JOB" \
      --export=ALL,CONFIG="$CONFIG",DATASET_SELECTION="$DATASET_SELECTION" \
      pipeline/aggregate.sh
  )"
  echo "[$(date)] submitted aggregation job: $AGG_JOB (afterok:$ARRAY_JOB)"
else
  echo "[$(date)] aggregation skipped; later run:"
  print_aggregate_hint
fi
