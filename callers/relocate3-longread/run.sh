#!/usr/bin/bash -l
# RelocaTE3 long-read caller adapter for the relocate-benchmark harness.
#
# One long-read sample through `relocaTE3 run-all --read-type <type>`
# (lr-align ... lr-export, plus lr-absence with --repeatmasker), inside the
# pixi environment of the RelocaTE3 checkout in RT3_REPO. All raw output goes
# under "$OUTDIR/raw".
#
# Contract (env vars):
#   Required: SAMPLE READS READ_TYPE REFERENCE TE_LIBRARY OUTDIR THREADS RT3_REPO
#             (READ_TYPE: ont, ont-hq, hifi or clr; set by the array for
#             long-read datasets)
#   Optional: REPEATMASKER (reference TE annotation; enables lr-absence and
#             the ref_te_boundary filter), TE_NAME (default: repeat),
#             RT3_CONSENSUS_ENGINE (default: abpoa), RT3_MIN_DEPTH,
#             RT3_FAMILY_MAP, RT3_CPUINFO (default: /proc/cpuinfo; tests)
#
# Final output:
#   $OUTDIR/raw/results/ALL.$TE_NAME.all_nonref_insert.characTErized.txt
set -euo pipefail

# ---------------------------------------------------------------------------
# 1. Validate inputs.
# ---------------------------------------------------------------------------
: "${SAMPLE:?SAMPLE must be set}"
: "${READS:?READS must be set (long-read FASTQ)}"
: "${REFERENCE:?REFERENCE must be set}"
: "${TE_LIBRARY:?TE_LIBRARY must be set}"
: "${OUTDIR:?OUTDIR must be set}"
: "${THREADS:?THREADS must be set}"
: "${RT3_REPO:?RT3_REPO must be set (RelocaTE3 repo path)}"

READ_TYPE="${READ_TYPE:-}"
case "$READ_TYPE" in
  ont|ont-hq|hifi|clr) ;;
  short|"")
    echo "ERROR: READ_TYPE='${READ_TYPE}': relocate3-longread runs long reads only" >&2
    echo "       (ont, ont-hq, hifi, clr); use the relocate3 adapter for short reads." >&2
    exit 1 ;;
  *)
    echo "ERROR: unknown READ_TYPE '$READ_TYPE' (expected ont, ont-hq, hifi or clr)" >&2
    exit 1 ;;
esac

TE_NAME="${TE_NAME:-repeat}"
REPEATMASKER="${REPEATMASKER:-}"
RT3_CONSENSUS_ENGINE="${RT3_CONSENSUS_ENGINE:-abpoa}"
RT3_MIN_DEPTH="${RT3_MIN_DEPTH:-}"
RT3_FAMILY_MAP="${RT3_FAMILY_MAP:-}"
RT3_CPUINFO="${RT3_CPUINFO:-/proc/cpuinfo}"

for f in "$READS" "$REFERENCE" "$TE_LIBRARY" ${REPEATMASKER:+"$REPEATMASKER"}; do
  if [[ ! -f "$f" ]]; then
    echo "ERROR: required input file missing: $f" >&2
    exit 1
  fi
done

# ---------------------------------------------------------------------------
# 2. Idempotency / run-dir safety, as the short adapter. An incomplete run is
#    refused, not resumed: the array's /usr/bin/time -v would then measure
#    only the remaining stages and record them as the sample's wall time and
#    RSS, and run-all reuses finished stages without checking their options.
# ---------------------------------------------------------------------------
if [[ -f "$OUTDIR/.run_complete" ]]; then
  echo "[$(date)] RelocaTE3 long-read run already complete for '$SAMPLE' ($OUTDIR/.run_complete); skipping."
  exit 0
fi
if [[ -d "$OUTDIR" ]] && [[ -n "$(ls -A "$OUTDIR" 2>/dev/null)" ]]; then
  echo "ERROR: refusing incomplete non-empty run dir: $OUTDIR; remove it or move it aside" >&2
  echo "       (e.g. $OUTDIR.failed-$(date +%Y%m%d)) before re-running." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# 3. abPOA is built with AVX2 and dies with SIGILL without it. Refuse up front
#    (array tasks run on partition epyc, AMD Milan, which has AVX2).
# ---------------------------------------------------------------------------
if [[ "$RT3_CONSENSUS_ENGINE" == "abpoa" ]]; then
  if ! grep -qw avx2 "$RT3_CPUINFO" 2>/dev/null; then
    echo "ERROR: --consensus-engine abpoa needs a CPU with AVX2, and $(hostname) has none" >&2
    echo "       ($RT3_CPUINFO lists no avx2 flag). Run on an AVX2 partition (epyc)" >&2
    echo "       or set consensus_engine = \"spoa\" for this caller." >&2
    exit 1
  fi
fi

# ---------------------------------------------------------------------------
# 4. Activate the RelocaTE3 pixi env. The long-read pipeline exists only in the
#    configured checkout, so the short adapter's frozen-env fallback is refused.
# ---------------------------------------------------------------------------
if ! command -v pixi >/dev/null 2>&1; then
  echo "ERROR: pixi not on PATH; it is needed to activate the RelocaTE3 env in $RT3_REPO" >&2
  echo "       (the short adapter's frozen fallback env has no long-read pipeline)." >&2
  exit 1
fi
if [[ ! -f "$RT3_REPO/pixi.toml" ]]; then
  echo "ERROR: $RT3_REPO/pixi.toml not found; RT3_REPO must be a RelocaTE3 checkout" >&2
  echo "       with long-read support (the frozen fallback env has none)." >&2
  exit 1
fi
_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SHORT_ADAPTER_DIR="$(cd "$_here/../relocate3" && pwd)"
# env.sh resolves its fallback env and blat/bcftools paths from ADAPTER_DIR,
# which the array sets to this adapter; point it at the short adapter while
# sourcing, then restore.
_saved_adapter_dir="${ADAPTER_DIR:-}"
ADAPTER_DIR="$SHORT_ADAPTER_DIR"
# shellcheck source=../relocate3/env.sh
source "$SHORT_ADAPTER_DIR/env.sh"
ADAPTER_DIR="$_saved_adapter_dir"
if ! relocaTE3 run-all --help 2>/dev/null | grep -q -- '--read-type'; then
  echo "ERROR: relocaTE3 on PATH ($(command -v relocaTE3)) has no 'run-all --read-type';" >&2
  echo "       RT3_REPO=$RT3_REPO is not a RelocaTE3 checkout with long-read support." >&2
  exit 1
fi

# ---------------------------------------------------------------------------
# 5. Provenance.
# ---------------------------------------------------------------------------
mkdir -p "$OUTDIR"
RAW="$OUTDIR/raw"
RT3_COMMIT="$(git -C "$RT3_REPO" rev-parse HEAD 2>/dev/null || echo unknown)"
RT3_VERSION="$(relocaTE3 --version 2>/dev/null | tail -n 1 || true)"
RT3_VERSION="${RT3_VERSION:-unknown}"

ARGS=(run-all
  --read-type "$READ_TYPE"
  -1 "$READS"
  -g "$REFERENCE"
  -T "$TE_LIBRARY")
[[ -n "$REPEATMASKER" ]] && ARGS+=(--repeatmasker "$REPEATMASKER")
ARGS+=(--consensus-engine "$RT3_CONSENSUS_ENGINE"
  --te-name "$TE_NAME"
  -n "$SAMPLE"
  -o "$RAW"
  --threads "$THREADS")
[[ -n "$RT3_MIN_DEPTH" ]] && ARGS+=(--min-depth "$RT3_MIN_DEPTH")
[[ -n "$RT3_FAMILY_MAP" ]] && ARGS+=(--family-map "$RT3_FAMILY_MAP")

CHAR_TXT="$RAW/results/ALL.${TE_NAME}.all_nonref_insert.characTErized.txt"

echo "[$(date)] RelocaTE3 long-read benchmark adapter"
echo "  host        : $(hostname)"
echo "  sample      : $SAMPLE"
echo "  reads       : $READS"
echo "  read type   : $READ_TYPE"
echo "  reference   : $REFERENCE"
echo "  TE library  : $TE_LIBRARY"
echo "  annotation  : ${REPEATMASKER:-none}"
echo "  te_name     : $TE_NAME"
echo "  consensus   : $RT3_CONSENSUS_ENGINE"
echo "  min-depth   : ${RT3_MIN_DEPTH:-RelocaTE3 default}"
echo "  family-map  : ${RT3_FAMILY_MAP:-none}"
echo "  outdir      : $OUTDIR (raw -> $RAW)"
echo "  threads     : $THREADS"
echo "  RT3 repo    : $RT3_REPO"
echo "  RT3 commit  : $RT3_COMMIT"
echo "  RT3 version : $RT3_VERSION"
echo "  command     : relocaTE3 ${ARGS[*]}"

{
  echo "date	$(date -Is)"
  echo "host	$(hostname)"
  echo "rt3_repo	$RT3_REPO"
  echo "rt3_commit	$RT3_COMMIT"
  echo "rt3_version	$RT3_VERSION"
  echo "read_type	$READ_TYPE"
  echo "consensus_engine	$RT3_CONSENSUS_ENGINE"
  echo "command	relocaTE3 ${ARGS[*]}"
} > "$OUTDIR/provenance.txt"

# ---------------------------------------------------------------------------
# 6. Run.
# ---------------------------------------------------------------------------
relocaTE3 "${ARGS[@]}"

# Present-but-empty (header only or zero bytes) is a real zero-call result.
if [[ ! -f "$CHAR_TXT" ]]; then
  echo "ERROR: characterized output missing: $CHAR_TXT" >&2
  exit 1
fi

date > "$OUTDIR/.run_complete"
echo "[$(date)] RelocaTE3 long-read run complete for '$SAMPLE'"
echo "  characterized table: $CHAR_TXT"
