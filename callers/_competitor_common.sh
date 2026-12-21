# Shared steps for competitor caller adapters (sourced by callers/*/run.sh).
# Contract: SAMPLE OUTDIR THREADS REFERENCE TE_LIBRARY set; PY (default python3.12).
# The benchmark's Python, resolved to an absolute path NOW, before env.sh activates a tool
# environment that may ship an old python (TELR: 3.6) earlier on PATH. python3.12 is what
# pipeline/run_benchmark_array.sh uses.
PY="${PY:-python3.12}"
if _competitor_py="$(command -v "$PY")"; then
  PY="$_competitor_py"
fi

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

# The benchmark TE library with tool-safe names, plus the name map that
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

# Activate a competitor's pixi environment from ${COMPETITOR_ENV_ROOT:-env/callers}/<tool>/
# (user decision 2026-12-19: runs from the main checkout may use the environments built in
# another checkout, e.g. COMPETITOR_ENV_ROOT=../relocate-benchmark-competitors/env/callers,
# instead of building copies). Refuses when that root's pixi.lock differs from this repo's
# committed env/callers/<tool>/pixi.lock, so the recorded lock hash stays true.
competitor_activate_env() {
  local tool="$1"
  local root="${COMPETITOR_ENV_ROOT:-env/callers}"
  local manifest="$root/$tool/pixi.toml"
  if [[ ! -f "$manifest" ]] || ! command -v pixi >/dev/null 2>&1; then
    echo "ERROR: no pixi environment manifest at $manifest (or pixi not on PATH)" >&2
    exit 127
  fi
  if [[ "$root" != "env/callers" ]] && \
     ! cmp -s "$root/$tool/pixi.lock" "env/callers/$tool/pixi.lock"; then
    echo "ERROR: $root/$tool/pixi.lock differs from env/callers/$tool/pixi.lock" >&2
    echo "       (that environment is not the version this repo pins)" >&2
    exit 1
  fi
  echo "  environment : $manifest"
  eval "$(pixi shell-hook --frozen --manifest-path "$manifest")"
}
