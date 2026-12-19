#!/usr/bin/bash -l
# TELR adapter (long reads), TELR v1.1 (bergmanlab/TELR 406a704).
#
# Contract (env vars):
#   Required: SAMPLE READS READ_TYPE REFERENCE TE_LIBRARY OUTDIR THREADS
#   Optional: telr on PATH (env.sh otherwise activates the pixi env env/callers/telr)
#
# Fixed parameters (TELR docs/02_Usage.md, before any run): all defaults (NGMLR
# alignment, wtdbg2 assembly and polishing, 1 polishing round, RepeatMasker family
# annotation) except the documented platform preset: -x ont for ONT reads, -x pacbio
# for PacBio HiFi/CLR.
#
# Output: $OUTDIR/raw/$SAMPLE.telr.json (TELR names outputs after the reads file, so
# the reads are staged as inputs/$SAMPLE.<ext>).
set -euo pipefail
: "${SAMPLE:?}" "${READS:?}" "${READ_TYPE:?}" "${REFERENCE:?}" "${TE_LIBRARY:?}"
: "${OUTDIR:?}" "${THREADS:?}"
: "${ADAPTER_DIR:=callers/telr}"
source callers/_competitor_common.sh

case "$READ_TYPE" in
  ont|ont-hq) PRESET=ont ;;
  hifi|clr|pacbio) PRESET=pacbio ;;
  *) echo "ERROR: TELR needs long reads; READ_TYPE=$READ_TYPE" >&2; exit 1 ;;
esac
competitor_require_files "$READS" "$REFERENCE" "$TE_LIBRARY"
competitor_start_run_dir "TELR"
source "$ADAPTER_DIR/env.sh"
competitor_safe_library

case "$READS" in
  *.fastq.gz) EXT=fastq.gz ;; *.fq.gz) EXT=fq.gz ;; *.fasta.gz) EXT=fasta.gz ;;
  *.fastq) EXT=fastq ;; *.fq) EXT=fq ;; *.fasta|*.fa) EXT=fasta ;;
  *) echo "ERROR: unrecognized reads suffix: $READS" >&2; exit 1 ;;
esac
STAGED="$OUTDIR/inputs/$SAMPLE.$EXT"
ln -s "$(readlink -f "$READS")" "$STAGED"

echo "[$(date)] TELR adapter: sample=$SAMPLE read_type=$READ_TYPE preset=$PRESET threads=$THREADS"
telr -i "$STAGED" -r "$REFERENCE" -l "$SAFE_TE_LIBRARY" -x "$PRESET" -t "$THREADS" \
  -o "$OUTDIR/raw" 2>&1 | tee "$OUTDIR/telr.driver.log"

competitor_finish "TELR" "$OUTDIR/raw/$SAMPLE.telr.json"
