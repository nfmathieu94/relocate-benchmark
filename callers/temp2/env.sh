#!/usr/bin/bash -l
# TEMP2 environment (sourced by run.sh). TEMP2_HOME: a clone of weng-lab/TEMP2 at
# v1.0.3 (01c126c) plus its documented dependencies (python3, samtools >= 1.9,
# bedtools, gawk). Not installed yet (needs user approval); see the batch-1 plan.
if [[ -z "${TEMP2_HOME:-}" ]]; then
  TEMP2_HOME="${COMPETITOR_TOOLS:-tools}/TEMP2-v1.0.3"
fi
if [[ ! -e "$TEMP2_HOME/TEMP2" ]]; then
  echo "ERROR: TEMP2 not found under TEMP2_HOME=$TEMP2_HOME" >&2
  exit 127
fi
export TEMP2_HOME
