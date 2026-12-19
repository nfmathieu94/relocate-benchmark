#!/usr/bin/bash -l
# TEMP2 environment (sourced by run.sh). Planned: pixi manifest env/callers/temp2/
# (pinned deps + lockfile) and a source clone of weng-lab/TEMP2 at v1.0.3 (01c126c)
# in env/callers/temp2/src, checked by commit. Not created yet (needs user approval).
if [[ -z "${TEMP2_HOME:-}" ]]; then
  TEMP2_HOME="env/callers/temp2/src"
fi
if [[ ! -e "$TEMP2_HOME/TEMP2" ]]; then
  echo "ERROR: TEMP2 not found under TEMP2_HOME=$TEMP2_HOME" >&2
  exit 127
fi
export TEMP2_HOME
