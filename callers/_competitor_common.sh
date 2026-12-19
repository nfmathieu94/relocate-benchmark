# Shared steps for competitor caller adapters (sourced by callers/*/run.sh).
# Contract: SAMPLE OUTDIR THREADS REFERENCE TE_LIBRARY set; PY (default python3).
PY="${PY:-python3}"

competitor_require_files() {
  local f
  for f in "$@"; do
    if [[ ! -f "$f" ]]; then
      echo "ERROR: required input file missing: $f" >&2
      exit 1
    fi
  done
}

# Exit 0 when the sample is complete; refuse a partial non-empty run dir.
competitor_start_run_dir() {
  local label="$1"
  if [[ -f "$OUTDIR/.run_complete" ]]; then
    echo "[$(date)] $label run already complete for '$SAMPLE' ($OUTDIR/.run_complete); skipping."
    exit 0
  fi
  if [[ -d "$OUTDIR" ]] && [[ -n "$(ls -A "$OUTDIR" 2>/dev/null)" ]]; then
    echo "ERROR: refusing incomplete non-empty run dir: $OUTDIR" >&2
    echo "       Remove it or move it aside before re-running." >&2
    exit 1
  fi
  mkdir -p "$OUTDIR/inputs" "$OUTDIR/raw"
}

# The benchmark TE library with McClintock-safe names, plus the name map that
# normalize.py uses to restore library names (lib/competitor_calls.py).
competitor_safe_library() {
  "$PY" -m lib.competitor_calls sanitize --fasta "$TE_LIBRARY" --outdir "$OUTDIR/inputs"
  SAFE_TE_LIBRARY="$OUTDIR/inputs/te_library.safe.fa"
}

competitor_finish() {
  local label="$1"
  shift
  local f
  for f in "$@"; do
    if [[ ! -f "$f" ]]; then
      echo "ERROR: $label output missing: $f" >&2
      exit 1
    fi
  done
  date > "$OUTDIR/.run_complete"
  echo "[$(date)] $label run complete for '$SAMPLE'"
}
