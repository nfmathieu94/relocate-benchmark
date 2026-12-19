#!/usr/bin/bash -l
# McClintock 2 harness adapter (short-read, paired-end): runs the McClintock
# component methods named in MCC_METHODS on one sample.
#
# Contract (env vars):
#   Required: SAMPLE R1 R2 REFERENCE TE_LIBRARY OUTDIR THREADS
#             MCC_METHODS  comma-separated McClintock methods (e.g. temp2 or relocate2,temp2)
#             MCC_GFF MCC_TAXONOMY  reference TE locations + taxonomy, made ONCE per
#                          reference/library with `mcclintock.py --make_annotations`
#                          from the same safe library (docs/plans/2026-12-19-competitor-batch1.md)
#   Optional: MCC_HOME (dir holding mcclintock.py; env.sh sets it from the module)
#
# Fixed parameters (chosen from the McClintock README before any run): untrimmed reads
# (no trimgalore, like every other caller), -k minimal, McClintock's own default
# post-processing filters for each method. No other options.
#
# Output: $OUTDIR/raw/$SAMPLE/results/<method>/${SAMPLE}_<method>_nonredundant.bed
set -euo pipefail
: "${SAMPLE:?}" "${R1:?}" "${R2:?}" "${REFERENCE:?}" "${TE_LIBRARY:?}" "${OUTDIR:?}"
: "${THREADS:?}" "${MCC_METHODS:?MCC_METHODS must be set}" "${MCC_GFF:?}" "${MCC_TAXONOMY:?}"
: "${ADAPTER_DIR:=callers/mcclintock}"
source callers/_competitor_common.sh

KNOWN_METHODS=" ngs_te_mapper ngs_te_mapper2 relocate relocate2 temp temp2 retroseq popoolationte popoolationte2 te-locate teflon tebreak "
IFS=',' read -r -a _methods <<< "$MCC_METHODS"
for m in "${_methods[@]}"; do
  if [[ "$KNOWN_METHODS" != *" $m "* ]]; then
    echo "ERROR: unknown McClintock method in MCC_METHODS: $m" >&2
    exit 1
  fi
done
competitor_require_files "$R1" "$R2" "$REFERENCE" "$TE_LIBRARY" "$MCC_GFF" "$MCC_TAXONOMY"
competitor_start_run_dir "McClintock"
source "$ADAPTER_DIR/env.sh"
competitor_safe_library
printf '%s\n' "$MCC_METHODS" > "$OUTDIR/mcc_methods.txt"

echo "[$(date)] McClintock adapter: sample=$SAMPLE methods=$MCC_METHODS threads=$THREADS"
echo "  mcclintock.py: $MCC_HOME/mcclintock.py"
"$MCC_HOME/mcclintock.py" \
  -r "$REFERENCE" -c "$SAFE_TE_LIBRARY" -g "$MCC_GFF" -t "$MCC_TAXONOMY" \
  -1 "$R1" -2 "$R2" -p "$THREADS" -m "$MCC_METHODS" -s "$SAMPLE" -k minimal \
  -o "$OUTDIR/raw" 2>&1 | tee "$OUTDIR/mcclintock.driver.log"

outputs=()
for m in "${_methods[@]}"; do
  outputs+=("$OUTDIR/raw/$SAMPLE/results/$m/${SAMPLE}_${m}_nonredundant.bed")
done
competitor_finish "McClintock" "${outputs[@]}"
