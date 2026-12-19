#!/usr/bin/bash -l
# TLDR environment (sourced by run.sh). Uses tldr already on PATH (tests); otherwise
# activates the pixi environment ${COMPETITOR_ENV_ROOT:-env/callers}/tldr (locked; tldr @ 46d9718).
if ! command -v tldr >/dev/null 2>&1; then
  competitor_activate_env tldr
fi
