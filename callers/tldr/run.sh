#!/usr/bin/bash -l
# TLDR adapter (long reads), TLDR at adamewing/tldr 46d9718 (pixi env env/callers/tldr).
#
# Contract (env vars):
#   Required: SAMPLE READS READ_TYPE REFERENCE TE_LIBRARY OUTDIR THREADS
#   Optional: TLDR_MIN_TE_LEN TLDR_MAX_TE_LEN (passed only when set; TLDR defaults 200 /
#             10000 otherwise); tldr/minimap2/samtools on PATH (env.sh activates the env)
#
# Fixed parameters (TLDR README, before any run): reads mapped with minimap2 (TLDR takes
# a BAM) using the platform preset (map-ont for ONT, map-hifi for HiFi, map-pb for CLR),
# sorted and indexed with samtools; `tldr -b BAM -e LIB -r REF -p THREADS -o OUT` with all
# other options at their defaults. LIB uses TLDR's required `>Superfamily:Subfamily`
# headers (Subfamily = the safe library name, which is what is scored).
#
# Output: $OUTDIR/raw/$SAMPLE.table.txt
set -euo pipefail
: "${SAMPLE:?}" "${READS:?}" "${READ_TYPE:?}" "${REFERENCE:?}" "${TE_LIBRARY:?}"
: "${OUTDIR:?}" "${THREADS:?}"
: "${ADAPTER_DIR:=callers/tldr}"
source callers/_competitor_common.sh

case "$READ_TYPE" in
  ont|ont-hq) PRESET=map-ont ;;
  hifi) PRESET=map-hifi ;;
  clr|pacbio) PRESET=map-pb ;;
  *) echo "ERROR: TLDR needs long reads; READ_TYPE=$READ_TYPE" >&2; exit 1 ;;
esac
competitor_require_files "$READS" "$REFERENCE" "$TE_LIBRARY"
if [[ ! -f "${REFERENCE}.fai" ]]; then
  echo "ERROR: reference has no samtools faidx index (missing ${REFERENCE}.fai)" >&2
  exit 1
fi
competitor_start_run_dir "TLDR"
source "$ADAPTER_DIR/env.sh"
competitor_safe_library
"$PY" -m lib.competitor_calls tldr-library --outdir "$OUTDIR/inputs"

BAM="$OUTDIR/raw/$SAMPLE.bam"
echo "[$(date)] TLDR adapter: sample=$SAMPLE read_type=$READ_TYPE preset=$PRESET threads=$THREADS"
minimap2 -ax "$PRESET" -t "$THREADS" "$REFERENCE" "$READS" \
  | samtools sort -@ "$THREADS" -T "$OUTDIR/raw/sort.$SAMPLE" -o "$BAM"
samtools index "$BAM"

extra=()
[[ -n "${TLDR_MIN_TE_LEN:-}" ]] && extra+=(--min_te_len "$TLDR_MIN_TE_LEN")
[[ -n "${TLDR_MAX_TE_LEN:-}" ]] && extra+=(--max_te_len "$TLDR_MAX_TE_LEN")
tldr -b "$BAM" -e "$OUTDIR/inputs/tldr_library.fa" -r "$REFERENCE" -p "$THREADS" \
  -o "$OUTDIR/raw/$SAMPLE" "${extra[@]}" 2>&1 | tee "$OUTDIR/tldr.driver.log"

competitor_finish "TLDR" "$OUTDIR/raw/$SAMPLE.table.txt"
