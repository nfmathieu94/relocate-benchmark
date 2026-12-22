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
# the reads are staged as <sample>.<ext>: decompressed to node-local scratch when gzipped,
# else linked under inputs/).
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

# TELR accepts only uncompressed .fasta/.fastq/.fa/.fq or .bam (TELR_input.py checks the
# extension; job 33426165 failed on reads.fastq.gz). Gzipped reads are decompressed once to
# node-local scratch (not /bigdata) for this run and removed afterwards; uncompressed reads
# are linked. TELR names its outputs after the reads file, so the staged name is
# <sample>.<ext>.
case "$READS" in
  *.fastq.gz) EXT=fastq; GZ=1 ;; *.fq.gz) EXT=fq; GZ=1 ;; *.fasta.gz|*.fa.gz) EXT=fasta; GZ=1 ;;
  *.fastq) EXT=fastq; GZ=0 ;; *.fq) EXT=fq; GZ=0 ;; *.fasta|*.fa) EXT=fasta; GZ=0 ;;
  *) echo "ERROR: unrecognized reads suffix: $READS" >&2; exit 1 ;;
esac
if (( GZ )); then
  SCRATCH_ROOT="${COMPETITOR_SCRATCH:-${TMPDIR:-/scratch/$USER/${SLURM_JOB_ID:-local}}}"
  mkdir -p "$SCRATCH_ROOT"
  STAGE_DIR="$(mktemp -d "$SCRATCH_ROOT/telr.$SAMPLE.XXXXXX")"
  trap 'rm -rf "$STAGE_DIR"' EXIT
  STAGED="$STAGE_DIR/$SAMPLE.$EXT"
  echo "[$(date)] decompressing reads to node-local scratch: $STAGED"
  gzip -dc "$READS" > "$STAGED.tmp"
  mv "$STAGED.tmp" "$STAGED"
else
  STAGED="$OUTDIR/inputs/$SAMPLE.$EXT"
  ln -s "$(readlink -f "$READS")" "$STAGED"
fi

# TELR runs RepeatMasker in its working directory (an RM_* temp dir of about 0.5-1 GB;
# job 33427053 left one in the checkout root while running), so it runs from inside its
# own run dir, with every path made absolute first.
_abs() { (cd "$(dirname "$1")" && printf '%s/%s\n' "$(pwd)" "$(basename "$1")"); }
OUT_ABS="$(cd "$OUTDIR" && pwd)"
STAGED_ABS="$(_abs "$STAGED")"
REF_ABS="$(_abs "$REFERENCE")"
LIB_ABS="$(_abs "$SAFE_TE_LIBRARY")"

echo "[$(date)] TELR adapter: sample=$SAMPLE read_type=$READ_TYPE preset=$PRESET threads=$THREADS"
echo "  working dir : $OUT_ABS/raw"
(cd "$OUT_ABS/raw" && telr -i "$STAGED_ABS" -r "$REF_ABS" -l "$LIB_ABS" -x "$PRESET" \
  -t "$THREADS" -o "$OUT_ABS/raw") 2>&1 | tee "$OUTDIR/telr.driver.log"

competitor_finish "TELR" "$OUTDIR/raw/$SAMPLE.telr.json"
