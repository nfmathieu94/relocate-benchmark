#!/usr/bin/bash -l
#SBATCH --job-name=annotate_te_library
#SBATCH -p epyc
#SBATCH --cpus-per-task=16
#SBATCH --mem=16g
#SBATCH --time=16:00:00
#SBATCH -o logs/annotate_te_library.%j.log
# One RepeatMasker run of a (tool-safe) benchmark TE library on the reference, giving
# the reference TE copies that TEMP2 needs (-t bed6, made from this .out afterwards).
# Plan: docs/plans/2026-12-19-competitor-batch1.md (install step 6).
#
# Usage (from the main checkout): sbatch pipeline/annotate_te_library.sh SAFE_LIB REFERENCE OUTDIR
# Fixed parameters (RepeatMasker 4.1.8 -help, chosen before any caller result):
#   -lib SAFE_LIB (custom library only), -nolow (interspersed repeats only; TE copies),
#   -no_is (no bacterial IS check), -gff, default sensitivity, -engine rmblast,
#   -pa = CPUs / 4 (rmblast uses 4 threads per batch).
#   -engine rmblast is explicit: the cluster module's configured default engine is HMMER,
#   which needs an HMM library and failed on a FASTA library (job 33342151, 2026-12-19).
# RepeatMasker writes its RM_* temp dir in the working directory, so it runs inside
# OUTDIR/rm (paths made absolute first).
set -euo pipefail
echo "[$(date)] annotate_te_library start (job ${SLURM_JOB_ID:-none} on $(hostname))"
SAFE_LIB="$(readlink -f "${1:?SAFE_LIB}")"; REFERENCE="$(readlink -f "${2:?REFERENCE}")"
OUTDIR="$(readlink -f "${3:?OUTDIR}")"
CPUS="${SLURM_CPUS_PER_TASK:-4}"
PA=$(( CPUS / 4 )); (( PA >= 1 )) || PA=1
for f in "$SAFE_LIB" "$REFERENCE"; do
  [[ -s "$f" ]] || { echo "ERROR: missing input: $f" >&2; exit 1; }
done
OUT_NAME="$(basename "$REFERENCE").out"
if [[ -s "$OUTDIR/$OUT_NAME" && -f "$OUTDIR/.complete" ]]; then
  echo "already complete: $OUTDIR/$OUT_NAME"; exit 0
fi
mkdir -p "$OUTDIR/rm"
module load RepeatMasker/4.1.8
echo "  RepeatMasker: $(RepeatMasker -v 2>&1 | head -1)"
echo "  library     : $SAFE_LIB ($(grep -c '>' "$SAFE_LIB") sequences, sha256 $(sha256sum "$SAFE_LIB" | cut -c1-16))"
echo "  reference   : $REFERENCE"
echo "  outdir      : $OUTDIR   cpus=$CPUS pa=$PA"
cd "$OUTDIR/rm"
RepeatMasker -engine rmblast -lib "$SAFE_LIB" -pa "$PA" -nolow -no_is -gff -dir "$OUTDIR/rm" \
  "$REFERENCE"
[[ -s "$OUTDIR/rm/$OUT_NAME" ]] || { echo "ERROR: no $OUTDIR/rm/$OUT_NAME" >&2; exit 1; }
mv "$OUTDIR/rm/$OUT_NAME" "$OUTDIR/$OUT_NAME"
[[ -s "$OUTDIR/rm/$(basename "$REFERENCE").out.gff" ]] && mv "$OUTDIR/rm/$(basename "$REFERENCE").out.gff" "$OUTDIR/"
{ echo "repeatmasker	$(RepeatMasker -v 2>&1 | head -1)"; echo "library	$SAFE_LIB"
  echo "library_sha256	$(sha256sum "$SAFE_LIB" | cut -d' ' -f1)"; echo "reference	$REFERENCE"
  echo "options	-engine rmblast -nolow -no_is -gff -pa $PA"; echo "job	${SLURM_JOB_ID:-none}"; date; } > "$OUTDIR/provenance.tsv"
date > "$OUTDIR/.complete"
echo "[$(date)] done: $OUTDIR/$OUT_NAME"
