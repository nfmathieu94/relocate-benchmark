#!/usr/bin/bash -l
# TEMP2 adapter (short-read, paired-end), standalone TEMP2 v1.0.3
# (weng-lab/TEMP2 01c126c, 2026-06-26), `TEMP2 insertion` with documented defaults.
#
# Contract (env vars):
#   Required: SAMPLE R1 R2 REFERENCE TE_LIBRARY OUTDIR THREADS
#   Reference TE copies (-t, bed6): derived from the reference and the safe library, like
#     an index: ${COMPETITOR_ANNOTATION_ROOT:-cache/competitor_annotations}/
#     <ref basename>.<sha256(safe library)[:16]>/<ref basename>.te.bed6, made once by
#     pipeline/annotate_te_library.sh (RepeatMasker) + `python -m lib.competitor_calls
#     rmout-bed6`. TEMP2_TE_BED overrides the path.
#   Optional: TEMP2_HOME (dir holding the TEMP2 script; default: the pinned clone in env/callers/temp2/src)
#
# Fixed parameters (TEMP2 README, before any run): all `insertion` defaults
# (-M 2 -m 5 -U 0.8 -N 300, fragment length estimated); TEMP2 maps the reads itself
# with bwa (-I = the reference's bwa index, the one RelocaTE2 also uses). The call
# filter (support class 1p1, frequency >= 0.1: the published McClintock 2 benchmark
# default, since TEMP2 gives no rule) is applied in normalize.py, so the native
# output stays unfiltered.
#
# Output: $OUTDIR/raw/$SAMPLE.insertion.bed
set -euo pipefail
: "${SAMPLE:?}" "${R1:?}" "${R2:?}" "${REFERENCE:?}" "${TE_LIBRARY:?}" "${OUTDIR:?}"
: "${THREADS:?}"
: "${ADAPTER_DIR:=callers/temp2}"
source callers/_competitor_common.sh

competitor_require_files "$R1" "$R2" "$REFERENCE" "$TE_LIBRARY"
if [[ ! -f "${REFERENCE}.bwt" ]]; then
  echo "ERROR: reference not bwa-indexed (missing ${REFERENCE}.bwt)" >&2
  exit 1
fi
# The annotation path needs the safe library's hash; build it in a temp dir first, so a
# missing annotation refuses before the run dir is created.
_probe="$(mktemp -d "${TMPDIR:-/tmp}/temp2-lib.XXXXXX")"
"$PY" -m lib.competitor_calls sanitize --fasta "$TE_LIBRARY" --outdir "$_probe" >/dev/null
_ref="$(basename "$REFERENCE")"
_key="$_ref.$(sha256sum "$_probe/te_library.safe.fa" | cut -c1-16)"
rm -rf "$_probe"
TEMP2_TE_BED="${TEMP2_TE_BED:-${COMPETITOR_ANNOTATION_ROOT:-cache/competitor_annotations}/$_key/$_ref.te.bed6}"
if [[ ! -s "$TEMP2_TE_BED" ]]; then
  echo "ERROR: reference TE annotation missing: $TEMP2_TE_BED" >&2
  echo "       Make it once with pipeline/annotate_te_library.sh (see its header)." >&2
  exit 1
fi
competitor_start_run_dir "TEMP2"
source "$ADAPTER_DIR/env.sh"
competitor_safe_library

echo "[$(date)] TEMP2 adapter: sample=$SAMPLE threads=$THREADS TEMP2=$TEMP2_HOME/TEMP2"
echo "  TE copies (-t): $TEMP2_TE_BED"
"$TEMP2_HOME/TEMP2" insertion \
  -l "$R1" -r "$R2" -I "$REFERENCE" -g "$REFERENCE" -R "$SAFE_TE_LIBRARY" \
  -t "$TEMP2_TE_BED" -o "$OUTDIR/raw" -p "$SAMPLE" -c "$THREADS" \
  2>&1 | tee "$OUTDIR/temp2.driver.log"

competitor_finish "TEMP2" "$OUTDIR/raw/$SAMPLE.insertion.bed"
