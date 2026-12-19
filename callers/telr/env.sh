#!/usr/bin/bash -l
# TELR environment (sourced by run.sh). Uses telr already on PATH (tests);
# otherwise the pixi environment ${COMPETITOR_ENV_ROOT:-env/callers}/telr (bioconda telr 1.1,
# lockfile committed).
if ! command -v telr >/dev/null 2>&1; then
  competitor_activate_env telr
fi
# TELR's final export_env step calls `conda env export`; answer it from the pixi env.
export PATH="$(readlink -f "${ADAPTER_DIR:-callers/telr}/bin"):$PATH"
