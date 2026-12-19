#!/usr/bin/bash -l
# McClintock environment (sourced by run.sh). Uses an existing MCC_HOME (tests, or
# a pinned clone) if set; otherwise the cluster module mcclintock/2.0.0, whose
# component methods and conda envs are pre-installed (read-only).
if [[ -z "${MCC_HOME:-}" ]]; then
  module load mcclintock/2.0.0
  MCC_HOME="$MCCLINTOCKHOME"
fi
if [[ ! -e "$MCC_HOME/mcclintock.py" ]]; then
  echo "ERROR: mcclintock.py not found under MCC_HOME=$MCC_HOME" >&2
  exit 127
fi
export MCC_HOME
