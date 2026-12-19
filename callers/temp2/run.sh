#!/usr/bin/bash -l
# TEMP2 adapter (short-read, paired-end), standalone TEMP2 v1.0.3
# (weng-lab/TEMP2 01c126c, 2026-06-26), `TEMP2 insertion` with documented defaults.
#
# Contract (env vars):
#   Required: SAMPLE R1 R2 REFERENCE TE_LIBRARY OUTDIR THREADS
#             TEMP2_TE_BED  reference TE copies (bed6), from the same RepeatMasker run
#                           with the benchmark library that McClintock's annotation uses
#   Optional: TEMP2_HOME (dir holding the TEMP2 script; env.sh sets the pinned clone)
#
# Fixed parameters (TEMP2 README, before any run): all `insertion` defaults
# (-M 2 -m 5 -U 0.8 -N 300, fragment length estimated); TEMP2 maps the reads itself
# with bwa (-I = the reference's bwa index, the one RelocaTE2 also uses). The call
# filter (support class 1p1, frequency >= 0.1, McClintock 2's published default) is
# applied in normalize.py, so the native output stays unfiltered.
#
# Output: $OUTDIR/raw/$SAMPLE.insertion.bed
set -euo pipefail
: "${SAMPLE:?}" "${R1:?}" "${R2:?}" "${REFERENCE:?}" "${TE_LIBRARY:?}" "${OUTDIR:?}"
: "${THREADS:?}" "${TEMP2_TE_BED:?TEMP2_TE_BED must be set}"
: "${ADAPTER_DIR:=callers/temp2}"
source callers/_competitor_common.sh

competitor_require_files "$R1" "$R2" "$REFERENCE" "$TE_LIBRARY" "$TEMP2_TE_BED"
if [[ ! -f "${REFERENCE}.bwt" ]]; then
  echo "ERROR: reference not bwa-indexed (missing ${REFERENCE}.bwt)" >&2
  exit 1
fi
competitor_start_run_dir "TEMP2"
source "$ADAPTER_DIR/env.sh"
competitor_safe_library

echo "[$(date)] TEMP2 adapter: sample=$SAMPLE threads=$THREADS TEMP2=$TEMP2_HOME/TEMP2"
"$TEMP2_HOME/TEMP2" insertion \
  -l "$R1" -r "$R2" -I "$REFERENCE" -g "$REFERENCE" -R "$SAFE_TE_LIBRARY" \
  -t "$TEMP2_TE_BED" -o "$OUTDIR/raw" -p "$SAMPLE" -c "$THREADS" \
  2>&1 | tee "$OUTDIR/temp2.driver.log"

competitor_finish "TEMP2" "$OUTDIR/raw/$SAMPLE.insertion.bed"
