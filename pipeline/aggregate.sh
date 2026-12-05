#!/usr/bin/bash -l
#SBATCH -p epyc
#SBATCH --mem=8gb
#SBATCH --cpus-per-task=2
#SBATCH --time=00:30:00
#SBATCH -o logs/aggregate.%j.log
#
# Aggregate every selected dataset independently and refresh the dashboard
# dataset manifest. Normally submitted afterok by submit_benchmark.sh.
set -euo pipefail

BASE_DIR="${SLURM_SUBMIT_DIR:-$(pwd)}"
cd "$BASE_DIR"
CONFIG="${CONFIG:-config/benchmark.toml}"
DATASET_SELECTION="${DATASET_SELECTION:-full}"

if command -v pixi >/dev/null 2>&1 && [[ -f env/benchmark/pixi.toml ]]; then
  PY=(pixi run --manifest-path env/benchmark/pixi.toml python3)
else
  echo "WARN: benchmark pixi env unavailable; using unpinned python3.12" >&2
  PY=(python3.12)
fi

globals_env="$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" globals)" || exit 1
eval "$globals_env"
mkdir -p logs "$REPORT_ROOT/datasets"

# Render the PDF report for one dataset: make_pdf_report <report_dir> <pdf>.
make_pdf_report() {
  local report_dir="$1" pdf="$2"
  [[ -f scoring/make_report.R ]] || return 0
  if command -v pixi >/dev/null 2>&1 && [[ -f env/benchmark/pixi.toml ]]; then
    RUN_R=(pixi run --manifest-path env/benchmark/pixi.toml Rscript)
  else
    command -v module >/dev/null 2>&1 && { module load R || true; }
    RUN_R=(Rscript)
  fi
  if ! "${RUN_R[@]}" scoring/make_report.R "$report_dir" "$pdf"; then
    echo "WARN: PDF report failed for dataset $dataset" >&2
  fi
}

# Aggregate the current dataset (globals from dataset-env). A truth dataset
# gets correctness/precision/resources, head-to-head and the PDF report. A
# truth = false dataset has nothing to score against: it gets only the
# combined resources.tsv, calls.tsv (every normalized call) and samples.tsv.
aggregate_dataset() {
  echo "[$(date)] aggregating dataset: $dataset ($label)"
  mkdir -p "$DATASET_REPORT_ROOT"
  if [[ "$DATASET_TRUTH" != 1 ]]; then
    "${PY[@]}" scoring/combine_reports.py \
      --report-root "$DATASET_REPORT_ROOT" \
      --no-truth \
      --panel-root "$PANEL_ROOT" \
      --read-type "$DATASET_READ_TYPE"
    return 0
  fi

  "${PY[@]}" scoring/combine_reports.py \
    --report-root "$DATASET_REPORT_ROOT" \
    --samples "$DATASET_TRUTH_ROOT/samples.tsv"

  "${PY[@]}" scoring/compare_callers.py \
    --correctness "$DATASET_REPORT_ROOT/correctness.tsv" \
    --outdir "$DATASET_REPORT_ROOT"

  make_pdf_report "$DATASET_REPORT_ROOT" "$DATASET_REPORT_ROOT/benchmark_report.pdf"
}

# Print the datasets.tsv row for <dataset> <label> <truth 1|0> when its report
# is complete: a truth dataset needs all four scored tables, a truthless one
# needs its combined resources.
dataset_manifest_row() {
  local dataset="$1" label="$2" truth="$3"
  local report_dir="$REPORT_ROOT/datasets/$dataset"
  if [[ "$truth" == 1 ]]; then
    if [[ -s "$report_dir/correctness.tsv" && -s "$report_dir/precision.tsv" &&
          -s "$report_dir/head_to_head.tsv" && -s "$report_dir/resources.tsv" ]]; then
      printf '%s\t%s\tdatasets/%s\ttrue\n' "$dataset" "$label" "$dataset"
    fi
  elif [[ -s "$report_dir/resources.tsv" ]]; then
    printf '%s\t%s\tdatasets/%s\tfalse\n' "$dataset" "$label" "$dataset"
  fi
}

# Real-line concordance (scoring/concordance.py) runs only for a profile whose
# config has a [concordance] section; any other profile is left untouched.
# --configured exits 0 (present) or 3 (absent); anything else is an error.
# A failure only warns, so the dashboard manifest below is still rebuilt.
run_concordance() {
  local rc=0
  "${PY[@]}" scoring/concordance.py --config "$CONFIG" --configured || rc=$?
  case "$rc" in
    0) echo "[$(date)] real-line concordance"
       "${PY[@]}" scoring/concordance.py --config "$CONFIG" ;;
    3) return 0 ;;
    *) echo "ERROR: concordance config check failed (exit $rc)" >&2; return "$rc" ;;
  esac
}

DATASET_ROWS="$(
  "${PY[@]}" pipeline/config_env.py --config "$CONFIG" \
    --dataset "$DATASET_SELECTION" datasets
)"

while IFS=$'\t' read -r dataset label panel_root; do
  [[ -n "$dataset" ]] || continue
  dataset_env="$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" dataset-env "$dataset")" || exit 1
  eval "$dataset_env"
  aggregate_dataset
done <<< "$DATASET_ROWS"

run_concordance || echo "WARN: concordance failed" >&2

# Include every complete dataset report, not only the latest selection, so a
# riceTElib-only refresh does not remove a prior mPing tab from the dashboard.
manifest="$REPORT_ROOT/datasets.tsv"
temporary="${manifest}.tmp.$$"
# The truth column (true/false) lets the dashboard skip truthless datasets.
printf 'dataset\tlabel\treport_dir\ttruth\n' > "$temporary"
while IFS=$'\t' read -r dataset label panel_root; do
  [[ -n "$dataset" ]] || continue
  dataset_env="$("${PY[@]}" pipeline/config_env.py --config "$CONFIG" dataset-env "$dataset")" || exit 1
  eval "$dataset_env"
  dataset_manifest_row "$dataset" "$label" "$DATASET_TRUTH" >> "$temporary"
done < <("${PY[@]}" pipeline/config_env.py --config "$CONFIG" --dataset full datasets)
mv -f "$temporary" "$manifest"

echo "[$(date)] aggregation complete; dashboard manifest: $manifest"
