#!/usr/bin/bash -l
# TEMP2 environment (sourced by run.sh after callers/_competitor_common.sh).
# Default: activate the pixi env ${COMPETITOR_ENV_ROOT:-env/callers}/temp2 (python3, R,
# perl/BioPerl, gawk, bwa, samtools, bedtools, all pinned by its lock) and use the TEMP2
# clone at v1.0.3 in its src/ (made by `pixi run fetch`). An explicit TEMP2_HOME (tests,
# overrides) skips the activation.
if [[ -z "${TEMP2_HOME:-}" ]]; then
  competitor_activate_env temp2
  TEMP2_HOME="${COMPETITOR_ENV_ROOT:-env/callers}/temp2/src"
fi
if [[ ! -e "$TEMP2_HOME/TEMP2" ]]; then
  echo "ERROR: TEMP2 not found under TEMP2_HOME=$TEMP2_HOME" >&2
  exit 127
fi
export TEMP2_HOME
